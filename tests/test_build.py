"""The rules, the checks and the corrections, on small made-up tax codes."""

from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from taxcode_rates import checks
from taxcode_rates.build import (
    add_provisional_year,
    apply_corrections,
    insert_rates,
    load_reference,
    load_tif_summary,
    publish,
    tif_to_arrow,
    to_arrow,
    transform,
)
from taxcode_rates.clerk import AgencyRate, SourceError
from taxcode_rates.tif import TifShare

Row = tuple[str, str, str, str]  # tax code, agency number, name, rate
Connection = duckdb.DuckDBPyConnection
CORRECTION_HEADER = "tax_year,tax_code,agency_number,agency_name,action,old_rate,new_rate,reason\n"


@pytest.fixture
def load() -> Callable[..., Connection]:
    def _load(rows: list[Row], year: int = 2025, composite: str | None = None) -> Connection:
        connection = duckdb.connect()
        load_reference(connection)
        load_tif_summary(connection, tif_to_arrow([]))
        connection.execute("CREATE TABLE provisional_year (tax_year SMALLINT)")
        connection.execute(
            "CREATE TABLE agency_rates (tax_year SMALLINT, tax_code VARCHAR, "
            "agency_number VARCHAR, agency_name VARCHAR, fund VARCHAR, "
            "agency_rate DECIMAL(9,6), composite_rate DECIMAL(9,6))"
        )
        totals = {
            code: Decimal(composite)
            if composite
            else sum((Decimal(r[3]) for r in rows if r[0] == code), Decimal(0))
            for code, *_ in rows
        }
        insert_rates(
            connection,
            to_arrow(
                AgencyRate(year, code, agency, name, "", Decimal(rate), totals[code])
                for code, agency, name, rate in rows
            ),
        )
        return connection

    return _load


def result(connection: Connection, columns: str) -> tuple[object, ...]:
    transform(connection)
    [row] = connection.execute(f"SELECT {columns} FROM taxcode_major_agencies").fetchall()
    return tuple(row)


def test_incorporated_tax_code(load: Callable[..., Connection]) -> None:
    connection = load(
        [
            ("17001", "010010000", "COUNTY OF COOK", "0.4"),
            ("17001", "030380000", "CITY OF EVANSTON", "1.1"),
            ("17001", "030380001", "CITY OF EVANSTON", "0.2"),
            ("17001", "040270000", "SCHOOL DISTRICT C C 65", "3"),
            ("17001", "042040000", "EVANSTON TOWNSHIP HIGH SCHOOL 202", "2"),
        ]
    )
    assert result(
        connection,
        "municipality, township, tax_code_type, municipal_rate, "
        "primary_school_rate, secondary_school_rate, other_rate, composite_rate",
    ) == ("Evanston", "Evanston", "standard", Decimal("1.3"), 3, 2, Decimal("0.4"), Decimal("6.7"))


def test_unincorporated_special_service_area_is_other(load: Callable[..., Connection]) -> None:
    connection = load(
        [
            ("16173", "010010000", "COUNTY OF COOK", "0.4"),
            ("16173", "030350103", "ELK GROVE SSA", "1.8"),
        ]
    )
    assert result(connection, "municipality, municipality_agency, municipal_rate, other_rate") == (
        "Unic. Elk Grove",
        "020070000",
        0,
        Decimal("2.2"),
    )


def test_town_of_cicero_is_a_municipality(load: Callable[..., Connection]) -> None:
    connection = load(
        [
            ("15001", "020060000", "TOWN OF CICERO", "4"),
            ("15001", "020060001", "TOWN OF CICERO", "0.2"),
        ]
    )
    assert result(connection, "municipality, municipal_rate") == ("Cicero", Decimal("4.2"))


def test_school_bonds_are_other_and_x5000_districts_are_schools(
    load: Callable[..., Connection],
) -> None:
    connection = load(
        [
            ("32144", "041115000", "SCHOOL DISTRICT 157-C", "3"),
            ("32144", "040620001", "S.D. 101 BOND", "0.1"),
            ("32144", "042125000", "LINCOLNWAY HIGH SCHOOL 210", "2"),
        ]
    )
    assert result(connection, "primary_school_rate, secondary_school_rate, other_rate") == (
        3,
        2,
        Decimal("0.1"),
    )


@pytest.mark.parametrize(
    ("name", "expected"),
    [("TIF CITY OF CHICAGO-X", "tif"), ("TIF TRANSIT CITY OF CHICAGO-RPM1", "transit_tif")],
)
def test_tif_types(load: Callable[..., Connection], name: str, expected: str) -> None:
    connection = load(
        [("73105", "030210000", "CITY OF CHICAGO", "1.5"), ("73105", "030210900", name, "0")]
    )
    assert result(connection, "tax_code_type, tif_agency, municipality_agency") == (
        expected,
        "030210900",
        "030210000",
    )


def test_arrearage_code_is_typed_even_when_the_clerk_does_not_label_it(
    load: Callable[..., Connection],
) -> None:
    connection = load([("10421", "010010000", "COUNTY OF COOK", "0.4")], year=2024)
    assert result(connection, "tax_code_type, original_tax_code, municipality") == (
        "arrearage",
        "10021",
        "Barrington",
    )


@pytest.mark.parametrize(
    ("tax_code", "expected"),
    [
        ("24456", ("Skokie", "031170000", "Village of Skokie")),  # the original code is not known
        ("25490", ("Unic. Northfield", "020160000", None)),  # really unincorporated
        ("20401", (None, None, None)),  # nothing shows which it is
    ],
)
def test_arrearage_municipality(
    load: Callable[..., Connection], tax_code: str, expected: tuple[str | None, ...]
) -> None:
    connection = load([(tax_code, "010010000", "COUNTY OF COOK", "0")])
    columns = "municipality, municipality_agency, municipality_agency_name"
    assert result(connection, columns) == expected


def test_unknown_original_code_is_empty(load: Callable[..., Connection]) -> None:
    connection = load([("24456", "010010000", "COUNTY OF COOK", "0.4")], year=2024)
    assert result(connection, "tax_code_type, original_tax_code") == ("arrearage", None)


def test_new_or_reused_arrearage_codes_give_a_warning(load: Callable[..., Connection]) -> None:
    connection = load(
        [
            ("17499", "030380010", "CITY OF EVANSTON 2030 ARREARAGE", "0"),
            ("10421", "042040000", "EVANSTON TOWNSHIP HIGH SCHOOL 202", "2"),
        ]
    )
    transform(connection)
    found = checks.run(connection, checks.WARNINGS)
    assert found["arrearage tax codes not in reference/arrearage_codes.csv"] == ["17499"]
    assert found["arrearage tax codes with a school rate (has the number been reused?)"] == [
        "2025, 10421"
    ]


def test_original_code_must_exist_in_the_year_owed(load: Callable[..., Connection]) -> None:
    connection = load([("10421", "010010000", "COUNTY OF COOK", "0.4")], year=2024)
    transform(connection)
    assert any("original tax code" in title for title in checks.run(connection, checks.FAILURES))


def tif_code(load: Callable[..., Connection], *shares: TifShare) -> Connection:
    connection = load(
        [
            ("15004", "020060000", "TOWN OF CICERO", "4"),
            ("15004", "020060500", "TIF TOWN OF CICERO", "0"),
        ]
    )
    load_tif_summary(connection, tif_to_arrow(shares))
    return connection


@pytest.mark.parametrize(
    ("eav", "increment", "published", "expected"),
    [
        ("200", "50", None, (None, Decimal(25))),
        ("0", "0", None, (None, Decimal(0))),
        ("200", "50", "25", (Decimal(25), None)),  # never an estimate next to a published figure
    ],
)
def test_tif_percent_is_estimated_only_when_not_published(
    load: Callable[..., Connection],
    eav: str,
    increment: str,
    published: str | None,
    expected: tuple[Decimal | None, Decimal | None],
) -> None:
    pct = Decimal(published) if published else None
    share = TifShare(2025, "15004", "020060500", Decimal(eav), Decimal(increment), pct, 9)
    columns = "tif_distribution_pct, estimated_tif_distribution_pct"
    connection = tif_code(load, share)
    assert result(connection, columns) == expected
    assert checks.run(connection, checks.FAILURES) == {}
    assert checks.run(connection, checks.WARNINGS) == {}


def test_tif_code_without_pins_has_no_estimate(load: Callable[..., Connection]) -> None:
    share = TifShare(2024, "15004", "020060500", Decimal(0), Decimal(0), None, 0)
    other = TifShare(2024, "15005", "020060500", Decimal(0), Decimal(0), None, 3)
    connection = tif_code(load, share, other)
    transform(connection)
    assert connection.execute(
        "SELECT tax_code, estimated_tif_distribution_pct FROM tif_shares WHERE tax_year = 2024 "
        "ORDER BY 1"
    ).fetchall() == [("15004", None), ("15005", 0)]


def test_tif_code_missing_from_the_summary_has_no_estimate(load: Callable[..., Connection]) -> None:
    connection = tif_code(load)
    assert result(connection, "estimated_tif_distribution_pct") == (None,)
    assert any("TIF summary file is missing" in t for t in checks.run(connection, checks.WARNINGS))


@pytest.mark.parametrize(
    ("increment", "published", "expected"),
    [("50", "30", "no longer gives"), ("201", None, "more than the tax code's EAV")],
)
def test_bad_tif_figures_stop_the_publish(
    load: Callable[..., Connection], increment: str, published: str | None, expected: str
) -> None:
    pct = Decimal(published) if published else None
    share = TifShare(2025, "15004", "020060500", Decimal(200), Decimal(increment), pct, 9)
    connection = tif_code(load, share)
    transform(connection)
    assert any(expected in title for title in checks.run(connection, checks.FAILURES))


def test_new_tif_missing_from_the_rate_file_is_reported(load: Callable[..., Connection]) -> None:
    connection = load([("28107", "010010000", "COUNTY OF COOK", "1")])
    share = TifShare(2025, "28107", "030950502", Decimal(200), Decimal(50), None, 9)
    load_tif_summary(connection, tif_to_arrow([share]))
    transform(connection)
    found = checks.run(connection, checks.WARNINGS)
    assert found == {
        "TIF summary rows that do not match the TIF in the rate file": [
            "2025, 28107, 030950502, None"
        ]
    }


def test_year_without_rates_is_null_not_zero(load: Callable[..., Connection]) -> None:
    connection = load([("17001", "030380000", "CITY OF EVANSTON", "0")], year=1995)
    assert result(connection, "municipality, composite_rate, municipal_rate, other_rate") == (
        "Evanston",
        None,
        None,
        None,
    )


def test_good_data_passes_every_check(load: Callable[..., Connection]) -> None:
    connection = load([("17001", "030380000", "CITY OF EVANSTON", "1")])
    transform(connection)
    assert checks.run(connection, checks.FAILURES) == {}


@pytest.mark.parametrize(
    ("rows", "composite", "expected"),
    [
        ([("17001", "030380000", "A", "1")], "2", "do not add up"),
        (
            [("17001", "030380000", "A", "1"), ("17001", "030380000", "A", "1")],
            None,
            "appears twice",
        ),
        ([("17001", "042040000", "A", "1"), ("17001", "042050000", "B", "1")], None, "two schools"),
        ([("99001", "030380000", "A", "1")], None, "townships.csv"),
    ],
)
def test_bad_data_is_caught(
    load: Callable[..., Connection], rows: list[Row], composite: str | None, expected: str
) -> None:
    connection = load(rows, composite=composite)
    transform(connection)
    assert any(expected in title for title in checks.run(connection, checks.FAILURES))


EVANSTON: list[Row] = [
    ("17001", "010010000", "COUNTY OF COOK", "0.4"),
    ("17001", "030380000", "CITY OF EVANSTON", "1.1"),
    ("17001", "030380001", "CITY OF EVANSTON", "0.2"),
    ("17001", "040270000", "SCHOOL DISTRICT C C 65", "3"),
    ("17001", "042040000", "EVANSTON TOWNSHIP HIGH SCHOOL 202", "2"),
]
OFFICIAL = "composite_rate, municipal_rate, secondary_school_rate, primary_school_rate, other_rate"
ESTIMATED = ", ".join(f"estimated_{name}" for name in OFFICIAL.split(", "))


def with_estimates(connection: Connection, *lines: tuple[object, ...]) -> Connection:
    """Use these estimates instead of the reference file's, and build with a provisional year."""
    connection.execute("DELETE FROM estimated_agency_rates")
    for line in lines:
        connection.execute("INSERT INTO estimated_agency_rates VALUES (?, ?, ?, ?)", line)
    add_provisional_year(connection)
    transform(connection)
    return connection


def year_row(connection: Connection, year: int, columns: str) -> tuple[object, ...]:
    [row] = connection.execute(
        f"SELECT {columns} FROM taxcode_major_agencies WHERE tax_year = ?", [year]
    ).fetchall()
    return tuple(row)


def test_provisional_year_keeps_districts_and_estimates_rates(
    load: Callable[..., Connection],
) -> None:
    connection = with_estimates(load(EVANSTON))
    districts = "municipality_agency, secondary_agency, primary_agency, township, tax_code_type"
    assert year_row(connection, 2026, districts) == year_row(connection, 2025, districts)
    assert year_row(connection, 2026, f"year_status, {OFFICIAL}") == ("provisional", *[None] * 5)
    assert year_row(connection, 2026, ESTIMATED) == year_row(connection, 2025, OFFICIAL)
    assert year_row(connection, 2026, "estimated_rate_basis") == ("prior_year",)
    final = year_row(connection, 2025, f"year_status, estimated_rate_basis, {ESTIMATED}")
    assert final == ("final", *[None] * 6)
    assert checks.run(connection, checks.FAILURES) == {}
    assert checks.run(connection, checks.WARNINGS) == {}


def test_office_estimate_replaces_one_agency_and_the_total(load: Callable[..., Connection]) -> None:
    connection = with_estimates(
        load(EVANSTON),
        (2026, "040270000", "3.5", "levy request"),
        (2025, "042040000", "9", "a line for a final year is ignored"),
    )
    assert year_row(connection, 2026, f"estimated_rate_basis, {ESTIMATED}") == (
        "office_estimate",
        Decimal("7.2"),
        Decimal("1.3"),
        2,
        Decimal("3.5"),
        Decimal("0.4"),
    )
    assert year_row(connection, 2025, "composite_rate") == (Decimal("6.7"),)
    assert checks.run(connection, checks.FAILURES) == {}


def test_an_agency_with_several_funds_has_one_estimate(load: Callable[..., Connection]) -> None:
    connection = load([])
    funds = (("Corporate", "1"), ("Pension", "2"))
    insert_rates(
        connection,
        to_arrow(
            AgencyRate(2025, "17001", "030380000", "EVANSTON", fund, Decimal(rate), Decimal(3))
            for fund, rate in funds
        ),
    )
    with_estimates(connection, (2026, "030380000", "4", "budget"))
    assert year_row(connection, 2026, "estimated_municipal_rate") == (4,)
    assert checks.run(connection, checks.FAILURES) == {}


def test_final_year_replaces_the_provisional_one(load: Callable[..., Connection]) -> None:
    connection = load(EVANSTON)
    clerk = AgencyRate(2026, "17001", "030380000", "EVANSTON", "", Decimal(1), Decimal(1))
    insert_rates(connection, to_arrow([clerk]))
    with_estimates(connection, (2026, "030380000", "5", "left over from last year"))
    columns = "year_status, composite_rate, estimated_composite_rate"
    assert year_row(connection, 2026, columns) == ("final", 1, None)
    assert year_row(connection, 2027, columns) == ("provisional", None, 1)
    assert checks.run(connection, checks.FAILURES) == {}


def test_provisional_tif_percent_is_last_years(load: Callable[..., Connection]) -> None:
    share = TifShare(2025, "15004", "020060500", Decimal(200), Decimal(50), None, 9)
    connection = with_estimates(tif_code(load, share))
    columns = "tif_agency, tif_distribution_pct, estimated_tif_distribution_pct"
    assert year_row(connection, 2026, columns) == ("020060500", None, 25)
    assert checks.run(connection, checks.WARNINGS) == {}


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        ([(2026, "040270000", "3", "a"), (2026, "040270000", "4", "b")], "incomplete or repeated"),
        ([(2026, "040270000", "3", None)], "incomplete or repeated"),
        ([(2026, "049990000", "3", "a")], "not in the provisional year"),
        ([(2027, "040270000", "3", "a")], "not in the provisional year"),
        ([(2026, "040270000", "-1", "a")], "negative"),
    ],
)
def test_bad_estimates_stop_the_publish(
    load: Callable[..., Connection], lines: list[tuple[object, ...]], expected: str
) -> None:
    connection = with_estimates(load(EVANSTON), *lines)
    assert any(expected in title for title in checks.run(connection, checks.FAILURES))


def test_an_estimate_given_as_a_fraction_is_reported(load: Callable[..., Connection]) -> None:
    connection = with_estimates(load(EVANSTON), (2026, "040270000", "0.031", "a"))
    assert any("not a percent" in title for title in checks.run(connection, checks.WARNINGS))


def test_a_correction_is_applied_once_and_refused_when_the_source_changes(
    load: Callable[..., Connection], tmp_path: Path
) -> None:
    (tmp_path / "source_corrections.csv").write_text(
        CORRECTION_HEADER + "2025,17001,030380000,X,set_rate,0,0.964,why\n", encoding="utf-8"
    )
    connection = load([("17001", "030380000", "CITY OF EVANSTON", "0")], composite="0.964")
    assert apply_corrections(connection, tmp_path) == 1
    transform(connection)
    assert checks.run(connection, checks.FAILURES) == {}
    with pytest.raises(SourceError, match="review it"):
        apply_corrections(connection, tmp_path)


def test_publish_replaces_changed_files_and_removes_old_years(tmp_path: Path) -> None:
    staging, target = tmp_path / "staging", tmp_path / "target"
    for path, content in (
        (staging / "tax_year=2025" / "data.parquet", b"new"),
        (target / "tax_year=2025" / "data.parquet", b"old"),
        (target / "tax_year=1900" / "data.parquet", b"stale"),
    ):
        path.parent.mkdir(parents=True)
        path.write_bytes(content)
    publish(staging, target)
    assert [p.read_bytes() for p in target.rglob("*.parquet")] == [b"new"]
