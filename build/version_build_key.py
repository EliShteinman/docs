"""The cache key of one older version's build, for the airgap pipelines.

Both airgap pipelines (.github/workflows/airgap-build.yml and
airgap-multibuild.sh) build every older version of Redis for Kubernetes, Redis
Software, RedisVL and RDI on its own Hugo run, and keep what each run made
under this key. A version is built again only when its key changes, so the key
holds exactly what the pages of that version are made from:

  - the version's own folder;
  - the embeds (content/embeds/) and code files (static/code/) whose file names
    appear in its pages, and in those embeds in turn;
  - layouts/, less the shortcodes its pages don't call;
  - assets/, i18n/ and the top-level settings;
  - data/doc_bundles.json, which the downloader in every page's sidebar reads;
  - the files that the shortcodes it calls read by a fixed path;
  - the files and values the caller adds: the four <product>-versions lists
    (the downloader on every page lists every product's versions), and the
    build logic itself.

What stays out is what the pages of an older version don't use: the rest of
data/ (with data/examples.json, which `make components` writes again on most
runs), static/ (a page names an image by its path, so a new image doesn't
change the page), the shortcodes it doesn't call, and the rest of the content.

A version has no key when a shortcode it calls reads site data or reads a file
by a path made at build time (other than the embeds): what that shortcode reads
can't be told from its source, so such a version is built on every run.

    python3 -m build.version_build_key --root . --matrix matrix.json \\
        --extra rs-versions --extra <build logic file> --salt hugo=0.143.1
    python3 -m build.version_build_key --root . --product operate/rs \\
        --version 7.22 --extra <file> ...

With --matrix, prints the matrix (a JSON list of objects with "product" and
"version") with "key" added to every entry: 16 hex digits, or null when the
version can't be cached. With --product and --version, prints the key alone,
or an empty line. The reason a version can't be cached goes to standard error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

SCHEMA = "version-build-key/1"

EMBED_DIRS = ("content/embeds", "static/code")
EMBED_READERS = frozenset({"embed-md", "embed-yaml", "embed-code"})
SHORTCODES_DIR = "layouts/shortcodes"
PARTIALS_DIR = "layouts/partials"
SHARED_DIRS = ("layouts", "assets", "i18n")
SHARED_FILES = (
    "config.toml",
    "postcss.config.js",
    "tailwind.config.js",
    "package-lock.json",
    "data/doc_bundles.json",
)

EMBED_MD_ARG = re.compile(r"\{\{[<%]\s*embed-md\s+\"?([^\s\">]+)")
SHORTCODE_CALL = re.compile(r"\{\{[<%]\s*/?\s*([A-Za-z0-9_][A-Za-z0-9_./-]*)")
PARTIAL_CALL = re.compile(r"\bpartial(?:Cached)?\s+(\"[^\"]*\"|\S+)")
DATA_READ = re.compile(r"(?:\bsite|\.Site|\bhugo)\.Data\b")
FILE_READ = re.compile(
    r"\b(readFile|os\.ReadFile|readDir|os\.ReadDir|fileExists|os\.FileExists"
    r"|os\.Stat|resources\.GetRemote)\b(?:\s+\"([^\"]+)\")?"
)


@dataclass(frozen=True)
class Template:
    """What one shortcode, with every partial it calls, reads."""

    files: frozenset[str]
    reads_data: bool
    dynamic_read: str | None


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def files_under(root: Path, rel_dir: str) -> list[Path]:
    base = root / rel_dir
    if not base.is_dir():
        return []
    return sorted(p for p in base.rglob("*") if p.is_file())


def rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def shortcode_names(text: str) -> set[str]:
    return set(SHORTCODE_CALL.findall(text))


def shortcode_files(root: Path, name: str) -> list[Path]:
    folder = root / SHORTCODES_DIR / Path(name).parent
    stem = Path(name).name
    if not folder.is_dir():
        return []
    return sorted(
        p for p in folder.iterdir() if p.is_file() and p.name.split(".")[0] == stem
    )


def partial_file(root: Path, name: str) -> Path | None:
    base = root / PARTIALS_DIR
    for candidate in (base / name, base / f"{name}.html"):
        if candidate.is_file():
            return candidate
    return None


def literal_read_path(literal: str) -> str:
    return re.sub(r"^(?:\./|/)+", "", literal)


class TemplateReader:
    """Follows a shortcode through the partials it calls, once per name."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.cache: dict[str, Template] = {}

    def shortcode(self, name: str) -> Template:
        if name not in self.cache:
            self.cache[name] = self.follow(name)
        return self.cache[name]

    def follow(self, name: str) -> Template:
        files: set[str] = set()
        reads_data = False
        dynamic_read: str | None = None
        pending = shortcode_files(self.root, name)
        seen: set[Path] = set()
        while pending:
            path = pending.pop()
            if path in seen:
                continue
            seen.add(path)
            text = read_text(path)
            reads_data = reads_data or bool(DATA_READ.search(text))
            for function, literal in FILE_READ.findall(text):
                if literal and function != "resources.GetRemote":
                    files.add(literal_read_path(literal))
                elif name not in EMBED_READERS and dynamic_read is None:
                    dynamic_read = f"{rel(self.root, path)} calls {function} with a path made at build time"
            for target in PARTIAL_CALL.findall(text):
                if not target.startswith('"'):
                    if dynamic_read is None:
                        dynamic_read = f"{rel(self.root, path)} calls a partial by a name made at build time"
                    continue
                found = partial_file(self.root, target.strip('"'))
                if found is not None:
                    pending.append(found)
        return Template(frozenset(files), reads_data, dynamic_read)


@dataclass
class VersionInputs:
    files: set[str]
    shortcodes: set[str]
    unresolved_embed: str | None


def embed_names(path: Path) -> tuple[str, str]:
    return path.name, path.stem


def resolves_to_embed(argument: str, embeds: list[Path]) -> bool:
    wanted = Path(argument).name
    return any(wanted in embed_names(p) for p in embeds)


def version_inputs(
    root: Path, product: str, version: str, embeds: list[Path]
) -> VersionInputs:
    """The version's own files, the embeds they name (transitively), and the
    shortcodes all of those call.

    An embed is named by its file name or, since embed-md looks it up as a
    page, by its name without the extension. An embed-md argument that names
    no embed may name any page, so it leaves the version without a key."""
    pending = files_under(root, f"content/{product}/{version}")
    files: set[str] = set()
    shortcodes: set[str] = set()
    unresolved: str | None = None
    unclaimed = {p: embed_names(p) for p in embeds}
    while pending:
        path = pending.pop()
        name = rel(root, path)
        if name in files:
            continue
        files.add(name)
        text = read_text(path)
        shortcodes |= shortcode_names(text)
        for argument in EMBED_MD_ARG.findall(text):
            if unresolved is None and not resolves_to_embed(argument, embeds):
                unresolved = (
                    f"{name} embeds {argument}, which is no file in content/embeds"
                )
        named = [p for p, names in unclaimed.items() if any(n in text for n in names)]
        for p in named:
            del unclaimed[p]
        pending.extend(named)
    return VersionInputs(files, shortcodes, unresolved)


class KeyMaker:
    """Keys for any number of versions of one tree, sharing the work they have in common."""

    def __init__(
        self, root: Path, extras: Iterable[Path], salts: Iterable[str]
    ) -> None:
        self.root = root
        self.templates = TemplateReader(root)
        self.embeds = [p for d in EMBED_DIRS for p in files_under(root, d)]
        self.shared_lines = self.shared(extras, salts)

    def shared(self, extras: Iterable[Path], salts: Iterable[str]) -> list[str]:
        lines = [f"schema={SCHEMA}"]
        shortcode_prefix = SHORTCODES_DIR + "/"
        for rel_dir in SHARED_DIRS:
            for path in files_under(self.root, rel_dir):
                name = rel(self.root, path)
                if not name.startswith(shortcode_prefix):
                    lines.append(f"{name} {file_digest(path)}")
        for name in SHARED_FILES:
            path = self.root / name
            lines.append(f"{name} {file_digest(path) if path.is_file() else 'absent'}")
        for extra in extras:
            lines.append(
                f"extra:{extra.as_posix()} {file_digest(extra) if extra.is_file() else 'absent'}"
            )
        lines.extend(f"salt:{salt}" for salt in salts)
        return lines

    def key(self, product: str, version: str) -> tuple[str | None, str]:
        """(key, why it has none): the key is None when the version can't be cached."""
        inputs = version_inputs(self.root, product, version, self.embeds)
        if not inputs.files:
            return None, f"content/{product}/{version} has no files"
        if inputs.unresolved_embed:
            return None, inputs.unresolved_embed
        files = set(inputs.files)
        for name in sorted(inputs.shortcodes):
            template = self.templates.shortcode(name)
            if template.reads_data:
                return (
                    None,
                    f"its pages call the shortcode {name}, which reads site data",
                )
            if template.dynamic_read:
                return (
                    None,
                    f"its pages call the shortcode {name}: {template.dynamic_read}",
                )
            files |= {rel(self.root, p) for p in shortcode_files(self.root, name)}
            files |= template.files
        lines = [*self.shared_lines, f"product={product} version={version}"]
        for name in sorted(files):
            path = self.root / name
            lines.append(f"{name} {file_digest(path) if path.is_file() else 'absent'}")
        return hashlib.sha256("\n".join(lines).encode()).hexdigest()[:16], ""


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--matrix", type=Path)
    parser.add_argument("--product")
    parser.add_argument("--version")
    parser.add_argument("--extra", type=Path, action="append", default=[])
    parser.add_argument("--salt", action="append", default=[])
    args = parser.parse_args(argv)
    if (args.matrix is None) == (args.product is None or args.version is None):
        parser.error("give either --matrix, or --product with --version")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    maker = KeyMaker(args.root, args.extra, args.salt)
    if args.matrix is None:
        key, why = maker.key(args.product, args.version)
        if key is None:
            print(
                f"{args.product} {args.version} is built on every run: {why}",
                file=sys.stderr,
            )
        print(key or "")
        return 0
    entries = json.loads(args.matrix.read_text())
    for entry in entries:
        key, why = maker.key(entry["product"], entry["version"])
        if key is None:
            print(
                f"{entry['product']} {entry['version']} is built on every run: {why}",
                file=sys.stderr,
            )
        entry["key"] = key
    print(json.dumps(entries, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
