"""Read the Clerk's "TIF agency distribution summary" workbooks (2014 on).

Each row is one TIF tax code. Through 2023 the Clerk published the TIF's share of the tax code as
"Distribution Percent". That column is gone from the 2024 file on, but the two figures it was
made from are still there: increment / EAV.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .clerk import SIX_PLACES, SourceError, cell_text, match_headings, sheet_rows

HEADINGS: dict[str, tuple[str, ...]] = {
    "tif_agency": ("tifagency",),
    "tax_code": ("tiftaxcode", "tifcode"),
    "eav": ("taxcodeeav",),
    "increment": ("taxcodeincrement",),
    "pin_count": ("pincount",),  # 2024 on
    "published_pct": ("taxcodetifdistributionpercent", "taxcodedistributionpercent",
                      "taxcodedistribution"),
}  # fmt: skip
REQUIRED = ("tif_agency", "tax_code", "eav", "increment")


@dataclass(frozen=True)
class TifShare:
    """The TIF's part of one tax code in one tax year."""

    tax_year: int
    tax_code: str
    tif_agency: str
    eav: Decimal
    increment: Decimal
    published_pct: Decimal | None
    pin_count: int | None  # None when the file does not say


def _number(value: object, where: str) -> Decimal:
    try:
        return Decimal(str(value).strip())
    except InvalidOperation as error:
        raise SourceError(f"{where}: {value!r} is not a number") from error


def parse_tif_rows(tax_year: int, rows: Iterable[Sequence[object]]) -> list[TifShare]:
    """Turn a sheet (heading row first) into TIF shares. Notes below the table are skipped."""
    iterator = iter(rows)
    header = next(iterator)
    columns = match_headings(header, HEADINGS)
    missing = [name for name in REQUIRED if name not in columns]
    if missing:
        raise SourceError(f"missing columns {missing}; the headings are {list(header)}")

    parsed: list[TifShare] = []
    for number, row in enumerate(iterator, start=2):
        where = f"{tax_year} row {number}"
        tax_code = cell_text(row[columns["tax_code"]])
        if not tax_code:
            continue
        agency = cell_text(row[columns["tif_agency"]])
        if not re.fullmatch(r"\d{5}", tax_code) or not re.fullmatch(r"\d{9}", agency):
            raise SourceError(f"{where}: bad tax code {tax_code!r} or agency {agency!r}")
        published = None
        if "published_pct" in columns:
            published = _number(row[columns["published_pct"]], where).quantize(SIX_PLACES)
        eav = _number(row[columns["eav"]], where)
        increment = _number(row[columns["increment"]], where)
        pins = None
        if "pin_count" in columns:
            pins = int(_number(row[columns["pin_count"]], where))
        parsed.append(TifShare(tax_year, tax_code, agency, eav, increment, published, pins))
    if not parsed:
        raise SourceError(f"{tax_year}: the sheet has no data rows")
    return parsed


def read_tif_workbook(path: Path) -> list[TifShare]:
    """Read `YYYY-tif-agency-distribution-summary.xls[x]`. The year comes from the file name."""
    try:
        return parse_tif_rows(int(path.name[:4]), sheet_rows(path))
    except SourceError as error:
        raise SourceError(f"{path.name}: {error}") from error
