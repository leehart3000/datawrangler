import hashlib
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

import duckdb
from flask import Flask, Response, render_template, request, url_for
from flask.globals import request_ctx
from markupsafe import Markup, escape
from pydantic import ValidationError
from werkzeug.datastructures import FileStorage
from werkzeug.exceptions import (
    HTTPException,
    InternalServerError,
    RequestEntityTooLarge,
)
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.utils import secure_filename

from datawrangler.fileformat import (
    LINE_ENDING_LABELS,
    QUOTING_DESCRIPTIONS,
    SEPARATOR_CODES,
    SEPARATOR_DESCRIPTIONS,
    SEPARATOR_LABELS,
    SEPARATORS,
    ChoiceNeededError,
    FileFormat,
    InputChoices,
    OutputChoices,
    detect_format,
    detect_separator,
    download_extension,
    effective_choices,
    file_fingerprint,
    to_file_format,
)
from datawrangler.monitoring import init_sentry
from datawrangler.origin import OriginCheck
from datawrangler.security import add_security_headers
from datawrangler.version import checked_app_version
from datawrangler.wrangling import (
    CleaningOptions,
    NoColumnsKeptError,
    UnreadableFileError,
    clean_csv,
    write_clean_csv,
)

MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB
# The public address, used in canonical links, link previews and the sitemap.
# Never taken from the request's host.
SITE_URL = "https://datawrangler.org"
# Headline and text for each HTTP error page; other errors use OTHER_ERROR_PAGE.
ERROR_PAGES = {
    404: ("Page not found", "There's no page at this address."),
    405: (
        "That doesn't work here",
        "This address only accepts files sent from the form on the home page.",
    ),
    500: (
        "Something went wrong",
        (
            "DataWrangler hit a problem and couldn't finish. "
            "Your file wasn't kept. Please try again."
        ),
    ),
}
OTHER_ERROR_PAGE = (
    "Something went wrong",
    "DataWrangler couldn't handle that request.",
)
SERVER_ERROR_MESSAGE = ERROR_PAGES[500][1]
CSV_ERROR = (
    "Sorry, we couldn't read that file as a table without risking changes to your data. "
    "It needs a header row first, with every row having the same number of values, "
    "separated by commas, semicolons, tabs or pipes."
)
MIXED_LINE_ENDINGS_ERROR = (
    "Your file mixes different line endings (some Windows-style, some Unix or Mac-style). "
    "We can't read files like that reliably yet, so to avoid changing your data, "
    "we haven't processed it."
)
EMPTY_LINES_ERROR = (
    "Your file has empty lines between rows. We can't tell whether they're meant to be "
    "rows of empty values or not, so to avoid changing your data, we haven't processed it."
)
EXTRA_SPACE = Markup(
    '<span class="rounded-sm bg-amber-100 text-amber-700" title="Extra space">·</span>'
)


class UploadError(Exception):
    """A problem with what the visitor sent, with a message they can understand."""


def _file_fingerprint(path: Path) -> str:
    """Return a short fingerprint of a file's contents, or "dev" if it doesn't exist."""
    if not path.exists():
        return "dev"
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


def _show_extra_spaces(value: object) -> Markup:
    """Show extra spaces as highlighted dots: at the start or end, and repeats in the middle."""
    text = str(value)
    if not text.strip():
        return EXTRA_SPACE * len(text)
    start = len(text) - len(text.lstrip())
    end = len(text.rstrip())
    middle = str(escape(text[start:end]))
    # In each run of spaces, keep the first as a normal space and mark the rest.
    middle = re.sub(
        r"(?<= ) +", lambda match: str(EXTRA_SPACE * len(match.group())), middle
    )
    return EXTRA_SPACE * start + Markup(middle) + EXTRA_SPACE * (len(text) - end)


def _result_template() -> str:
    """For htmx requests, reply with just the result section; otherwise the whole page."""
    if request.headers.get("HX-Request") == "true":
        return "_result.html"
    return "index.html"


def _render_result(status: int, **context: object) -> tuple[str, int]:
    """Render the result. For htmx, this also includes the pieces sent out of band."""
    template = _result_template()
    return render_template(template, oob=template == "_result.html", **context), status


def _form_data() -> dict[str, object]:
    """The form's values (ignoring empty ones), with the ticked columns gathered into a list."""
    data: dict[str, object] = {
        key: value for key, value in request.form.items() if value != ""
    }
    data.pop("keep_columns", None)
    if "columns_for" in request.form:
        data["keep_columns"] = request.form.getlist("keep_columns")
    return data


def _get_request() -> tuple[FileStorage, CleaningOptions, InputChoices, OutputChoices]:
    """Read the uploaded file and all the settings from the form."""
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        raise UploadError("Please choose a file.")
    form = _form_data()
    try:
        options = CleaningOptions.model_validate(form)
        reading = InputChoices.model_validate(form)
        choices = OutputChoices.model_validate(form)
    except ValidationError as exc:
        raise UploadError("Sorry, those options weren't valid.") from exc
    return upload, options, reading, choices


def _extension_note(filename: str, separator: str) -> str | None:
    """Point out when a file's name suggests a different separator from the one being used."""
    suffix = Path(filename).suffix.lower()
    if suffix == ".tsv" and separator != "\t":
        expected = "tabs"
    elif suffix == ".csv" and separator not in (",", ";"):
        expected = "commas"
    else:
        return None
    used = SEPARATOR_DESCRIPTIONS[SEPARATOR_CODES[separator]]
    return (
        f"Your file's name ends in {suffix}, which usually means it's separated by "
        f"{expected}, but it's being read as separated by {used}. "
        "If that's wrong, choose the right separator here."
    )


@dataclass(frozen=True)
class _FileInfo:
    """What was learned about the uploaded file, before cleaning it."""

    detected: FileFormat
    choices: OutputChoices
    detected_separator: str
    filename: str
    fingerprint: str

    @property
    def problem(self) -> str | None:
        """A reason the file can't be processed faithfully, if there is one."""
        if self.detected.mixed_line_endings:
            return MIXED_LINE_ENDINGS_ERROR
        if self.detected.blank_lines_inside:
            return EMPTY_LINES_ERROR
        return None

    def separator_context(self) -> dict[str, object]:
        """What the Upload section needs to show the separator setting."""
        separator = self.detected.delimiter
        return {
            "separator_for": self.fingerprint,
            "separator_code": SEPARATOR_CODES[separator],
            "detected_separator_code": SEPARATOR_CODES[self.detected_separator],
            "extension_note": _extension_note(self.filename, separator),
        }


def _inspect(
    path: Path, filename: str, reading: InputChoices, submitted: OutputChoices
) -> _FileInfo:
    """Detect the file's separator and format, and work out which settings apply."""
    data = path.read_bytes()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise UploadError(CSV_ERROR) from exc
    fingerprint = file_fingerprint(data)
    detected_separator = detect_separator(text)
    if reading.separator_for == fingerprint and reading.separator:
        separator = SEPARATORS[reading.separator]
    else:
        separator = detected_separator
    detected = detect_format(text, separator)
    default_name = f"{Path(secure_filename(filename)).stem or 'data'}-cleaned"
    choices = effective_choices(detected, submitted, fingerprint, default_name)
    return _FileInfo(detected, choices, detected_separator, filename, fingerprint)


def create_app() -> Flask:
    init_sentry()
    app = Flask(__name__)
    app.config["TRUSTED_HOSTS"] = ["datawrangler.org", "localhost", "127.0.0.1"]
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES

    # Lets templates add a fingerprint to the CSS address, so browsers fetch new versions.
    css_path = Path(app.root_path) / "static" / "css" / "app.css"
    app.jinja_env.globals["css_version"] = _file_fingerprint(css_path)
    app.jinja_env.globals["site_url"] = SITE_URL
    # Set by the release pipeline; None (nothing shown) in development and tests.
    app.jinja_env.globals["app_version"] = checked_app_version(
        os.environ.get("APP_VERSION")
    )
    app.jinja_env.globals["LINE_ENDING_LABELS"] = LINE_ENDING_LABELS
    app.jinja_env.globals["QUOTING_DESCRIPTIONS"] = QUOTING_DESCRIPTIONS
    app.jinja_env.globals["SEPARATOR_DESCRIPTIONS"] = SEPARATOR_DESCRIPTIONS
    app.jinja_env.globals["SEPARATOR_LABELS"] = SEPARATOR_LABELS
    app.jinja_env.filters["show_spaces"] = _show_extra_spaces

    # Trust the X-Forwarded-Host and X-Forwarded-Proto labels from the Cloudflare Worker.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_host=1, x_proto=1)  # type: ignore[method-assign]
    # Checked before anything else: only requests from the Worker carry the secret.
    # Cloud Run sets K_SERVICE, so a deploy without the secret fails to start.
    origin_secret = os.environ.get("ORIGIN_SECRET", "")
    if origin_secret:
        app.wsgi_app = OriginCheck(app.wsgi_app, origin_secret)  # type: ignore[method-assign]
    elif os.environ.get("K_SERVICE"):
        raise RuntimeError("ORIGIN_SECRET must be set when running on Cloud Run.")
    app.after_request(add_security_headers)

    @app.get("/")
    def index() -> str:
        return render_template("index.html")

    @app.get("/privacy")
    def privacy() -> str:
        return render_template("privacy.html")

    @app.get("/robots.txt")
    def robots() -> Response:
        text = f"User-agent: *\nAllow: /\n\nSitemap: {SITE_URL}/sitemap.xml\n"
        return Response(text, mimetype="text/plain")

    @app.get("/sitemap.xml")
    def sitemap() -> Response:
        addresses = [SITE_URL + url_for("index"), SITE_URL + url_for("privacy")]
        entries = "".join(f"<url><loc>{address}</loc></url>" for address in addresses)
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            f"{entries}</urlset>\n"
        )
        return Response(xml, mimetype="application/xml")

    @app.post("/preview")
    def preview() -> tuple[str, int]:
        upload, options, reading, submitted = _get_request()
        filename = upload.filename or ""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "upload.csv"
            upload.save(path)
            info = _inspect(path, filename, reading, submitted)
            context = info.separator_context()
            if info.problem:
                return _render_result(400, error=info.problem, **context)
            try:
                result, report = clean_csv(
                    path, options, delimiter=info.detected.delimiter
                )
            except NoColumnsKeptError as exc:
                return _render_result(
                    400,
                    columns_error=str(exc),
                    all_columns=exc.all_columns,
                    columns_signature=exc.signature,
                    kept_columns=[],
                    options=options,
                    **context,
                )
            except UnreadableFileError, duckdb.Error:
                return _render_result(400, error=CSV_ERROR, **context)

        output_separator = SEPARATORS[
            info.choices.output_separator or info.detected.separator_code
        ]
        return _render_result(
            200,
            preview=result,
            report=report,
            options=options,
            filename=filename,
            all_columns=result.all_columns,
            columns_signature=result.columns_signature,
            kept_columns=result.kept_columns,
            detected=info.detected,
            choices=info.choices,
            download_suffix=download_extension(
                Path(secure_filename(filename)).suffix,
                info.detected.delimiter,
                output_separator,
            ),
            **context,
        )

    @app.post("/download")
    def download() -> Response:
        upload, options, reading, submitted = _get_request()
        filename = upload.filename or ""
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "upload.csv"
            output = Path(tmp) / "cleaned.csv"
            upload.save(source)
            info = _inspect(source, filename, reading, submitted)
            if info.problem:
                raise UploadError(info.problem)
            try:
                file_format = to_file_format(info.choices, info.detected)
                write_clean_csv(
                    source,
                    options,
                    output,
                    file_format,
                    delimiter=info.detected.delimiter,
                )
            except ChoiceNeededError as exc:
                raise UploadError(str(exc)) from exc
            except NoColumnsKeptError as exc:
                raise UploadError(str(exc)) from exc
            except (UnreadableFileError, duckdb.Error) as exc:
                raise UploadError(CSV_ERROR) from exc
            data = output.read_bytes()

        suffix: str = info.choices.download_extension
        if suffix == "auto":
            suffix = download_extension(
                Path(secure_filename(filename)).suffix,
                info.detected.delimiter,
                file_format.delimiter,
            )
        stem = secure_filename(info.choices.download_name or "") or "data-cleaned"
        disposition = f'attachment; filename="{stem}{suffix}"'
        tab = file_format.delimiter == "\t"
        mimetype = "text/tab-separated-values" if tab else "text/csv"
        return Response(
            data, mimetype=mimetype, headers={"Content-Disposition": disposition}
        )

    @app.errorhandler(UploadError)
    def upload_error(error: UploadError) -> tuple[str, int]:
        return _render_result(400, error=str(error))

    @app.errorhandler(RequestEntityTooLarge)
    def too_large(error: RequestEntityTooLarge) -> tuple[str, int]:
        return _render_result(413, error="That file is too big. The limit is 10 MB.")

    # Handlers for HTTPException and InternalServerError only, never for Exception:
    # Flask must still log an unhandled exception and send got_request_exception,
    # which is how Sentry hears about it. The error's own text is never shown.
    @app.errorhandler(HTTPException)
    def http_error(error: HTTPException) -> Response:
        status = error.code or 500
        heading, text = ERROR_PAGES.get(status, OTHER_ERROR_PAGE)
        if request_ctx.url_adapter is None:
            # An untrusted Host: no addresses can be built, so the page can't be drawn.
            response = Response(f"{heading}\n{text}\n", status=status)
            response.mimetype = "text/plain"
            return response
        page = render_template("error.html", heading=heading, text=text)
        response = Response(page, status=status)
        # Keeps headers such as Allow on a 405.
        for name, value in error.get_headers():
            if name.lower() != "content-type":
                response.headers[name] = value
        return response

    @app.errorhandler(InternalServerError)
    def server_error(error: InternalServerError) -> Response | tuple[str, int]:
        if request.headers.get("HX-Request") == "true":
            return _render_result(500, error=SERVER_ERROR_MESSAGE)
        return http_error(error)

    return app
