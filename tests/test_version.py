import subprocess
import sys
from pathlib import Path

import pytest

from datawrangler.version import (
    checked_app_version,
    main,
    release_version,
    sentry_release,
)

COMMIT = "abcdef1234567890abcdef1234567890abcdef12"
SCRIPT = Path(__file__).parent.parent / "src" / "datawrangler" / "version.py"


@pytest.mark.parametrize(
    ("tag", "expected"),
    [
        ("v0.1.0", "0.1.0/abcdef1"),
        ("v10.20.30", "10.20.30/abcdef1"),
        ("v0.0.0", "0.0.0/abcdef1"),
    ],
)
def test_good_tags_give_a_version(tag: str, expected: str) -> None:
    assert release_version(tag, COMMIT) == expected


@pytest.mark.parametrize(
    "tag",
    [
        "",
        "0.1.0",
        "V0.1.0",
        "v01.0.0",
        "v1.0",
        "v1.0.0.0",
        "v1.0.0-rc1",
        "v1.0.0\n",
        " v1.0.0",
        "v1.0.0/abcdef1",
        "v١.0.0",
        "release-1",
    ],
)
def test_bad_tags_are_refused(tag: str) -> None:
    with pytest.raises(ValueError, match="tag"):
        release_version(tag, COMMIT)


@pytest.mark.parametrize(
    "commit",
    [
        "",
        "abcdef1",
        COMMIT + "0",
        COMMIT[:-1],
        COMMIT.upper(),
        "g" + COMMIT[1:],
        COMMIT + "\n",
        "main",
    ],
)
def test_bad_commits_are_refused(commit: str) -> None:
    with pytest.raises(ValueError, match="commit"):
        release_version("v0.1.0", commit)


def test_app_version_is_only_passed_on_when_well_formed() -> None:
    assert checked_app_version("0.1.0/abcdef1") == "0.1.0/abcdef1"
    for value in [
        None,
        "",
        "0.1.0",
        "0.1.0/abcdef",
        "0.1.0/abcdef12",
        "0.1.0/ABCDEF1",
        "v0.1.0/abcdef1",
        "0.1.0/abcdef1\n",
        "0.1.0+2/abcdef1",
        "<b>0.1.0</b>/abcdef1",
    ]:
        assert checked_app_version(value) is None


def test_sentry_release_has_no_slash() -> None:
    assert sentry_release("0.1.0/abcdef1") == "datawrangler@0.1.0+abcdef1"
    assert sentry_release("10.20.30/abcdef1") == "datawrangler@10.20.30+abcdef1"


def test_sentry_release_is_none_without_a_good_version() -> None:
    assert sentry_release(None) is None
    assert sentry_release("") is None
    assert sentry_release("0.1.0/a\\b") is None


def test_main_prints_a_dotenv_line(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["v0.1.0", COMMIT]) == 0
    assert capsys.readouterr().out == "APP_VERSION=0.1.0/abcdef1\n"


def test_main_reports_problems_on_stderr(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["v1.0", COMMIT]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "tag" in captured.err
    assert main(["v1.0.0"]) == 1


def test_the_pipeline_can_run_the_file_on_its_own() -> None:
    result = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "v0.1.0", COMMIT],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert result.stdout == "APP_VERSION=0.1.0/abcdef1\n"
    bad = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "main", COMMIT],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad.returncode == 1
    assert bad.stdout == ""
