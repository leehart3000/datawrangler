"""The version shown in the page footer and sent to Sentry.

Releases come only from Git tags like v0.1.0. The release pipeline turns the tag and
its commit into "0.1.0/abcdef1" and passes that to the app in APP_VERSION. The app
never runs Git, and never makes a version up: with no valid APP_VERSION, none is shown.

This file uses only the standard library, so the pipeline can run it on its own:
python -I src/datawrangler/version.py "$CI_COMMIT_TAG" "$CI_COMMIT_SHA"
"""

import re
import sys

# [0-9] rather than \d, which also matches digits from other scripts.
TAG = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
COMMIT = re.compile(r"[0-9a-f]{40}")
APP_VERSION = re.compile(
    r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)/[0-9a-f]{7}"
)

SHORT_COMMIT_LENGTH = 7


def release_version(tag: str, commit: str) -> str:
    """Return "0.1.0/abcdef1" for the tag "v0.1.0" on a commit, or raise ValueError."""
    if not TAG.fullmatch(tag):
        raise ValueError(f"The tag {tag!r} is not of the form vMAJOR.MINOR.PATCH.")
    if not COMMIT.fullmatch(commit):
        raise ValueError(f"The commit {commit!r} is not 40 lowercase hex digits.")
    return f"{tag[1:]}/{commit[:SHORT_COMMIT_LENGTH]}"


def checked_app_version(value: str | None) -> str | None:
    """Return the value if it is a well-formed version, and None otherwise."""
    if value is not None and APP_VERSION.fullmatch(value):
        return value
    return None


def sentry_release(value: str | None) -> str | None:
    """Return the version as a Sentry release name, "datawrangler@0.1.0+abcdef1".

    Sentry release names can't contain a slash, so the slash becomes a plus sign.
    """
    version = checked_app_version(value)
    if version is None:
        return None
    return f"datawrangler@{version.replace('/', '+')}"


def main(argv: list[str]) -> int:
    """Print APP_VERSION=... for the tag and commit given, for a dotenv file."""
    if len(argv) != 2:
        print("Usage: version.py TAG COMMIT", file=sys.stderr)
        return 1
    try:
        version = release_version(argv[0], argv[1])
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    print(f"APP_VERSION={version}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
