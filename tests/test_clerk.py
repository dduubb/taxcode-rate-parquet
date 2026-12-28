"""Reading the Clerk's sheets: headings, funds, TIF rows and bad data."""

from decimal import Decimal

import pytest

from taxcode_rates.clerk import SourceError, parse_rows

HEADINGS_2006 = ["Tax code", "Agency", "Agency Name", "Agency Rate", "Tax code Rate"]
HEADINGS_2022 = ["Tax Year", "TaxCode", "Agency", "AgencyName", "AgRate", "CodeRate"]
HEADINGS_2024 = [
    "TY2024",
    "Code24",
    "Authority",
    "Agency",
    "LegacyNum",
    "AuthorityName",
    "SubAgency24",
    "SubRate24",
    "PensionRate24",
    "AuthRate24",
    "CodeRate24",
]
HEADINGS_2025 = [
    "Tax Year",
    "Tax Code",
    "Authority",
    "Agency",
    "LegacyNum",
    "Authority Name",
    "SubAgency",
    "SubRate",
    "PensionRate",
    "AuthRate",
    "Code Rate",
]


def test_text_rates_and_leading_zeros_are_kept() -> None:
    [row] = parse_rows(
        2006, [HEADINGS_2006, ["10001", "010010000", "COUNTY  OF COOK", "0.500", "5.525"]]
    )
    assert row.agency_number == "010010000"
    assert row.agency_name == "COUNTY OF COOK"
    assert row.agency_rate == Decimal("0.5")


def test_columns_are_found_by_name_when_the_order_changes() -> None:
    [row] = parse_rows(
        2022, [HEADINGS_2022, [2022, "10001", "010010000", "COUNTY OF COOK", 0.431, 7.541]]
    )
    assert (row.tax_code, row.agency_rate, row.composite_rate) == (
        "10001",
        Decimal("0.431"),
        Decimal("7.541"),
    )


@pytest.mark.parametrize(("year", "headings"), [(2024, HEADINGS_2024), (2025, HEADINGS_2025)])
def test_funds_use_their_own_share_not_the_repeated_total(year: int, headings: list[str]) -> None:
    rows = parse_rows(
        year,
        [
            headings,
            [
                year,
                "17001",
                "303800",
                "030380000",
                "030380000",
                "CITY",
                "CORPORATE",
                1.1512979999999997,
                0.4,
                1.382757,
                7.3,
            ],
            [
                year,
                "17001",
                "303800",
                "030380000",
                "030380001",
                "CITY",
                "LIBRARY FUND",
                0.214501,
                0,
                1.382757,
                7.3,
            ],
            [
                year,
                "17001",
                "303800",
                "030380000",
                "030380002",
                "CITY",
                "GENERAL ASSISTANCE",
                0.016958,
                0.4,
                1.382757,
                7.3,
            ],
        ],
    )
    assert sum(row.agency_rate for row in rows) == Decimal("1.382757")
    assert [row.agency_number for row in rows] == ["030380000", "030380001", "030380002"]


def test_single_row_agency_uses_the_total_when_the_share_is_misprinted() -> None:
    [row] = parse_rows(
        2024,
        [
            HEADINGS_2024,
            [
                2024,
                "12226",
                "801830",
                "080180021",
                "080180021",
                "MWRD BOND",
                "",
                0.00112,
                None,
                0.059027,
                9.267443,
            ],
        ],
    )
    assert row.agency_rate == Decimal("0.059027")


def test_tif_rows_never_carry_a_rate() -> None:
    [row] = parse_rows(
        2025,
        [
            HEADINGS_2025,
            [
                "2025",
                "15004",
                "TT1501",
                "020060500",
                "020060500",
                "TIF TOWN OF CICERO",
                None,
                None,
                None,
                1,
                11.49,
            ],
        ],
    )
    assert row.agency_rate == 0


@pytest.mark.parametrize(
    ("rows", "message"),
    [
        ([["Tax code", "Agency", "Agency Name", "Tax code Rate"]], "missing columns"),
        ([HEADINGS_2006], "no data rows"),
        ([HEADINGS_2006, ["1001", "010010000", "X", "1", "1"]], "bad tax code"),
        ([HEADINGS_2006, ["10001", "10010000", "X", "1", "1"]], "bad tax code"),
        ([HEADINGS_2006, ["10001", "010010000", "X", "n/a", "1"]], "is not a rate"),
        ([HEADINGS_2022, [2021, "10001", "010010000", "X", 1, 1]], "tax year is 2021"),
    ],
)
def test_unexpected_sheets_are_refused(rows: list[list[object]], message: str) -> None:
    with pytest.raises(SourceError, match=message):
        parse_rows(2022, rows)
