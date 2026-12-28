"""Checks that must pass before anything is published, and warnings for a person to read."""

from __future__ import annotations

import duckdb

from .config import MAX_TAX_CODE_DROP

# Each query returns the offending rows. Any row at all stops the publish.
FAILURES: dict[str, str] = {
    "an agency (or the same fund of an agency) appears twice on a tax code": """
        SELECT tax_year, tax_code, agency_number, fund, count(*) FROM agency_rates
        GROUP BY ALL HAVING count(*) > 1""",
    "a tax code has more than one composite rate": """
        SELECT tax_year, tax_code FROM agency_rates WHERE composite_rate <> 0
        GROUP BY ALL HAVING count(DISTINCT composite_rate) > 1""",
    "agency rates do not add up to the composite rate": """
        SELECT tax_year, tax_code, sum(agency_rate) AS added_up, max(composite_rate) AS published
        FROM agency_rates GROUP BY ALL HAVING sum(agency_rate) <> max(composite_rate)""",
    "a tax code has two municipalities, two schools of a level, or two TIFs": """
        SELECT tax_year, tax_code FROM classified GROUP BY ALL
        HAVING count(DISTINCT agency_number) FILTER (is_municipal AND is_main AND NOT is_tif) > 1
            OR count(DISTINCT agency_number) FILTER (is_secondary AND is_main) > 1
            OR count(DISTINCT agency_number) FILTER (is_primary AND is_main) > 1
            OR count(DISTINCT agency_number) FILTER (is_tif) > 1""",
    "a rate is negative": """
        SELECT tax_year, tax_code FROM taxcode_major_agencies
        WHERE least(composite_rate, municipal_rate, secondary_school_rate, primary_school_rate,
                    other_rate, estimated_composite_rate, estimated_municipal_rate,
                    estimated_secondary_school_rate, estimated_primary_school_rate,
                    estimated_other_rate) < 0""",
    "a line in reference/estimated_agency_rates.csv is incomplete or repeated": """
        SELECT tax_year, agency_number, count(*) FROM estimated_agency_rates GROUP BY ALL
        HAVING count(*) > 1 OR bool_or(tax_year IS NULL OR agency_number IS NULL
            OR estimated_rate IS NULL OR source IS NULL)""",
    "an estimated rate is for an agency or year that is not in the provisional year": """
        SELECT e.tax_year, e.agency_number FROM estimated_agency_rates AS e, provisional_year AS p
        WHERE e.tax_year > p.tax_year OR (e.tax_year = p.tax_year AND e.agency_number NOT IN
            (SELECT agency_number FROM agency_rates AS r WHERE r.tax_year = p.tax_year))""",
    "a tax code prefix is not in reference/townships.csv": """
        SELECT tax_year, tax_code FROM taxcode_major_agencies WHERE township IS NULL""",
    "an original tax code does not exist in the year owed (reference/arrearage_codes.csv)": """
        SELECT a.tax_code, a.original_tax_code, a.tax_year_owed FROM arrearage_codes AS a
        WHERE a.original_tax_code IS NOT NULL
            AND a.tax_code IN (SELECT tax_code FROM taxcode_major_agencies)
            AND NOT EXISTS (SELECT 1 FROM taxcode_major_agencies AS t
                WHERE t.tax_code = a.original_tax_code
                    AND t.tax_year = a.tax_year_owed::SMALLINT)""",
    "an arrearage code's municipality is not a known agency (reference/arrearage_codes.csv)": """
        SELECT a.tax_code, a.municipality_agency FROM arrearage_codes AS a
        WHERE a.municipality_agency IS NOT NULL
            AND a.municipality_agency NOT IN
                (SELECT agency_number FROM agencies WHERE kind = 'municipality')
            AND a.municipality_agency NOT IN
                (SELECT township_agency FROM townships
                 WHERE tax_code_prefix = left(a.tax_code, 2) AND township_agency IS NOT NULL)""",
    "a tax code is in the TIF summary twice": """
        SELECT tax_year, tax_code FROM tif_summary GROUP BY ALL HAVING count(*) > 1""",
    "a TIF increment is negative or more than the tax code's EAV": """
        SELECT tax_year, tax_code, increment, eav FROM tif_summary
        WHERE increment < 0 OR increment > eav""",
    "increment / EAV no longer gives the Clerk's published TIF percent": """
        SELECT tax_year, tax_code, published_pct, increment, eav FROM tif_summary
        WHERE abs(published_pct - CASE WHEN eav = 0 THEN 0
            ELSE 100 * increment::DOUBLE / eav::DOUBLE END) > 0.000001""",
    "tax codes were lost or repeated in the build": """
        SELECT tax_year, tax_code FROM taxcode_major_agencies GROUP BY ALL HAVING count(*) > 1
        UNION ALL
        (SELECT DISTINCT tax_year, tax_code FROM agency_rates
         EXCEPT SELECT tax_year, tax_code FROM taxcode_major_agencies)""",
    "a tax year is missing": """
        SELECT y FROM (SELECT unnest(generate_series(min(tax_year), max(tax_year))) AS y
                       FROM agency_rates)
        WHERE y NOT IN (SELECT tax_year FROM agency_rates)""",
    "a year has far fewer tax codes than the year before (partial file?)": f"""
        SELECT tax_year, n, before FROM (
            SELECT tax_year, count(*) AS n, lag(count(*)) OVER (ORDER BY tax_year) AS before
            FROM taxcode_major_agencies GROUP BY tax_year)
        WHERE n < before * (1 - {MAX_TAX_CODE_DROP})""",
}

WARNINGS: dict[str, str] = {
    "estimated rates under half or over double last year's (a fraction, not a percent?)": """
        SELECT DISTINCT e.agency_number, e.estimated_rate, r.last_rate
        FROM estimated_agency_rates AS e
        JOIN provisional_year AS p ON p.tax_year = e.tax_year
        JOIN (SELECT tax_year, tax_code, agency_number, sum(agency_rate) AS last_rate
              FROM agency_rates GROUP BY ALL) AS r
            ON r.tax_year = p.tax_year - 1 AND r.agency_number = e.agency_number
        WHERE e.estimated_rate NOT BETWEEN r.last_rate / 2 AND r.last_rate * 2""",
    "agencies not in reference/agencies.csv (the Clerk's own name is used)": """
        SELECT DISTINCT agency_number, last(agency_name ORDER BY tax_year)
        FROM classified WHERE is_main AND NOT is_tif
            AND (is_municipal OR is_secondary OR is_primary)
            AND agency_number NOT IN (SELECT agency_number FROM agencies)
        GROUP BY agency_number
        UNION
        SELECT agency_number, last(agency_name ORDER BY tax_year) FROM classified WHERE is_tif
            AND agency_number NOT IN (SELECT agency_number FROM agencies)
        GROUP BY agency_number""",
    "arrearage tax codes not in reference/arrearage_codes.csv": """
        SELECT DISTINCT tax_code FROM classified WHERE agency_name ILIKE '%ARREAR%'
            AND tax_code NOT IN (SELECT tax_code FROM arrearage_codes)""",
    "arrearage tax codes with a school rate (has the number been reused?)": """
        SELECT tax_year, tax_code FROM taxcode_major_agencies WHERE tax_code_type = 'arrearage'
            AND coalesce(secondary_school_rate, 0) + coalesce(primary_school_rate, 0) > 0""",
    "the TIF summary file is missing for these years (no TIF percent or estimate)": """
        SELECT tax_year, count(*) AS tif_tax_codes FROM taxcode_major_agencies
        WHERE tif_agency IS NOT NULL AND tax_year >= 2014 AND year_status = 'final'
            AND tax_year NOT IN (SELECT tax_year FROM tif_summary)
        GROUP BY tax_year""",
    "TIF summary rows that do not match the TIF in the rate file": """
        SELECT s.tax_year, s.tax_code, s.tif_agency, t.tif_agency
        FROM tif_summary AS s LEFT JOIN taxcode_major_agencies AS t USING (tax_year, tax_code)
        WHERE s.tif_agency IS DISTINCT FROM t.tif_agency""",
}


def run(connection: duckdb.DuckDBPyConnection, queries: dict[str, str]) -> dict[str, list[str]]:
    """Run each query and return the ones that found something, with up to 20 examples."""
    found: dict[str, list[str]] = {}
    for title, query in queries.items():
        rows = connection.execute(query).fetchall()
        if rows:
            examples = sorted(", ".join(str(value) for value in row) for row in rows)
            more = [f"... and {len(rows) - 20} more"] if len(rows) > 20 else []
            found[title] = examples[:20] + more
    return found
