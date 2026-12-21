import io
import re

import pytest
from flask.testing import FlaskClient

from datawrangler.app import create_app
from datawrangler.security import SECURITY_HEADERS

HOME_DESCRIPTION = (
    "Clean CSV and TSV files with no coding: choose columns, trim spaces, "
    "remove empty and duplicate rows. Nothing changes unless you choose it."
)
PRIVACY_DESCRIPTION = (
    "How DataWrangler handles your file and your data: files are cleaned and "
    "deleted straight away, with no cookies, analytics or tracking."
)
IMAGE_ALT = "DataWrangler: clean, check and prepare your data. No coding needed."


@pytest.fixture
def client() -> FlaskClient:
    return create_app().test_client()


def meta(page: str, attribute: str, name: str) -> str | None:
    found = re.search(
        rf'<meta {attribute}="{re.escape(name)}" content="([^"]*)">', page
    )
    return found.group(1) if found else None


def canonical(page: str) -> str | None:
    found = re.search(r'<link rel="canonical" href="([^"]*)">', page)
    return found.group(1) if found else None


@pytest.mark.parametrize(
    ("path", "description", "title"),
    [
        ("/", HOME_DESCRIPTION, "DataWrangler"),
        ("/privacy", PRIVACY_DESCRIPTION, "Privacy · DataWrangler"),
    ],
)
def test_pages_have_description_and_preview_tags(
    client: FlaskClient, path: str, description: str, title: str
) -> None:
    page = client.get(path).get_data(as_text=True)
    address = "https://datawrangler.org" + path
    assert meta(page, "name", "description") == description
    assert canonical(page) == address
    assert meta(page, "property", "og:url") == address
    assert meta(page, "property", "og:type") == "website"
    assert meta(page, "property", "og:site_name") == "DataWrangler"
    assert meta(page, "property", "og:title") == title
    assert meta(page, "property", "og:description") == description
    assert (
        meta(page, "property", "og:image")
        == "https://datawrangler.org/static/img/og-image.png"
    )
    assert meta(page, "property", "og:image:width") == "1200"
    assert meta(page, "property", "og:image:height") == "630"
    assert meta(page, "property", "og:image:alt") == IMAGE_ALT
    assert meta(page, "name", "twitter:card") == "summary_large_image"
    assert 'name="robots"' not in page


def test_the_preview_image_is_served(client: FlaskClient) -> None:
    response = client.get("/static/img/og-image.png")
    assert response.status_code == 200
    assert response.mimetype == "image/png"
    response.close()


@pytest.mark.parametrize(
    "headers",
    [
        {"Host": "127.0.0.1"},
        {"X-Forwarded-Host": "localhost"},
        {"X-Forwarded-Host": "127.0.0.1", "X-Forwarded-Proto": "http"},
    ],
)
def test_addresses_do_not_follow_the_host(
    client: FlaskClient, headers: dict[str, str]
) -> None:
    page = client.get("/privacy?utm=x", headers=headers).get_data(as_text=True)
    assert canonical(page) == "https://datawrangler.org/privacy"
    assert meta(page, "property", "og:url") == "https://datawrangler.org/privacy"
    assert (
        meta(page, "property", "og:image")
        == "https://datawrangler.org/static/img/og-image.png"
    )


def test_an_upload_answer_points_to_the_home_page(client: FlaskClient) -> None:
    response = client.post(
        "/preview",
        data={"file": (io.BytesIO(b"fruit,colour\napple,green\n"), "fruit.csv")},
    )
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert canonical(page) == "https://datawrangler.org/"
    assert meta(page, "property", "og:url") == "https://datawrangler.org/"


def test_an_upload_error_points_to_the_home_page(client: FlaskClient) -> None:
    response = client.post("/preview", data={})
    assert response.status_code == 400
    page = response.get_data(as_text=True)
    assert canonical(page) == "https://datawrangler.org/"
    assert meta(page, "property", "og:url") == "https://datawrangler.org/"


def test_robots_txt(client: FlaskClient) -> None:
    response = client.get("/robots.txt")
    assert response.status_code == 200
    assert response.mimetype == "text/plain"
    text = response.get_data(as_text=True)
    assert "User-agent: *" in text
    assert "Allow: /" in text
    assert "Sitemap: https://datawrangler.org/sitemap.xml" in text
    for name, value in SECURITY_HEADERS.items():
        assert response.headers[name] == value


def test_sitemap_xml(client: FlaskClient) -> None:
    response = client.get("/sitemap.xml", headers={"Host": "127.0.0.1"})
    assert response.status_code == 200
    assert response.mimetype == "application/xml"
    text = response.get_data(as_text=True)
    assert re.findall(r"<loc>([^<]*)</loc>", text) == [
        "https://datawrangler.org/",
        "https://datawrangler.org/privacy",
    ]
    for name, value in SECURITY_HEADERS.items():
        assert response.headers[name] == value
