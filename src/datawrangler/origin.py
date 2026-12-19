"""Refuse requests that didn't come through the Cloudflare Worker.

The Worker adds a shared secret header to every request it forwards. Requests sent
straight to the Cloud Run address don't have it, so they get a plain 403 before the
app sees them. The header is removed before the app runs, so it can't reach logs or
error reports.
"""

from __future__ import annotations

import hmac
from typing import TYPE_CHECKING

from werkzeug.wrappers import Response

if TYPE_CHECKING:
    from collections.abc import Iterable

    from _typeshed.wsgi import StartResponse, WSGIApplication, WSGIEnvironment

HEADER = "X-Origin-Secret"
ENVIRON_KEY = "HTTP_X_ORIGIN_SECRET"
MIN_SECRET_LENGTH = 32


class OriginCheck:
    """WSGI middleware that lets a request through only if it carries the secret."""

    def __init__(self, app: WSGIApplication, secret: str) -> None:
        if len(secret) < MIN_SECRET_LENGTH:
            raise ValueError(
                f"The origin secret must be at least {MIN_SECRET_LENGTH} characters."
            )
        self.app = app
        self.secret = secret.encode()

    def __call__(
        self, environ: WSGIEnvironment, start_response: StartResponse
    ) -> Iterable[bytes]:
        sent = str(environ.pop(ENVIRON_KEY, "")).encode()
        if not hmac.compare_digest(sent, self.secret):
            response = Response("Forbidden", status=403, mimetype="text/plain")
            return response(environ, start_response)
        return self.app(environ, start_response)
