import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from werkzeug.serving import make_server

from datawrangler import smoke
from datawrangler.app import create_app

VERSION = "0.1.0/abcdef1"
SECRET = "s" * 32
HOME = (
    '<html><script src="/static/js/htmx-9.9.9.min.js"></script>'
    f"<footer>Free software · Version {VERSION}\n</footer></html>"
)
PREVIEW = "<table><tr><td>apple</td></tr></table>"

Reply = tuple[int, str]
Routes = dict[tuple[str, str], list[Reply]]


def good_routes(version: str = VERSION) -> Routes:
    return {
        ("GET", "/"): [(200, HOME.replace(VERSION, version))],
        ("GET", "/privacy"): [(200, "privacy")],
        ("GET", "/static/js/htmx-9.9.9.min.js"): [(200, "// htmx")],
        ("POST", "/preview"): [(200, PREVIEW)],
        ("GET", "/no-such-page"): [(404, "<h1>Page not found</h1>")],
    }


@contextmanager
def background_server(server: Any) -> Iterator[str]:
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


@contextmanager
def fake_server(routes: Routes) -> Iterator[str]:
    """A tiny web server answering from `routes`; unknown paths get 404.

    A route holds one or more replies: each request takes the first, and the last
    one stays for every later request.
    """

    class Handler(BaseHTTPRequestHandler):
        def respond(self, method: str) -> None:
            if method == "POST":
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
            replies = routes.get((method, self.path), [(404, "not found")])
            status, body = replies.pop(0) if len(replies) > 1 else replies[0]
            data = body.encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            self.respond("GET")

        def do_POST(self) -> None:
            self.respond("POST")

        def log_message(self, format: str, *args: Any) -> None:
            pass

    with background_server(ThreadingHTTPServer(("127.0.0.1", 0), Handler)) as address:
        yield address


@pytest.fixture
def closed_site() -> Iterator[str]:
    """A fake Cloud Run address that refuses requests, as the real one does."""
    with fake_server({("GET", "/"): [(403, "Forbidden")]}) as address:
        yield address


def run_smoke(site: str, cloud_run_url: str, version: str | None = VERSION) -> int:
    return smoke.run(site, cloud_run_url, version, retry_seconds=0.3, retry_wait=0.05)


def test_the_real_app_passes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("APP_VERSION", VERSION)
    monkeypatch.delenv("ORIGIN_SECRET", raising=False)
    site_app = create_app()
    monkeypatch.setenv("ORIGIN_SECRET", SECRET)
    origin_app = create_app()
    with (
        background_server(make_server("127.0.0.1", 0, site_app)) as site,
        background_server(make_server("127.0.0.1", 0, origin_app)) as cloud_run,
    ):
        assert run_smoke(site, cloud_run) == 0
    output = capsys.readouterr().out
    assert output.count("ok ") == 6
    assert "FAILED" not in output


def test_the_version_check_can_be_skipped(
    monkeypatch: pytest.MonkeyPatch, closed_site: str
) -> None:
    monkeypatch.delenv("APP_VERSION", raising=False)
    monkeypatch.delenv("ORIGIN_SECRET", raising=False)
    with background_server(make_server("127.0.0.1", 0, create_app())) as site:
        assert run_smoke(site, closed_site, version=None) == 0
        assert run_smoke(site, closed_site, version=VERSION) == 1


def test_a_wrong_version_fails_after_retrying(
    closed_site: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with fake_server(good_routes("0.0.9/1234567")) as site:
        assert run_smoke(site, closed_site) == 1
    output = capsys.readouterr().out
    assert "retrying" in output
    assert "FAILED" in output
    assert VERSION in output


def test_a_slow_start_is_retried(closed_site: str) -> None:
    routes = good_routes()
    routes[("GET", "/")] = [(503, "starting"), (503, "starting"), (200, HOME)]
    with fake_server(routes) as site:
        assert run_smoke(site, closed_site) == 0


def test_a_home_page_that_never_answers_fails(closed_site: str) -> None:
    routes = good_routes()
    routes[("GET", "/")] = [(503, "starting")]
    with fake_server(routes) as site:
        assert run_smoke(site, closed_site) == 1


def test_an_unreachable_site_fails(
    closed_site: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with fake_server({}) as unused:
        pass
    assert run_smoke(unused, closed_site) == 1
    assert "could not be reached" in capsys.readouterr().out


def test_two_versions_in_the_footer_fail(closed_site: str) -> None:
    routes = good_routes()
    routes[("GET", "/")] = [
        (200, HOME.replace("</footer>", f"Version {VERSION}</footer>"))
    ]
    with fake_server(routes) as site:
        assert run_smoke(site, closed_site) == 1


@pytest.mark.parametrize(
    ("route", "reply", "message"),
    [
        (("GET", "/privacy"), (500, "oops"), "/privacy answered 500"),
        (
            ("GET", "/static/js/htmx-9.9.9.min.js"),
            (404, "no"),
            "htmx-9.9.9.min.js answered 404",
        ),
        (("POST", "/preview"), (200, "<p>nothing here</p>"), "did not show a preview"),
        (("POST", "/preview"), (400, "bad"), "/preview answered 400"),
        (("GET", "/no-such-page"), (200, "hello"), "/no-such-page answered 200"),
        (
            ("GET", "/no-such-page"),
            (404, "Not Found"),
            "answered 404 but did not show the not-found page",
        ),
    ],
)
def test_each_problem_is_reported(
    closed_site: str,
    capsys: pytest.CaptureFixture[str],
    route: tuple[str, str],
    reply: Reply,
    message: str,
) -> None:
    routes = good_routes()
    routes[route] = [reply]
    with fake_server(routes) as site:
        assert run_smoke(site, closed_site) == 1
    assert message in capsys.readouterr().out


def test_a_home_page_without_the_script_fails(closed_site: str) -> None:
    routes = good_routes()
    routes[("GET", "/")] = [(200, f"<footer>Version {VERSION}</footer>")]
    with fake_server(routes) as site:
        assert run_smoke(site, closed_site) == 1


def test_an_open_cloud_run_address_fails(capsys: pytest.CaptureFixture[str]) -> None:
    with (
        fake_server(good_routes()) as site,
        fake_server({("GET", "/"): [(200, "open")]}) as cloud_run,
    ):
        assert run_smoke(site, cloud_run) == 1
    assert "answered 200, expected 403" in capsys.readouterr().out


def test_the_preview_request_is_a_multipart_upload(closed_site: str) -> None:
    seen: list[str] = []

    class Capture(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            seen.append(self.headers["Content-Type"] + "|" + body.decode())
            data = PREVIEW.encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    with background_server(ThreadingHTTPServer(("127.0.0.1", 0), Capture)) as site:
        smoke.check_preview(site)
    content_type, body = seen[0].split("|", 1)
    assert content_type.startswith("multipart/form-data; boundary=")
    assert 'name="file"; filename="smoke.csv"' in body
    assert "fruit,colour\napple,green\n" in body


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["https://datawrangler.org"],
        ["https://datawrangler.org", "--cloud-run-url", "https://x.test"],
        [
            "https://datawrangler.org",
            "--cloud-run-url",
            "https://x.test",
            "--expected-version",
            VERSION,
            "--skip-version-check",
        ],
        [
            "ftp://datawrangler.org",
            "--cloud-run-url",
            "https://x.test",
            "--skip-version-check",
        ],
        [
            "https://datawrangler.org",
            "--cloud-run-url",
            "x.test",
            "--skip-version-check",
        ],
        ["https://datawrangler.org", "--expected-version", VERSION],
    ],
)
def test_bad_options_are_refused(arguments: list[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        smoke.main(arguments)
    assert stopped.value.code == 2


def test_the_options_reach_the_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Any, ...]] = []

    def fake_run(*args: Any) -> int:
        calls.append(args)
        return 0

    monkeypatch.setattr(smoke, "run", fake_run)
    assert (
        smoke.main(
            [
                "https://datawrangler.org/",
                "--cloud-run-url",
                "https://x.test/",
                "--expected-version",
                VERSION,
            ]
        )
        == 0
    )
    assert (
        smoke.main(
            [
                "https://datawrangler.org",
                "--cloud-run-url",
                "https://x.test",
                "--skip-version-check",
            ]
        )
        == 0
    )
    assert calls == [
        ("https://datawrangler.org", "https://x.test", VERSION),
        ("https://datawrangler.org", "https://x.test", None),
    ]
