from typing import Any

import pytest
import sentry_sdk

from datawrangler.monitoring import REMOVED, init_sentry, remove_exception_text


def test_sentry_stays_off_without_a_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SENTRY_DSN", raising=False)
    init_sentry()
    assert not sentry_sdk.get_client().is_active()


def test_sentry_gets_a_release_name_without_a_slash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(sentry_sdk, "init", lambda **kwargs: calls.append(kwargs))
    monkeypatch.setenv("SENTRY_DSN", "https://key@example.invalid/1")
    monkeypatch.delenv("SENTRY_ENVIRONMENT", raising=False)
    monkeypatch.setenv("APP_VERSION", "0.1.0/abcdef1")
    init_sentry()
    assert calls == [
        {
            "dsn": "https://key@example.invalid/1",
            "environment": "production",
            "release": "datawrangler@0.1.0+abcdef1",
            "send_default_pii": False,
            "max_request_body_size": "never",
            "include_local_variables": False,
            "traces_sample_rate": 0.0,
            "before_send": remove_exception_text,
        }
    ]


def test_sentry_gets_no_release_without_a_good_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(sentry_sdk, "init", lambda **kwargs: calls.append(kwargs))
    monkeypatch.setenv("SENTRY_DSN", "https://key@example.invalid/1")
    monkeypatch.delenv("APP_VERSION", raising=False)
    init_sentry()
    assert calls[0]["release"] is None


def test_error_messages_are_removed_before_sending() -> None:
    event = {"exception": {"values": [{"type": "ValueError", "value": "Ada,London"}]}}
    cleaned = remove_exception_text(event, {})  # type: ignore[arg-type]
    exception = cleaned["exception"]["values"][0]
    assert exception["value"] == REMOVED
    assert exception["type"] == "ValueError"
