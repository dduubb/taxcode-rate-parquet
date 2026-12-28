"""Finding and saving the Clerk's workbooks, without using the network."""

import csv
import io
import zipfile
from pathlib import Path

import pytest

from taxcode_rates.clerk import SourceError
from taxcode_rates.fetch import LOG_FIELDS, RATES, TIF, discover, fetch_new_years

PAGE = """
<a href="/sites/default/files/2026-09/2025-tax-code-agency-rates.xlsx">2025</a>
<a href="/sites/default/files/2026-11/2025-agency-rate-report-tables.xlsx">2025</a>
<a href="/publication/2025-tax-rate-report">2025</a>
<a href="/sites/default/files/old/TaxcodeAgencyFile2006.xls">2006</a>
"""


TIF_PAGE = """
<a href="/sites/default/files/2026-10/2025-tif-agency-distribution-report.xlsx">Summary</a>
<a href="/publication/2025-tif-agency-distribution-report">Summary</a>
<a href="/sites/default/files/2022-02/2014%20TIF%20Distribution%20Summary.xls">Summary</a>
<a href="/sites/default/files/2026-10/2025-tif-pin-list.xlsx">PINs</a>
"""


def test_tif_summaries_are_found_with_the_year_from_the_file_name() -> None:
    assert sorted(discover(TIF_PAGE, TIF)) == [2014, 2025]


def workbook_bytes() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("xl/workbook.xml", "<workbook/>")
    return buffer.getvalue()


def test_only_tax_code_agency_workbooks_are_found() -> None:
    assert {year: url.rsplit("/", 1)[-1] for year, url in discover(PAGE, RATES).items()} == {
        2025: "2025-tax-code-agency-rates.xlsx",
        2006: "TaxcodeAgencyFile2006.xls",
    }


@pytest.mark.parametrize("page", ["<p>moved</p>", PAGE.replace(">2006<", ">Download<")])
def test_an_unexpected_page_is_refused(page: str) -> None:
    with pytest.raises(SourceError):
        discover(page, RATES)


def test_new_year_is_saved_and_logged_and_existing_year_is_left_alone(tmp_path: Path) -> None:
    log = tmp_path / "clerk_files.csv"
    log.write_text(",".join(LOG_FIELDS) + "\n", encoding="utf-8")
    existing = tmp_path / "2006-tax-code-agency-rates.xls"
    existing.write_bytes(b"already here")
    (tmp_path / "2014-tif-agency-distribution-summary.xls").write_bytes(b"already here")
    pages = {RATES.index_url: PAGE.encode(), TIF.index_url: TIF_PAGE.encode()}

    def get(url: str) -> bytes:
        return pages.get(url, workbook_bytes())

    assert fetch_new_years(folder=tmp_path, log=log, get=get) == [
        "added 2025-tax-code-agency-rates.xlsx",
        "added 2025-tif-agency-distribution-summary.xlsx",
    ]
    assert existing.read_bytes() == b"already here"
    with log.open(encoding="utf-8", newline="") as stream:
        assert [row["tax_year"] for row in csv.DictReader(stream)] == ["2025", "2025"]
    assert fetch_new_years(folder=tmp_path, log=log, get=get) == [
        "No new or changed files on the Clerk's site."
    ]


def test_an_error_page_is_not_saved_as_a_workbook(tmp_path: Path) -> None:
    log = tmp_path / "clerk_files.csv"
    log.write_text(",".join(LOG_FIELDS) + "\n", encoding="utf-8")
    with pytest.raises(SourceError, match="not a"):
        fetch_new_years(folder=tmp_path, log=log, get=lambda url: PAGE.encode())
    assert not list(tmp_path.glob("*.xls*"))
