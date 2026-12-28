-- The table with the column names, types and units of the office table it replaces
-- (tbl_taxcode2MajorAgencies): rates and the TIF percent are fractions, 0.0733 not 7.33.
-- Run it in DuckDB from the root of this repository.
--
-- Differences from the office table: 1992-1998 rates are NULL instead of 0, and the
-- always-empty columns "agency" and "finalDist" are kept only so that queries still work.
-- Arrearage codes are '00' here, as they are in the office table.
-- The provisional year is included for its districts, with NULL rates. "circa" is the last final year.
CREATE OR REPLACE VIEW tbl_taxcode2MajorAgencies AS
SELECT
    tax_code::BIGINT AS taxcode,
    municipality_agency::BIGINT AS "Muni Agency",
    (municipal_rate / 100)::DOUBLE AS "Muni agencyrate",
    (composite_rate / 100)::DOUBLE AS taxcoderate,
    make_date(tax_year, 1, 1) AS taxyear,
    municipality_agency_name AS agencyname,
    municipality AS "Municipality (TC)",
    coalesce(secondary_school, '') AS "Secondary School",
    primary_school AS "Primary School",
    (secondary_school_rate / 100)::DOUBLE AS "HS agencyrate",
    (primary_school_rate / 100)::DOUBLE AS "PS agencyrate",
    (other_rate / 100)::DOUBLE AS "Other agencyrate",
    coalesce(tif_name, '') AS TIF,
    tif_agency::BIGINT AS "TIF Agency Number",
    (tif_distribution_pct / 100)::DOUBLE AS "Tax Code TIF Distribution Percent",
    township AS "Township",
    NULL::BIGINT AS agency,
    NULL::DOUBLE AS finalDist,
    'TY' || (SELECT max(tax_year) FROM read_parquet(
        'output/taxcode_major_agencies/*/*.parquet', hive_partitioning = true)
        WHERE year_status = 'final') AS circa,
    CASE tax_code_type WHEN 'tif' THEN '10' WHEN 'transit_tif' THEN '11' ELSE '00' END AS TaxcodeType
FROM read_parquet(
    'output/taxcode_major_agencies/*/*.parquet',
    hive_partitioning = true, hive_types = {'tax_year': SMALLINT}
);
