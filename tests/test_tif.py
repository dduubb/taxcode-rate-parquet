"""Reading the Clerk's TIF agency distribution summaries."""

import pytest

from taxcode_rates.clerk import SourceError
from taxcode_rates.tif import parse_tif_rows

HEADINGS_2017 = [
    "TIF Agency",
    "TIF Name",
    "TIF Tax Code",
    "Tax Code Rate",
    "Tax Code EAV 2017",
    "Tax Code Frozen EAV",
    "Tax Code TIF Revenue 2017",
    "Tax Code Distribution Percent 2017",
    "Tax Code Increment 2017",
]
HEADINGS_2025 = [
    "Tax Year",
    "TIF Authority",
    "TIF Agency",
    "TIF Name",
    "TIF Code",
    "TIF Code Rate 2025",
    "PINCount",
    "Tax Code Frozen EAV",
    "Tax Code EAV 2025",
    "Tax Code Increment 20224",
    "Tax Code TIF Revenue 2025",
]


def test_published_percent_is_read_and_the_note_is_skipped() -> None:
    rows = [
        HEADINGS_2017,
        ["020060500", "TIF", "15004", 17, 200.0, 150.0, 8.5, 25.0, 50.0],
        ["*Note: Report includes Transit TIF", "", "", "", "", "", "", "", ""],
    ]
    [share] = parse_tif_rows(2017, rows)
    assert (share.tax_code, share.eav, share.increment, share.published_pct) == (
        "15004",
        200,
        50,
        25,
    )


def test_new_layout_has_no_percent() -> None:
    [share] = parse_tif_rows(
        2025,
        [
            HEADINGS_2025,
            ["2025", "TT1501", "020060500", "TIF", "15004", 11, 1253, 150, 200, 50, 5.5],
        ],
    )
    assert share.published_pct is None
    assert (share.eav, share.increment, share.pin_count) == (200, 50, 1253)


@pytest.mark.parametrize(
    ("rows", "message"),
    [
        ([["TIF Agency", "TIF Code"]], "missing columns"),
        ([HEADINGS_2017], "no data rows"),
        ([HEADINGS_2017, ["2060500", "TIF", "15004", 1, 1, 1, 1, 1, 1]], "bad tax code"),
        ([HEADINGS_2017, ["020060500", "TIF", "15004", 1, "n/a", 1, 1, 1, 1]], "is not a number"),
    ],
)
def test_unexpected_sheets_are_refused(rows: list[list[object]], message: str) -> None:
    with pytest.raises(SourceError, match=message):
        parse_tif_rows(2017, rows)
