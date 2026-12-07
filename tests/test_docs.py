"""Relative links in the README and docs point at files and headings that exist."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCUMENTED = (ROOT / "README.md", ROOT / "CHANGELOG.md", *sorted((ROOT / "docs").glob("*.md")))
LINK = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)\)")
HEADING = re.compile(r"^#{1,6}[ \t]+(.+?)[ \t]*$", re.MULTILINE)
FENCE = re.compile(r"```.*?```", re.DOTALL)


def _visible(text: str) -> str:
    return FENCE.sub("", text)


def _anchor(heading: str) -> str:
    words = re.sub(r"[^\w\- ]+", "", heading.replace("`", ""), flags=re.UNICODE)
    return "-".join(words.lower().split())


def _anchors(text: str) -> set[str]:
    found = {_anchor(match.group(1)) for match in HEADING.finditer(_visible(text))}
    found.update(re.findall(r'<a id="([^"]+)"></a>', text))
    return found


def _links(path: Path) -> list[str]:
    return [match.group(1) for match in LINK.finditer(_visible(path.read_text(encoding="utf-8")))]


def _label(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return path.name


def broken_relative_links(path: Path) -> list[str]:
    """Relative links in ``path`` whose file or heading is missing. External links are skipped."""
    text = path.read_text(encoding="utf-8")
    own_anchors = _anchors(text)
    broken: list[str] = []
    for target in _links(path):
        if target.startswith(("http://", "https://", "mailto:")):
            continue
        file_part, _, anchor = target.partition("#")
        destination = path.parent / file_part if file_part else path
        if not destination.is_file():
            broken.append(f"{_label(path)} -> {target}")
            continue
        if anchor and anchor not in (_anchors(destination.read_text(encoding="utf-8")) if file_part else own_anchors):
            broken.append(f"{_label(path)} -> {target}")
    return broken


def test_documented_pages_exist() -> None:
    assert [path.relative_to(ROOT).as_posix() for path in DOCUMENTED] == [
        "README.md",
        "CHANGELOG.md",
        "docs/README.md",
        "docs/architecture.md",
        "docs/configuration.md",
        "docs/development.md",
        "docs/known-limitations.md",
        "docs/maintaining.md",
        "docs/roadmap.md",
        "docs/upgrading.md",
        "docs/usage.md",
    ]


def test_relative_doc_links_resolve() -> None:
    checked = 0
    broken: list[str] = []
    for path in DOCUMENTED:
        for target in _links(path):
            if not target.startswith(("http://", "https://", "mailto:")):
                checked += 1
        broken.extend(broken_relative_links(path))
    assert checked > 0, "the link check saw no relative links"
    assert broken == []


def test_a_missing_doc_file_is_rejected(tmp_path: Path) -> None:
    page = tmp_path / "page.md"
    page.write_text("See [gone](missing.md) and [web](https://example.com/absent).\n", encoding="utf-8")
    assert broken_relative_links(page) == ["page.md -> missing.md"]


def test_a_missing_heading_anchor_is_rejected(tmp_path: Path) -> None:
    page = tmp_path / "page.md"
    other = tmp_path / "other.md"
    page.write_text(
        '# Present\n\n<a id="kept"></a>\n\n'
        "See [here](#present), [kept](#kept), [there](other.md#there), "
        "[absent](#absent), and [nope](other.md#nope).\n",
        encoding="utf-8",
    )
    other.write_text("# There\n", encoding="utf-8")
    assert broken_relative_links(page) == ["page.md -> #absent", "page.md -> other.md#nope"]
