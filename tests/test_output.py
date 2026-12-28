"""Published values, compared with figures read by hand from the Clerk's own workbooks."""

from decimal import Decimal

import duckdb
import pytest

from taxcode_rates.config import OUTPUT, ROOT, TABLE

FILES = (OUTPUT / TABLE / "*" / "*.parquet").as_posix()

pytestmark = pytest.mark.skipif(not (OUTPUT / TABLE).exists(), reason="nothing published yet")


def published(year: int, tax_code: str, columns: str) -> tuple[object, ...]:
    [row] = duckdb.execute(
        f"SELECT {columns} FROM read_parquet('{FILES}', hive_partitioning = true) "
        "WHERE tax_year = ? AND tax_code = ?",
        [year, tax_code],
    ).fetchall()
    return tuple(row)


@pytest.mark.parametrize(
    ("year", "tax_code", "municipal", "secondary", "primary", "composite"),
    [
        # Evanston 2025: 1.382757 is the city's AuthRate. Adding it up per fund would double it.
        (2025, "17001", "1.382757", "1.924472", "3.023065", "7.328048"),
        # Chicago 2025: 1.666599 city and library, 0.131255 school building fund.
        (2025, "70001", "1.797854", "3.832979", None, "6.853152"),
        # Chicago 2024 with Special Service Area 18: 1.614882 + 0.129569 + 0.547656.
        (2024, "73107", "2.292107", "3.630964", None, "7.166262"),
        # Frankfort 2006, half-numbered school districts.
        (2006, "32144", "0.392", "1.626", "3.043", "6.918"),
        # Burbank 2002, corrected legacy row.
        (2002, "36082", "1.766", "1.796", "2.945", "8.925"),
    ],
)
def test_known_rates(
    year: int, tax_code: str, municipal: str, secondary: str, primary: str | None, composite: str
) -> None:
    expected = tuple(
        None if v is None else Decimal(v) for v in (municipal, secondary, primary, composite)
    )
    assert (
        published(
            year,
            tax_code,
            "municipal_rate, secondary_school_rate, primary_school_rate, composite_rate",
        )
        == expected
    )


def test_2025_tif_missing_from_the_rate_file_is_added() -> None:
    assert published(2025, "28107", "tax_code_type, tif_agency") == ("tif", "030950502")


def test_arrearage_codes_and_the_similar_chicago_codes() -> None:
    assert published(2022, "10421", "tax_code_type, original_tax_code") == ("arrearage", "10021")
    assert published(2005, "73404", "tax_code_type, original_tax_code") == ("arrearage", "73004")
    assert published(2024, "74504", "tax_code_type, original_tax_code") == ("standard", None)


@pytest.mark.parametrize(
    ("year", "tax_code", "published_pct", "estimate"),
    [
        (2022, "15004", "71.218902", None),  # the Clerk's own figure
        (2025, "15004", None, "78.513855"),  # 107,156,515 / 136,481,027
        (2025, "77169", None, "0"),  # no EAV
        (2025, "17001", None, None),  # not in a TIF
    ],
)
def test_tif_percent(
    year: int, tax_code: str, published_pct: str | None, estimate: str | None
) -> None:
    expected = tuple(None if v is None else Decimal(v) for v in (published_pct, estimate))
    columns = "tif_distribution_pct, estimated_tif_distribution_pct"
    assert published(year, tax_code, columns) == expected


def test_files_are_sorted_by_tax_code() -> None:
    for file in (OUTPUT / TABLE).glob("*/*.parquet"):
        codes = [
            r[0]
            for r in duckdb.execute(
                "SELECT tax_code FROM read_parquet(?, file_row_number = true) "
                "ORDER BY file_row_number",
                [str(file)],
            ).fetchall()
        ]
        assert codes == sorted(codes)


def test_only_the_last_year_is_provisional_and_it_repeats_the_year_before() -> None:
    table = f"read_parquet('{FILES}', hive_partitioning = true)"
    status = duckdb.execute(
        f"SELECT DISTINCT tax_year, year_status FROM {table} ORDER BY 1"
    ).fetchall()
    last = status[-1][0]
    assert [row[1] for row in status] == ["final"] * (len(status) - 1) + ["provisional"]
    districts = (
        "tax_code, tax_code_type, municipality, municipality_agency, secondary_agency, "
        "primary_agency, tif_agency"
    )
    this, before = (
        duckdb.execute(
            f"SELECT {districts} FROM {table} WHERE tax_year = ? ORDER BY 1", [year]
        ).fetchall()
        for year in (last, last - 1)
    )
    assert this == before
    assert duckdb.execute(
        f"SELECT count(composite_rate), count(*) - count(estimated_composite_rate) "
        f"FROM {table} WHERE tax_year = ?",
        [last],
    ).fetchall() == [(0, 0)]


def test_legacy_view_uses_fractions(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(ROOT)
    connection = duckdb.connect()
    connection.execute((ROOT / "sql" / "legacy_view.sql").read_text(encoding="utf-8"))
    [row] = connection.execute(
        'SELECT taxcoderate, "Muni agencyrate", TaxcodeType FROM tbl_taxcode2MajorAgencies '
        "WHERE taxcode = 17001 AND taxyear = DATE '2025-01-01'"
    ).fetchall()
    assert row == (pytest.approx(0.07328048), pytest.approx(0.01382757), "00")
