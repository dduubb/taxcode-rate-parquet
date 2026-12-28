"""Read the Clerk's "tax code agency rates" workbooks.

The Clerk changes the column order and headings from year to year, so columns are matched by
name. Rates are percentages, for example 7.328048 means 7.328048 percent.

Since 2024 the Clerk lists some agencies once per fund (Corporate, Library Fund, ...). On those
rows AuthRate is the agency's total, repeated on every fund row, and SubRate is the fund's share.
Adding up AuthRate would count the agency several times.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

import openpyxl
import xlrd

SIX_PLACES = Decimal("0.000001")

# Our column -> the Clerk's headings, lower case, letters only.
HEADINGS: dict[str, tuple[str, ...]] = {
    "tax_code": ("taxcode", "code"),
    "agency_number": ("legacynum", "agency"),  # LegacyNum is the fund's own number (2024 on)
    "agency_name": ("agencyname", "authorityname"),
    "composite_rate": ("taxcoderate", "coderate"),
    "agency_rate": ("agencyrate", "agrate"),
    "authority": ("authority",),
    "fund": ("subagency",),
    "fund_rate": ("subrate",),
    "authority_rate": ("authrate",),
    "tax_year": ("taxyear", "ty"),
}
ALWAYS_REQUIRED = ("tax_code", "agency_number", "agency_name", "composite_rate")
FUND_COLUMNS = ("authority", "fund", "fund_rate", "authority_rate")


class SourceError(ValueError):
    """A source file is not what we expect. Nothing is published."""


@dataclass(frozen=True)
class AgencyRate:
    """One agency (or agency fund) on one tax code in one tax year."""

    tax_year: int
    tax_code: str
    agency_number: str
    agency_name: str
    fund: str  # "" unless the Clerk lists the agency by fund
    agency_rate: Decimal
    composite_rate: Decimal


def is_tif(agency_name: str) -> bool:
    """TIF agencies receive increment. They do not levy a rate."""
    return agency_name.upper().startswith("TIF")


def match_headings(
    header: Sequence[object], headings: dict[str, tuple[str, ...]]
) -> dict[str, int]:
    """Map our column names to positions, whatever the order or the exact heading."""
    names = [re.sub("[^a-z]", "", str(value or "").lower()) for value in header]
    columns: dict[str, int] = {}
    for ours, theirs in headings.items():
        for name in theirs:
            if name in names:
                columns[ours] = names.index(name)
                break
    return columns


def find_columns(header: Sequence[object]) -> dict[str, int]:
    """Find the agency rate columns, or say which are missing."""
    columns = match_headings(header, HEADINGS)
    missing = [name for name in ALWAYS_REQUIRED if name not in columns]
    if "agency_rate" not in columns:
        missing += [n for n in FUND_COLUMNS if n not in columns]
    if missing:
        raise SourceError(f"missing columns {missing}; the headings are {list(header)}")
    return columns


def _rate(value: object, where: str) -> Decimal:
    try:
        return Decimal(str(value).strip()).quantize(SIX_PLACES)
    except InvalidOperation as error:
        raise SourceError(f"{where}: {value!r} is not a rate") from error


def cell_text(value: object) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return re.sub(r"\s+", " ", str(value if value is not None else "")).strip()


def parse_rows(tax_year: int, rows: Iterable[Sequence[object]]) -> list[AgencyRate]:
    """Turn a sheet (heading row first) into agency rates."""
    iterator = iter(rows)
    columns = find_columns(next(iterator))
    data = [row for row in iterator if any(value not in (None, "") for value in row)]

    def cell(row: Sequence[object], name: str) -> object:
        return row[columns[name]]

    by_fund = "agency_rate" not in columns
    rows_per_authority = (
        Counter((cell_text(cell(r, "tax_code")), cell_text(cell(r, "authority"))) for r in data)
        if by_fund
        else Counter()
    )

    parsed: list[AgencyRate] = []
    for number, row in enumerate(data, start=2):
        where = f"{tax_year} row {number}"
        if "tax_year" in columns and cell_text(cell(row, "tax_year")) != str(tax_year):
            raise SourceError(f"{where}: tax year is {cell(row, 'tax_year')!r}")
        tax_code, agency = cell_text(cell(row, "tax_code")), cell_text(cell(row, "agency_number"))
        name = cell_text(cell(row, "agency_name"))
        if not re.fullmatch(r"\d{5}", tax_code) or not re.fullmatch(r"\d{9}", agency):
            raise SourceError(f"{where}: bad tax code {tax_code!r} or agency {agency!r}")
        if is_tif(name):
            rate = Decimal(0)  # the 2024 and 2025 files show AuthRate = 1 on TIF rows
        elif not by_fund:
            rate = _rate(cell(row, "agency_rate"), where)
        elif rows_per_authority[tax_code, cell_text(cell(row, "authority"))] == 1:
            # The total is right even where SubRate is misprinted (080180021 in 2024).
            rate = _rate(cell(row, "authority_rate"), where)
        else:
            rate = _rate(cell(row, "fund_rate"), where)
        composite = _rate(cell(row, "composite_rate"), where)
        fund = cell_text(cell(row, "fund")) if by_fund else ""
        parsed.append(AgencyRate(tax_year, tax_code, agency, name, fund, rate, composite))
    if not parsed:
        raise SourceError(f"{tax_year}: the sheet has no data rows")
    return parsed


def sheet_rows(path: Path) -> Iterator[Sequence[object]]:
    """The first worksheet, from either Excel format."""
    if path.suffix.lower() == ".xls":
        sheet = xlrd.open_workbook(path).sheet_by_index(0)
        for index in range(sheet.nrows):
            yield sheet.row_values(index)
    else:
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
        yield from workbook.worksheets[0].iter_rows(values_only=True)
        workbook.close()


def read_workbook(path: Path) -> list[AgencyRate]:
    """Read `YYYY-tax-code-agency-rates.xls[x]`. The year comes from the file name."""
    try:
        return parse_rows(int(path.name[:4]), sheet_rows(path))
    except SourceError as error:
        raise SourceError(f"{path.name}: {error}") from error
