"""Tests for the cache key of one older version's build."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from build.version_build_key import KeyMaker, main

PRODUCT = "operate/rs"
VERSION = "7.22"


def write(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    write(
        tmp_path,
        f"content/{PRODUCT}/{VERSION}/_index.md",
        '{{< embed-md "prereqs.md" >}}\n{{< note >}}x{{< /note >}}\n',
    )
    write(
        tmp_path,
        f"content/{PRODUCT}/{VERSION}/install.md",
        "{{< university-links >}}\n",
    )
    write(tmp_path, f"content/{PRODUCT}/7.8/_index.md", "other version\n")
    write(tmp_path, f"content/{PRODUCT}/latest-page.md", "latest\n")
    write(tmp_path, "content/embeds/prereqs.md", '{{< embed-md "nested.md" >}}\n')
    write(tmp_path, "content/embeds/nested.md", "nested\n")
    write(tmp_path, "content/embeds/unused.md", "unused\n")
    write(
        tmp_path,
        "layouts/shortcodes/embed-md.html",
        '{{ printf "./content/embeds/%s" (.Get 0) | readFile }}\n',
    )
    write(tmp_path, "layouts/shortcodes/note.html", '{{ partial "callout.html" . }}\n')
    write(
        tmp_path,
        "layouts/shortcodes/university-links.html",
        '{{ with readFile "/static/resources/uni.yaml" }}{{ . }}{{ end }}\n',
    )
    write(
        tmp_path,
        "layouts/shortcodes/clients-example.html",
        "{{ site.Data.examples }}\n",
    )
    write(
        tmp_path,
        "layouts/shortcodes/demo.html",
        '{{ os.ReadFile (print "static/" .) }}\n',
    )
    write(
        tmp_path,
        "layouts/shortcodes/picker.html",
        '{{ partial (printf "%s.html" .Name) . }}\n',
    )
    write(
        tmp_path, "layouts/shortcodes/reads-data-deep.html", '{{ partial "deep" . }}\n'
    )
    write(tmp_path, "layouts/partials/deep.html", '{{ index site.Data "commands" }}\n')
    write(tmp_path, "layouts/partials/callout.html", "<div></div>\n")
    write(tmp_path, "layouts/_default/baseof.html", "<html></html>\n")
    write(tmp_path, "assets/css/index.css", "body{}\n")
    write(tmp_path, "data/doc_bundles.json", "{}\n")
    write(tmp_path, "data/commands.json", "{}\n")
    write(tmp_path, "static/images/a.png", "png\n")
    write(tmp_path, "static/resources/uni.yaml", "links: []\n")
    write(tmp_path, "config.toml", 'baseURL = "/"\n')
    write(tmp_path, "rs-versions", "7.8\n7.22\n")
    return tmp_path


def key_of(
    root: Path, extras: list[Path] | None = None, salts: list[str] | None = None
) -> str | None:
    return KeyMaker(root, extras or [], salts or []).key(PRODUCT, VERSION)[0]


@pytest.fixture
def before(tree: Path) -> str | None:
    return key_of(tree)


def test_a_version_gets_a_sixteen_digit_key(before: str | None) -> None:
    assert before is not None and len(before) == 16


def test_the_same_tree_gives_the_same_key(tree: Path, before: str | None) -> None:
    assert key_of(tree) == before


@pytest.mark.parametrize(
    "changed",
    [
        f"content/{PRODUCT}/{VERSION}/install.md",
        "content/embeds/prereqs.md",
        "content/embeds/nested.md",
        "layouts/_default/baseof.html",
        "layouts/partials/callout.html",
        "layouts/shortcodes/note.html",
        "assets/css/index.css",
        "data/doc_bundles.json",
        "static/resources/uni.yaml",
        "config.toml",
    ],
)
def test_a_change_to_an_input_changes_the_key(
    tree: Path, before: str | None, changed: str
) -> None:
    write(tree, changed, "changed\n")
    assert key_of(tree) != before


@pytest.mark.parametrize(
    "changed",
    [
        f"content/{PRODUCT}/7.8/_index.md",
        f"content/{PRODUCT}/latest-page.md",
        "content/embeds/unused.md",
        "layouts/shortcodes/clients-example.html",
        "data/commands.json",
        "data/examples.json",
        "static/images/a.png",
    ],
)
def test_a_change_outside_the_inputs_keeps_the_key(
    tree: Path, before: str | None, changed: str
) -> None:
    write(tree, changed, "changed\n")
    assert key_of(tree) == before


def test_a_new_embed_named_by_no_page_keeps_the_key(
    tree: Path, before: str | None
) -> None:
    write(tree, "content/embeds/brand-new.md", "new\n")
    assert key_of(tree) == before


def test_an_embed_named_without_its_extension_enters_the_key(tree: Path) -> None:
    write(
        tree,
        f"content/{PRODUCT}/{VERSION}/cert.md",
        '{{< embed-md "webhook-cert" >}}\n',
    )
    write(tree, "content/embeds/webhook-cert.md", "first\n")
    first = key_of(tree)
    write(tree, "content/embeds/webhook-cert.md", "second\n")
    assert key_of(tree) != first


def test_an_embed_md_argument_that_names_no_embed_leaves_no_key(tree: Path) -> None:
    write(
        tree,
        f"content/{PRODUCT}/{VERSION}/ref.md",
        '{{< embed-md "/operate/rs/some-page" >}}\n',
    )
    key, why = KeyMaker(tree, [], []).key(PRODUCT, VERSION)
    assert key is None and "no file in content/embeds" in why


def test_a_change_to_an_extra_file_changes_the_key(tree: Path) -> None:
    extra = tree / "rs-versions"
    first = key_of(tree, [extra])
    write(tree, "rs-versions", "7.8\n7.22\n8.0\n")
    assert key_of(tree, [extra]) != first


def test_a_salt_enters_the_key(tree: Path) -> None:
    assert key_of(tree, salts=["hugo=1"]) != key_of(tree, salts=["hugo=2"])


def test_another_version_of_the_same_tree_gets_another_key(
    tree: Path, before: str | None
) -> None:
    assert KeyMaker(tree, [], []).key(PRODUCT, "7.8")[0] != before


@pytest.mark.parametrize(
    ("shortcode", "reason"),
    [
        ("clients-example", "reads site data"),
        ("reads-data-deep", "reads site data"),
        ("demo", "path made at build time"),
        ("picker", "partial by a name made at build time"),
    ],
)
def test_a_version_whose_shortcode_reads_unknowable_inputs_has_no_key(
    tree: Path, shortcode: str, reason: str
) -> None:
    write(tree, f"content/{PRODUCT}/{VERSION}/extra.md", f"{{{{< {shortcode} >}}}}\n")
    key, why = KeyMaker(tree, [], []).key(PRODUCT, VERSION)
    assert key is None and reason in why


def test_a_missing_version_has_no_key(tree: Path) -> None:
    assert KeyMaker(tree, [], []).key(PRODUCT, "6.0")[0] is None


def test_the_matrix_form_adds_a_key_to_every_entry(
    tree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    matrix = write(
        tree,
        "matrix.json",
        json.dumps([{"name": "rs-7.22", "product": PRODUCT, "version": VERSION}]),
    )
    main(["--root", str(tree), "--matrix", str(matrix)])
    assert json.loads(capsys.readouterr().out)[0]["key"] == key_of(tree)


def test_the_single_form_prints_the_key(
    tree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    main(["--root", str(tree), "--product", PRODUCT, "--version", VERSION])
    assert capsys.readouterr().out.strip() == key_of(tree)
