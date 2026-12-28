"""Compare output/ with the office copy of tbl_taxcode2MajorAgencies, column by column.

    python scripts/compare_with_office_table.py <path to the office parquet file>

Read-only. Needs a machine that can reach the file, so it does not run in GitHub Actions.
"""

import sys
from pathlib import Path

import duckdb

KEY = ("taxyear", "taxcode")
SKIP = (*KEY, "circa")
TOLERANCE = 1e-6  # the percent of one row is stored to 6 places here, unrounded there


def main(office_file: str) -> None:
    connection = duckdb.connect()
    root = Path(__file__).resolve().parent.parent
    view = (root / "sql" / "legacy_view.sql").read_text(encoding="utf-8")
    connection.execute(view.replace("'output/", f"'{root.as_posix()}/output/"))
    connection.execute("CREATE TABLE office AS SELECT * FROM read_parquet(?)", [office_file])
    connection.execute("CREATE TABLE ours AS SELECT * FROM tbl_taxcode2MajorAgencies")
    for title, left, right in (
        ("only in the office table", "office", "ours"),
        ("only here", "ours", "office"),
    ):
        rows = connection.execute(
            f"SELECT year(taxyear), count(*) FROM {left} ANTI JOIN {right} "
            "USING (taxyear, taxcode) GROUP BY 1 ORDER BY 1"
        ).fetchall()
        print(f"Tax codes {title}: {dict(rows) or 'none'}")
    for name, kind, *_ in connection.execute("DESCRIBE office").fetchall():
        if name in SKIP:
            continue
        a, b = f'office."{name}"', f'ours."{name}"'
        differs = f"{a} IS DISTINCT FROM {b}"
        if kind == "DOUBLE":
            differs = f"({differs}) AND NOT coalesce(abs({a} - {b}) <= {TOLERANCE}, false)"
        rows = connection.execute(
            f"SELECT year(taxyear), count(*) FROM office JOIN ours USING (taxyear, taxcode) "
            f"WHERE {differs} GROUP BY 1 ORDER BY 1"
        ).fetchall()
        print(f"{name}: {dict(rows) or 'same'}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
