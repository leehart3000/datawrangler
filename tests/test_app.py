import re

import pytest

from datawrangler.app import create_app


def test_home_page_shows_header_and_heading() -> None:
    client = create_app().test_client()
    response = client.get("/")
    assert response.status_code == 200
    assert b">Data<span" in response.data
    assert b"Clean, check and prepare your data.</h1>" in response.data
    assert b'rel="icon"' in response.data


def test_logo_is_served() -> None:
    client = create_app().test_client()
    response = client.get("/static/img/logo.svg")
    assert response.status_code == 200
    assert response.mimetype == "image/svg+xml"


def test_favicon_is_linked_and_served() -> None:
    client = create_app().test_client()
    page = client.get("/")
    assert b"img/favicon.svg" in page.data
    response = client.get("/static/img/favicon.svg")
    assert response.status_code == 200
    assert response.mimetype == "image/svg+xml"


def test_request_via_cloudflare_is_accepted() -> None:
    client = create_app().test_client()
    response = client.get("/", headers={"X-Forwarded-Host": "datawrangler.org"})
    assert response.status_code == 200


def test_unknown_host_is_rejected() -> None:
    client = create_app().test_client()
    response = client.get("/", headers={"X-Forwarded-Host": "evil.example"})
    assert response.status_code == 400


def test_privacy_page() -> None:
    response = create_app().test_client().get("/privacy")
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert "never stored" in page
    assert "Lee Hart, who is the controller of the personal information" in page
    assert "Why this information is used" in page
    assert "the Information Commission's Office (ICO)" in page
    assert 'href="https://ico.org.uk/make-a-complaint/"' in page


def test_footer_shows_the_version_when_it_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_VERSION", "0.1.0/abcdef1")
    page = create_app().test_client().get("/").get_data(as_text=True)
    footer = page[page.index("<footer") :]
    assert "· Version 0.1.0/abcdef1" in footer
    assert footer.index("AGPL-3.0") < footer.index("Version")


@pytest.mark.parametrize(
    "value", [None, "", "abcd1234", "0.1.0/abcdef1\n", "<b>1.0.0</b>/abcdef1"]
)
def test_footer_shows_no_version_when_unset_or_odd(
    monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    if value is None:
        monkeypatch.delenv("APP_VERSION", raising=False)
    else:
        monkeypatch.setenv("APP_VERSION", value)
    page = create_app().test_client().get("/").get_data(as_text=True)
    assert "Version" not in page
    assert "<b>1.0.0</b>" not in page


EXTERNAL_LINK = re.compile(rb'<a\b[^>]*href="https?://[^"]*"[^>]*>')


@pytest.mark.parametrize("path", ["/", "/privacy"])
def test_external_links_open_in_new_tab(path: str) -> None:
    client = create_app().test_client()
    page = client.get(path).data
    links = EXTERNAL_LINK.findall(page)
    assert links
    for link in links:
        assert b'target="_blank"' in link
        assert b'rel="noopener"' in link
