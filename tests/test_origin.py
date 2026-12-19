from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from werkzeug.test import Client

from datawrangler.app import create_app
from datawrangler.origin import ENVIRON_KEY, HEADER, OriginCheck

if TYPE_CHECKING:
    from collections.abc import Iterable

    from _typeshed.wsgi import StartResponse, WSGIEnvironment

SECRET = "test-origin-secret-not-a-real-one-0123456789"


def _environ_echo(
    environ: WSGIEnvironment, start_response: StartResponse
) -> Iterable[bytes]:
    """A tiny WSGI app that reports whether the secret reached it."""
    start_response("200 OK", [("Content-Type", "text/plain")])
    return [b"secret visible" if ENVIRON_KEY in environ else b"secret removed"]


@pytest.fixture
def app_with_secret(monkeypatch: pytest.MonkeyPatch) -> Client:
    monkeypatch.setenv("ORIGIN_SECRET", SECRET)
    return create_app().test_client()


def test_request_without_secret_is_refused(app_with_secret: Client) -> None:
    response = app_with_secret.get(
        "/", headers={"X-Forwarded-Host": "datawrangler.org"}
    )
    assert response.status_code == 403


def test_request_with_wrong_secret_is_refused(app_with_secret: Client) -> None:
    response = app_with_secret.get(
        "/", headers={"X-Forwarded-Host": "datawrangler.org", HEADER: "wrong"}
    )
    assert response.status_code == 403


def test_request_with_secret_is_served(app_with_secret: Client) -> None:
    response = app_with_secret.get(
        "/", headers={"X-Forwarded-Host": "datawrangler.org", HEADER: SECRET}
    )
    assert response.status_code == 200


def test_upload_without_secret_is_refused(app_with_secret: Client) -> None:
    response = app_with_secret.post(
        "/preview", headers={"X-Forwarded-Host": "datawrangler.org"}
    )
    assert response.status_code == 403


def test_secret_is_removed_before_the_app() -> None:
    client = Client(OriginCheck(_environ_echo, SECRET))
    response = client.get("/", headers={HEADER: SECRET})
    assert response.status_code == 200
    assert response.get_data() == b"secret removed"


def test_short_secret_is_rejected() -> None:
    with pytest.raises(ValueError):
        OriginCheck(_environ_echo, "too-short")


def test_cloud_run_without_secret_refuses_to_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ORIGIN_SECRET", raising=False)
    monkeypatch.setenv("K_SERVICE", "datawrangler")
    with pytest.raises(RuntimeError):
        create_app()
