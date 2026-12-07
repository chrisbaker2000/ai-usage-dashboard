"""The published version is one string, in the package, the project file, and the changelog."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

from usagedash import __version__
from usagedash.cli import EXIT_OK, main
from usagedash.doctor import Finding, Level, render
from usagedash.providers.codex_cli import CLIENT_INFO

ROOT = Path(__file__).resolve().parents[1]
VERSION = re.compile(r"^\d+\.\d+\.\d+$")
CHANGELOG_HEADING = re.compile(r"^## \[(\d+\.\d+\.\d+)\]", re.MULTILINE)


def test_the_package_version_is_a_release_number() -> None:
    assert VERSION.fullmatch(__version__)


def test_pyproject_and_the_codex_client_use_the_package_version() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    assert project["project"]["version"] == __version__
    assert CLIENT_INFO["version"] == __version__


def test_the_lockfile_names_the_same_package_version() -> None:
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    ours = [package["version"] for package in lock["package"] if package["name"] == "usagedash"]

    assert ours == [__version__]


def test_the_changelog_opens_with_the_package_version() -> None:
    headings = CHANGELOG_HEADING.findall((ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))

    assert headings[0] == __version__
    assert headings == sorted(set(headings), key=lambda version: tuple(int(part) for part in version.split(".")))[::-1]


def test_version_prints_the_package_version(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["version"]) == EXIT_OK
    assert capsys.readouterr().out == f"usagedash {__version__}\n"


def test_doctor_names_the_package_version_before_its_findings(tmp_path: Path) -> None:
    report = render([Finding(Level.OK, "ready")], tmp_path)

    assert report.startswith(f"usagedash {__version__}\n")
