import io
from typing import Any

import pytest
from flask import Flask, abort, got_request_exception

from datawrangler.app import create_app
from datawrangler.security import SECURITY_HEADERS

SECRET_TEXT = "secret data from the upload"
HOME_LINK = "Go to DataWrangler's home page"


@pytest.fixture
def app() -> Flask:
    app = create_app()
    app.config["TESTING"] = False  # Real error pages, as in production.
    app.config["PROPAGATE_EXCEPTIONS"] = False

    @app.get("/test-crash")
    def crash() -> str:
        raise RuntimeError(SECRET_TEXT)

    @app.get("/test-bad-request")
    def bad_request() -> str:
        abort(400, description=SECRET_TEXT)

    return app


def check_error_page(body: str, heading: str, text: str) -> None:
    assert "<h1" in body
    assert heading in body
    assert text in body
    assert HOME_LINK in body
    assert f"<title>{heading} · DataWrangler</title>" in body
    assert '<meta name="robots" content="noindex">' in body
    assert 'rel="canonical"' not in body
    assert 'property="og:url"' not in body
    assert SECRET_TEXT not in body


def check_security_headers(headers: Any) -> None:
    for name, value in SECURITY_HEADERS.items():
        assert headers[name] == value


def test_not_found_page(app: Flask) -> None:
    response = app.test_client().get("/no-such-page")
    assert response.status_code == 404
    assert response.mimetype == "text/html"
    check_error_page(
        response.get_data(as_text=True),
        "Page not found",
        "There&#39;s no page at this address.",
    )
    check_security_headers(response.headers)


def test_method_not_allowed_page_keeps_allow(app: Flask) -> None:
    response = app.test_client().get("/preview")
    assert response.status_code == 405
    assert "POST" in response.headers["Allow"]
    check_error_page(
        response.get_data(as_text=True),
        "That doesn&#39;t work here",
        "This address only accepts files sent from the form on the home page.",
    )
    check_security_headers(response.headers)


def test_server_error_page_hides_the_exception(app: Flask) -> None:
    response = app.test_client().get("/test-crash")
    assert response.status_code == 500
    body = response.get_data(as_text=True)
    check_error_page(
        body,
        "Something went wrong",
        "DataWrangler hit a problem and couldn&#39;t finish. "
        "Your file wasn&#39;t kept. Please try again.",
    )
    assert "RuntimeError" not in body
    check_security_headers(response.headers)


def test_other_http_errors_get_the_general_page(app: Flask) -> None:
    response = app.test_client().get("/test-bad-request")
    assert response.status_code == 400
    check_error_page(
        response.get_data(as_text=True),
        "Something went wrong",
        "DataWrangler couldn&#39;t handle that request.",
    )
    check_security_headers(response.headers)


def test_an_unhandled_exception_is_still_reported(app: Flask) -> None:
    seen: list[BaseException] = []

    def listen(sender: Flask, exception: BaseException, **extra: object) -> None:
        seen.append(exception)

    got_request_exception.connect(listen, app)
    try:
        app.test_client().get("/test-crash")
    finally:
        got_request_exception.disconnect(listen, app)
    assert len(seen) == 1
    assert isinstance(seen[0], RuntimeError)


def test_a_server_error_for_htmx_shows_a_message_in_place(app: Flask) -> None:
    @app.post("/test-crash-htmx")
    def crash_htmx() -> str:
        raise RuntimeError(SECRET_TEXT)

    response = app.test_client().post(
        "/test-crash-htmx", headers={"HX-Request": "true"}
    )
    assert response.status_code == 500
    body = response.get_data(as_text=True)
    assert "DataWrangler hit a problem and couldn&#39;t finish." in body
    assert 'id="file-error"' in body
    assert "<html" not in body
    assert SECRET_TEXT not in body


def test_the_page_tells_htmx_to_swap_a_500(app: Flask) -> None:
    body = app.test_client().get("/").get_data(as_text=True)
    assert '{"code": "500", "swap": true, "error": true}' in body


def test_an_untrusted_host_still_gets_a_plain_400(app: Flask) -> None:
    response = app.test_client().get("/", headers={"X-Forwarded-Host": "evil.example"})
    assert response.status_code == 400
    assert response.mimetype == "text/plain"
    check_security_headers(response.headers)


def test_too_large_uploads_are_unchanged(app: Flask) -> None:
    app.config["MAX_CONTENT_LENGTH"] = 10
    response = app.test_client().post(
        "/preview",
        data={"file": (io.BytesIO(b"a,b\n" * 100), "big.csv")},
        headers={"HX-Request": "true"},
    )
    assert response.status_code == 413
    assert "That file is too big. The limit is 10 MB." in response.get_data(
        as_text=True
    )
