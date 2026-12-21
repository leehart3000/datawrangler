"""A short check that a release is serving, run by the release pipeline after a deploy.

It uses only the standard library, so the pipeline can run it on its own:
python -I src/datawrangler/smoke.py --expected-version 0.1.0/abcdef1 \
    --cloud-run-url https://... https://datawrangler.org

It makes a handful of requests (Cloudflare limits /preview to 10 in 10 seconds per
address) and stops at the first problem. It never changes anything and never rolls back.
"""

import argparse
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass

TIMEOUT_SECONDS = 15.0
RETRY_SECONDS = 60.0
RETRY_WAIT_SECONDS = 5.0
USER_AGENT = "datawrangler-smoke-test"
SAMPLE_CSV = b"fruit,colour\napple,green\n"
NOT_FOUND_HEADING = "Page not found"

FOOTER = re.compile(r"<footer.*?</footer>", re.DOTALL)
FOOTER_VERSION = re.compile(r"Version (\S+)")
HTMX_SCRIPT = re.compile(r'src="(/static/js/htmx-[^"]+\.js)"')


class SmokeFailure(Exception):
    """A check that didn't pass, with a message saying which and why."""


@dataclass
class Reply:
    status: int
    body: bytes

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")


def fetch(
    url: str, *, body: bytes | None = None, content_type: str | None = None
) -> Reply:
    """GET (or POST, with a body) and return the status and body, even for 4xx and 5xx."""
    headers = {"User-Agent": USER_AGENT}
    if content_type:
        headers["Content-Type"] = content_type
    request = urllib.request.Request(url, data=body, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return Reply(response.status, response.read())
    except urllib.error.HTTPError as error:
        return Reply(error.code, error.read())
    except OSError as error:
        raise SmokeFailure(f"{url} could not be reached ({error})") from error


def expect_status(url: str, reply: Reply, wanted: int) -> None:
    if reply.status != wanted:
        raise SmokeFailure(f"{url} answered {reply.status}, expected {wanted}")


def check_home(site: str, expected_version: str | None) -> str:
    """Check the home page, and the version in its footer unless it is None."""
    url = f"{site}/"
    reply = fetch(url)
    expect_status(url, reply, 200)
    if expected_version is not None:
        footer = FOOTER.search(reply.text)
        versions = FOOTER_VERSION.findall(footer.group(0)) if footer else []
        if versions != [expected_version]:
            raise SmokeFailure(
                f"{url} footer shows {versions or 'no version'}, "
                f"expected exactly {expected_version}"
            )
    return reply.text


def check_home_with_retries(
    site: str,
    expected_version: str | None,
    retry_seconds: float,
    retry_wait: float,
) -> str:
    """Check the home page, retrying while a new revision starts up (a cold start)."""
    deadline = time.monotonic() + retry_seconds
    while True:
        try:
            return check_home(site, expected_version)
        except SmokeFailure as failure:
            if time.monotonic() + retry_wait > deadline:
                raise
            print(f"retrying: {failure}")
            time.sleep(retry_wait)


def check_page(site: str, path: str, wanted: int) -> None:
    url = f"{site}{path}"
    expect_status(url, fetch(url), wanted)


def check_not_found_page(site: str) -> None:
    """Check that an unknown address answers 404 with the site's own error page."""
    url = f"{site}/no-such-page"
    reply = fetch(url)
    expect_status(url, reply, 404)
    if NOT_FOUND_HEADING not in reply.text:
        raise SmokeFailure(f"{url} answered 404 but did not show the not-found page")


def check_script(site: str, home_page: str) -> str:
    """Check that the htmx file the home page links to is served."""
    found = HTMX_SCRIPT.search(home_page)
    if not found:
        raise SmokeFailure(f"{site}/ does not link to the htmx script")
    path = found.group(1)
    check_page(site, path, 200)
    return path


def check_preview(site: str) -> None:
    """Upload a tiny CSV and check that a preview comes back."""
    boundary = uuid.uuid4().hex
    body = (
        (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="smoke.csv"\r\n'
            "Content-Type: text/csv\r\n\r\n"
        ).encode()
        + SAMPLE_CSV
        + f"\r\n--{boundary}--\r\n".encode()
    )
    url = f"{site}/preview"
    reply = fetch(
        url, body=body, content_type=f"multipart/form-data; boundary={boundary}"
    )
    expect_status(url, reply, 200)
    if "<table" not in reply.text or "apple" not in reply.text:
        raise SmokeFailure(f"{url} answered 200 but did not show a preview of the CSV")


def run(
    site: str,
    cloud_run_url: str,
    expected_version: str | None,
    retry_seconds: float = RETRY_SECONDS,
    retry_wait: float = RETRY_WAIT_SECONDS,
) -> int:
    """Run every check, print one line for each, and return the exit status."""
    try:
        home_page = check_home_with_retries(
            site, expected_version, retry_seconds, retry_wait
        )
        if expected_version is None:
            print("ok   home page answers 200 (version not checked)")
        else:
            print(f"ok   home page answers 200 and its footer shows {expected_version}")
        check_page(site, "/privacy", 200)
        print("ok   /privacy answers 200")
        script = check_script(site, home_page)
        print(f"ok   {script} answers 200")
        check_preview(site)
        print("ok   /preview shows a preview of a small CSV")
        check_not_found_page(site)
        print("ok   /no-such-page answers 404 with the not-found page")
        check_page(cloud_run_url, "/", 403)
        print("ok   the Cloud Run address answers 403 without the origin secret")
    except SmokeFailure as failure:
        print(f"FAILED {failure}")
        return 1
    return 0


def web_address(value: str) -> str:
    """Accept an http(s) address and drop any trailing slash."""
    if not re.fullmatch(r"https?://[^\s/]+(/\S*)?", value):
        raise argparse.ArgumentTypeError(f"{value!r} is not an http(s) address")
    return value.rstrip("/")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Check that a release is serving.")
    parser.add_argument("site", type=web_address, help="the public address to check")
    parser.add_argument(
        "--cloud-run-url",
        type=web_address,
        required=True,
        help="the Cloud Run address, which must answer 403 without the origin secret",
    )
    version = parser.add_mutually_exclusive_group(required=True)
    version.add_argument("--expected-version", help="the version the footer must show")
    version.add_argument(
        "--skip-version-check",
        action="store_true",
        help="only check that the home page answers (for trying against today's site)",
    )
    arguments = parser.parse_args(argv)
    return run(arguments.site, arguments.cloud_run_url, arguments.expected_version)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
