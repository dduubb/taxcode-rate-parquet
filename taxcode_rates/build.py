"""Read the inputs, build the table, check it, and publish it to output/."""

from __future__ import annotations

import csv
import hashlib
import json
import tempfile
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor
from decimal import Decimal
from pathlib import Path

import duckdb
import pyarrow as pa

from . import checks
from .clerk import SIX_PLACES, AgencyRate, SourceError, read_workbook
from .config import CLERK_INPUTS, LEGACY_INPUTS, RATE_FILES, REFERENCE, TABLE, TIF_FILES
from .tif import TifShare, read_tif_workbook

RATE = pa.decimal128(9, 6)
AGENCY_RATE_SCHEMA = pa.schema(
    [
        ("tax_year", pa.int16()),
        ("tax_code", pa.string()),
        ("agency_number", pa.string()),
        ("agency_name", pa.string()),
        ("fund", pa.string()),
        ("agency_rate", RATE),
        ("composite_rate", RATE),
    ]
)

TIF_SCHEMA = pa.schema(
    [
        ("tax_year", pa.int16()),
        ("tax_code", pa.string()),
        ("tif_agency", pa.string()),
        ("eav", pa.decimal128(18, 2)),
        ("increment", pa.decimal128(18, 2)),
        ("published_pct", RATE),
        ("pin_count", pa.int32()),
    ]
)


class PublishError(RuntimeError):
    """A check failed. output/ is left as it was."""


def to_arrow(rows: Iterable[AgencyRate]) -> pa.Table:
    return pa.Table.from_pylist([vars(row) for row in rows], schema=AGENCY_RATE_SCHEMA)


def tif_to_arrow(rows: Iterable[TifShare]) -> pa.Table:
    return pa.Table.from_pylist([vars(row) for row in rows], schema=TIF_SCHEMA)


def _read_to_arrow(path: Path) -> pa.Table:
    return to_arrow(read_workbook(path))


def _read_tif_to_arrow(path: Path) -> pa.Table:
    return tif_to_arrow(read_tif_workbook(path))


def clerk_files(series: str, folder: Path = CLERK_INPUTS) -> list[Path]:
    """The Clerk workbooks of one series, one per year."""
    files = sorted(p for p in folder.glob(f"*{series}.xls*") if p.name[:4].isdigit())
    years = [path.name[:4] for path in files]
    if len(set(years)) != len(years):
        raise SourceError(f"two files for the same year: {[path.name for path in files]}")
    return files


def load_sources(connection: duckdb.DuckDBPyConnection) -> None:
    """Create agency_rates and tif_summary from the legacy file and every Clerk workbook."""
    connection.execute(
        "CREATE OR REPLACE TABLE agency_rates AS "
        "SELECT * EXCLUDE (agency_rate, composite_rate), '' AS fund, agency_rate, composite_rate "
        "FROM read_parquet(?)",
        [str(LEGACY_INPUTS / "*.parquet")],
    )
    with ProcessPoolExecutor() as pool:
        rates = pool.map(_read_to_arrow, clerk_files(RATE_FILES))
        shares = pool.map(_read_tif_to_arrow, clerk_files(TIF_FILES))
        for table in rates:
            insert_rates(connection, table)
        load_tif_summary(connection, pa.concat_tables([TIF_SCHEMA.empty_table(), *shares]))


def load_tif_summary(connection: duckdb.DuckDBPyConnection, table: pa.Table) -> None:
    connection.register("incoming", table)
    connection.execute("CREATE OR REPLACE TABLE tif_summary AS SELECT * FROM incoming")
    connection.unregister("incoming")


def insert_rates(connection: duckdb.DuckDBPyConnection, table: pa.Table) -> None:
    connection.register("incoming", table)
    connection.execute("INSERT INTO agency_rates BY NAME SELECT * FROM incoming")
    connection.unregister("incoming")


def load_reference(connection: duckdb.DuckDBPyConnection, folder: Path = REFERENCE) -> None:
    """Load the lookups. Codes and agency numbers stay text to keep leading zeros."""
    for table in ("agencies", "townships", "arrearage_codes"):
        connection.execute(
            f"CREATE OR REPLACE TABLE {table} AS "
            "SELECT * FROM read_csv(?, header = true, all_varchar = true)",
            [str(folder / f"{table}.csv")],
        )
    connection.execute(
        "CREATE OR REPLACE TABLE tif_percent_before_2014 AS "
        "SELECT * FROM read_csv(?, header = true, columns = "
        "{'tax_year': 'SMALLINT', 'tax_code': 'VARCHAR', 'tif_distribution_pct': 'DECIMAL(9,6)'})",
        [str(folder / "tif_distribution_percent_2006_2013.csv")],
    )
    connection.execute(
        "CREATE OR REPLACE TABLE estimated_agency_rates AS "
        "SELECT * FROM read_csv(?, header = true, columns = "
        "{'tax_year': 'SMALLINT', 'agency_number': 'VARCHAR', "
        "'estimated_rate': 'DECIMAL(9,6)', 'source': 'VARCHAR'})",
        [str(folder / "estimated_agency_rates.csv")],
    )


def apply_corrections(connection: duckdb.DuckDBPyConnection, folder: Path = REFERENCE) -> int:
    """Apply reference/source_corrections.csv. A correction that no longer fits is an error."""
    with (folder / "source_corrections.csv").open(encoding="utf-8", newline="") as stream:
        corrections = list(csv.DictReader(stream))
    for row in corrections:
        key = [int(row["tax_year"]), row["tax_code"], row["agency_number"]]
        where = "tax_year = ? AND tax_code = ? AND agency_number = ?"
        found = connection.execute(
            f"SELECT agency_rate FROM agency_rates WHERE {where}", key
        ).fetchall()
        if row["action"] == "set_rate":
            if found != [(Decimal(row["old_rate"]).quantize(SIX_PLACES),)]:
                raise SourceError(f"correction {key}: the source now shows {found}; review it")
            connection.execute(
                f"UPDATE agency_rates SET agency_rate = ?::DECIMAL(9,6) WHERE {where}",
                [row["new_rate"], *key],
            )
        elif row["action"] == "add_tif":
            if found:
                raise SourceError(f"correction {key}: the source has this row now; remove it")
            composite = connection.execute(
                "SELECT max(composite_rate) FROM agency_rates WHERE tax_year = ? AND tax_code = ?",
                key[:2],
            ).fetchall()[0][0]
            if composite is None:
                raise SourceError(f"correction {key}: the tax code is not in the source")
            connection.execute(
                "INSERT INTO agency_rates BY NAME SELECT ? AS tax_year, ? AS tax_code, "
                "? AS agency_number, ? AS agency_name, '' AS fund, "
                "0 AS agency_rate, ? AS composite_rate",
                [*key, row["agency_name"], composite],
            )
        else:
            raise SourceError(f"correction {key}: unknown action {row['action']!r}")
    return len(corrections)


def add_provisional_year(connection: duckdb.DuckDBPyConnection) -> None:
    """Add the year after the last published one, so first installment bills have districts.

    It copies the last year's tax codes and agencies. An agency's rate is the one in
    reference/estimated_agency_rates.csv, or else last year's, and the total is added up again.
    When the Clerk's file for that year arrives, the real rows take its place.
    """
    connection.execute(
        "CREATE OR REPLACE TABLE provisional_year AS "
        "SELECT (max(tax_year) + 1)::SMALLINT AS tax_year FROM agency_rates"
    )
    connection.execute(
        """
        INSERT INTO agency_rates BY NAME
        WITH copied AS (
            SELECT p.tax_year, r.tax_code, r.agency_number, max(r.agency_name) AS agency_name,
                '' AS fund, coalesce(max(e.estimated_rate), sum(r.agency_rate)) AS agency_rate
            FROM agency_rates AS r
            JOIN provisional_year AS p ON r.tax_year = p.tax_year - 1
            LEFT JOIN estimated_agency_rates AS e
                ON e.tax_year = p.tax_year AND e.agency_number = r.agency_number
            GROUP BY p.tax_year, r.tax_code, r.agency_number
        )
        SELECT *, sum(agency_rate) OVER (PARTITION BY tax_code) AS composite_rate FROM copied
        """
    )


def transform(connection: duckdb.DuckDBPyConnection) -> None:
    connection.execute(Path(__file__).with_name("transform.sql").read_text(encoding="utf-8"))


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_partitions(connection: duckdb.DuckDBPyConnection, staging: Path) -> dict[int, int]:
    """Write one sorted file per tax year, read them all back, and compare with the table."""
    years: dict[int, int] = dict(
        connection.execute(
            f"SELECT tax_year, count(*) FROM {TABLE} GROUP BY 1 ORDER BY 1"
        ).fetchall()
    )
    for year in years:
        folder = staging / f"tax_year={year}"
        folder.mkdir()
        target = (folder / "data.parquet").as_posix().replace("'", "''")
        connection.execute(
            f"COPY (SELECT * EXCLUDE (tax_year) FROM {TABLE} WHERE tax_year = {year} "
            f"ORDER BY tax_code) TO '{target}' "
            "(FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE 100000)"
        )
    stored = (staging / "*" / "*.parquet").as_posix().replace("'", "''")
    written = (
        f"SELECT * FROM read_parquet('{stored}', hive_partitioning = true, "
        "hive_types = {'tax_year': SMALLINT})"
    )
    built = f"SELECT * EXCLUDE (tax_year), tax_year FROM {TABLE}"
    for left, right in ((built, written), (written, built)):
        if connection.execute(f"({left}) EXCEPT ALL ({right}) LIMIT 1").fetchall():
            raise PublishError("the files read back differently from the table that was built")
    return years


def publish(staging: Path, target: Path) -> None:
    """Copy the verified files that changed, then remove years that are no longer built."""
    new = {path.relative_to(staging): path.read_bytes() for path in staging.rglob("*.parquet")}
    for name, content in new.items():
        destination = target / name
        if not destination.exists() or destination.read_bytes() != content:
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(content)
    for path in list(target.rglob("*.parquet")):
        if path.relative_to(target) not in new:
            path.unlink()


def write_output(
    connection: duckdb.DuckDBPyConnection, output: Path, warnings: dict[str, list[str]]
) -> dict[int, int]:
    """Write and verify in a temporary folder first, so a bad build never reaches output/."""
    with tempfile.TemporaryDirectory() as folder:
        years = write_partitions(connection, Path(folder))
        publish(Path(folder), output / TABLE)
    manifest = {
        "table": TABLE,
        "grain": ["tax_year", "tax_code"],
        "partitioned_by": ["tax_year"],
        "sorted_by": ["tax_code"],
        "rate_unit": "percent",
        "provisional_tax_year": max(years),
        "rows": sum(years.values()),
        "rows_by_tax_year": years,
        "columns": [row[0] for row in connection.execute(f"DESCRIBE {TABLE}").fetchall()],
        "warnings": warnings,
        "inputs_sha256": {
            path.name: _sha256(path)
            for path in [
                *sorted(LEGACY_INPUTS.glob("*.parquet")),
                *clerk_files(RATE_FILES),
                *clerk_files(TIF_FILES),
            ]
        },
    }
    (output / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return years


def build(output: Path) -> tuple[dict[int, int], dict[str, list[str]]]:
    """Run every step. Returns the rows per year and the warnings."""
    connection = duckdb.connect()
    connection.execute("SET threads = 1")  # the same input gives the same files
    load_sources(connection)
    load_reference(connection)
    apply_corrections(connection)
    add_provisional_year(connection)
    transform(connection)
    failures = checks.run(connection, checks.FAILURES)
    if failures:
        raise PublishError(format_findings(failures))
    warnings = checks.run(connection, checks.WARNINGS)
    return write_output(connection, output, warnings), warnings


def format_findings(findings: dict[str, list[str]]) -> str:
    lines: list[str] = []
    for title, examples in findings.items():
        lines += [f"- {title}", *(f"    {example}" for example in examples)]
    return "\n".join(lines)
