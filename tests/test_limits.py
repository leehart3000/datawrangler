import time
from pathlib import Path

import duckdb
import pytest

from datawrangler import wrangling
from datawrangler.wrangling import connect_limited, preview_csv


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_file_inside_the_folder_can_be_read(tmp_path: Path) -> None:
    upload = _write(tmp_path / "upload" / "data.csv", "a,b\n1,2\n")
    with connect_limited(upload.parent) as con:
        rows = con.sql(f"SELECT * FROM read_csv('{upload}')").fetchall()
    assert rows == [(1, 2)]


def test_file_outside_the_folder_is_refused(tmp_path: Path) -> None:
    upload = _write(tmp_path / "upload" / "data.csv", "a,b\n1,2\n")
    other = _write(tmp_path / "other" / "secret.csv", "a,b\n3,4\n")
    with connect_limited(upload.parent) as con, pytest.raises(duckdb.Error):
        con.sql(f"SELECT * FROM read_csv('{other}')").fetchall()


def test_sibling_folder_with_the_same_start_is_refused(tmp_path: Path) -> None:
    upload = _write(tmp_path / "upload" / "data.csv", "a,b\n1,2\n")
    sibling = _write(tmp_path / "upload-other" / "secret.csv", "a,b\n3,4\n")
    with connect_limited(upload.parent) as con, pytest.raises(duckdb.Error):
        con.sql(f"SELECT * FROM read_csv('{sibling}')").fetchall()


def test_settings_are_applied_and_locked(tmp_path: Path) -> None:
    with connect_limited(tmp_path) as con:
        threads = con.sql("SELECT current_setting('threads')").fetchone()
        external = con.sql(
            "SELECT current_setting('enable_external_access')"
        ).fetchone()
        assert threads == (1,)
        assert external == (False,)
        with pytest.raises(duckdb.Error):
            con.execute("SET memory_limit = '4GB'")
        with pytest.raises(duckdb.Error):
            con.execute("SET enable_external_access = true")


def test_extensions_cannot_be_installed(tmp_path: Path) -> None:
    with connect_limited(tmp_path) as con, pytest.raises(duckdb.Error):
        con.execute("INSTALL httpfs")


def test_long_query_is_interrupted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(wrangling, "TIME_LIMIT_SECONDS", 0.5)
    started = time.monotonic()
    with connect_limited(tmp_path) as con, pytest.raises(duckdb.Error):
        con.sql("SELECT sum(i * i) FROM range(100000000000) t(i)").fetchall()
    assert time.monotonic() - started < 10


def test_largest_allowed_file_still_previews(tmp_path: Path) -> None:
    # About 9.5 MB: just under the 10 MB upload limit.
    row = "Ada Lovelace,36,London,mathematician and writer,1843-07-01\n"
    count = 9_500_000 // len(row)
    path = tmp_path / "big.csv"
    path.write_text("name,age,city,note,date\n" + row * count)
    result = preview_csv(path)
    assert result.row_count == count
