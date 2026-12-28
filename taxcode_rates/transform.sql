-- One row per tax_year + tax_code, from one row per tax_year + tax_code + agency_number.
--
-- The first three digits of an agency number give its type:
--   030, 031  municipalities, their library funds and special service areas
--   020       townships; 02006 is the Town of Cicero, which is also the municipality
--   040, 041  elementary school districts     042  high school districts
--   044       unit districts (Chicago Board of Education, Unit 220 and others)
-- A number ending in 000 is the agency itself; other endings are its funds, bonds and areas.
CREATE OR REPLACE TABLE classified AS
SELECT
    r.*,
    upper(agency_name) LIKE 'TIF%' AS is_tif,
    upper(agency_name) LIKE 'TIF TRANSIT%' AS is_transit_tif,
    agency_number LIKE '030%' OR agency_number LIKE '031%' OR agency_number LIKE '02006%'
        AS is_municipal,
    agency_number LIKE '042%' OR agency_number LIKE '044%' AS is_secondary,
    agency_number LIKE '040%' OR agency_number LIKE '041%' AS is_primary,
    agency_number LIKE '%000' AS is_main,
    EXISTS (SELECT 1 FROM estimated_agency_rates AS e
        WHERE e.tax_year = r.tax_year AND e.agency_number = r.agency_number) AS has_office_estimate
FROM agency_rates AS r;

CREATE OR REPLACE TABLE by_tax_code AS
SELECT
    tax_year,
    tax_code,
    max(composite_rate) AS composite_rate,
    max(agency_number) FILTER (is_municipal AND is_main AND NOT is_tif) AS municipality_agency,
    coalesce(sum(agency_rate) FILTER (is_municipal), 0) AS municipal_sum,
    max(agency_number) FILTER (is_secondary AND is_main) AS secondary_agency,
    sum(agency_rate) FILTER (is_secondary AND is_main) AS secondary_rate,
    max(agency_number) FILTER (is_primary AND is_main) AS primary_agency,
    sum(agency_rate) FILTER (is_primary AND is_main) AS primary_rate,
    max(agency_number) FILTER (is_tif) AS tif_agency,
    max(agency_name) FILTER (is_tif) AS tif_source_name,
    max(agency_name) FILTER (is_secondary AND is_main) AS secondary_source_name,
    max(agency_name) FILTER (is_primary AND is_main) AS primary_source_name,
    max(agency_name) FILTER (is_municipal AND is_main AND NOT is_tif) AS municipality_source_name,
    coalesce(bool_or(is_transit_tif), FALSE) AS in_transit_tif,
    bool_or(has_office_estimate) AS has_office_estimate
FROM classified
GROUP BY ALL;

-- The legacy source has the agencies for 1992-1998 but shows every rate as 0. That is
-- "not available", not a zero rate, so those years are published with NULL rates.
CREATE OR REPLACE TABLE rate_years AS
SELECT tax_year, max(composite_rate) > 0 AS has_rates
FROM by_tax_code
GROUP BY ALL;

-- The TIF's share of a tax code. The Clerk's own percent is increment / EAV, or 0 without EAV;
-- checks.py proves that on every row it published. Where the Clerk's file for a year has no
-- percent, the same division is offered as an estimate, in its own column. A tax code with no
-- PINs (2024 lists 180) has nothing to share, so it gets no estimate.
CREATE OR REPLACE TABLE tif_shares AS
SELECT
    tax_year,
    tax_code,
    published_pct AS tif_distribution_pct,
    CASE WHEN count(published_pct) OVER (PARTITION BY tax_year) = 0
            AND pin_count IS DISTINCT FROM 0
        THEN CASE WHEN eav = 0 THEN 0 ELSE round(100 * increment::DOUBLE / eav::DOUBLE, 6) END
    END::DECIMAL(9, 6) AS estimated_tif_distribution_pct
FROM tif_summary
UNION ALL
SELECT tax_year, tax_code, tif_distribution_pct, NULL FROM tif_percent_before_2014;

-- The provisional year takes the year before's percent, published or estimated, as its estimate.
INSERT INTO tif_shares
SELECT
    p.tax_year,
    s.tax_code,
    NULL,
    coalesce(s.tif_distribution_pct, s.estimated_tif_distribution_pct)
FROM tif_shares AS s
JOIN provisional_year AS p ON s.tax_year = p.tax_year - 1
WHERE p.tax_year NOT IN (SELECT tax_year FROM tif_summary);

CREATE OR REPLACE TABLE taxcode_major_agencies AS
WITH split AS (
    SELECT
        b.*,
        b.tax_year IN (SELECT tax_year FROM provisional_year) AS is_provisional,
        y.has_rates,
        -- An unincorporated tax code can still lie in a municipality's special service area.
        -- There is no municipality, so that rate stays in other_rate.
        CASE WHEN municipality_agency IS NULL THEN 0 ELSE municipal_sum END AS municipal_rate
    FROM by_tax_code AS b
    JOIN rate_years AS y USING (tax_year)
),
rates AS (
    SELECT
        *,
        -- Provisional rates go only to the estimated_ columns, so they never pass for official.
        has_rates AND NOT is_provisional AS is_official,
        composite_rate - municipal_rate - coalesce(secondary_rate, 0) - coalesce(primary_rate, 0)
            AS other_rate
    FROM split
)
SELECT
    s.tax_year::SMALLINT AS tax_year,
    s.tax_code,
    CASE WHEN is_provisional THEN 'provisional' ELSE 'final' END AS year_status,
    -- Arrearage codes exist only to bill back taxes. The Clerk does not always label them (2024),
    -- so they come from reference/arrearage_codes.csv.
    CASE
        WHEN a.tax_code IS NOT NULL THEN 'arrearage'
        WHEN in_transit_tif THEN 'transit_tif'
        WHEN tif_agency IS NOT NULL THEN 'tif'
        ELSE 'standard'
    END AS tax_code_type,
    a.original_tax_code,
    t.township,
    CASE
        WHEN a.tax_code IS NOT NULL AND a.municipality_agency IS NULL THEN NULL
        ELSE coalesce(m.short_name, s.municipality_source_name, t.unincorporated_label)
    END AS municipality,
    CASE
        WHEN a.tax_code IS NOT NULL THEN a.municipality_agency
        ELSE coalesce(s.municipality_agency, t.township_agency)
    END AS municipality_agency,
    coalesce(m.full_name, s.municipality_source_name) AS municipality_agency_name,
    coalesce(h.full_name, s.secondary_source_name) AS secondary_school,
    s.secondary_agency,
    coalesce(p.full_name, s.primary_source_name) AS primary_school,
    s.primary_agency,
    CASE WHEN is_official THEN s.composite_rate END::DECIMAL(9, 6) AS composite_rate,
    CASE WHEN is_official THEN s.municipal_rate END::DECIMAL(9, 6) AS municipal_rate,
    CASE WHEN is_official THEN s.secondary_rate END::DECIMAL(9, 6) AS secondary_school_rate,
    CASE WHEN is_official THEN s.primary_rate END::DECIMAL(9, 6) AS primary_school_rate,
    CASE WHEN is_official THEN s.other_rate END::DECIMAL(9, 6) AS other_rate,
    CASE WHEN is_provisional THEN s.composite_rate END::DECIMAL(9, 6) AS estimated_composite_rate,
    CASE WHEN is_provisional THEN s.municipal_rate END::DECIMAL(9, 6) AS estimated_municipal_rate,
    CASE WHEN is_provisional THEN s.secondary_rate END::DECIMAL(9, 6)
        AS estimated_secondary_school_rate,
    CASE WHEN is_provisional THEN s.primary_rate END::DECIMAL(9, 6)
        AS estimated_primary_school_rate,
    CASE WHEN is_provisional THEN s.other_rate END::DECIMAL(9, 6) AS estimated_other_rate,
    CASE
        WHEN is_provisional AND has_office_estimate THEN 'office_estimate'
        WHEN is_provisional THEN 'prior_year'
    END AS estimated_rate_basis,
    s.tif_agency,
    coalesce(f.full_name, s.tif_source_name) AS tif_name,
    d.tif_distribution_pct,
    d.estimated_tif_distribution_pct
FROM rates AS s
LEFT JOIN arrearage_codes AS a ON a.tax_code = s.tax_code
LEFT JOIN townships AS t ON t.tax_code_prefix = left(s.tax_code, 2)
-- The Clerk's rows on an arrearage code never include the municipality's main agency number,
-- so its municipality comes from the reference file. Unknown stays empty.
LEFT JOIN agencies AS m ON m.kind = 'municipality' AND m.agency_number =
    CASE WHEN a.tax_code IS NULL THEN s.municipality_agency ELSE a.municipality_agency END
LEFT JOIN agencies AS h ON h.agency_number = s.secondary_agency AND h.kind = 'secondary_school'
LEFT JOIN agencies AS p ON p.agency_number = s.primary_agency AND p.kind = 'primary_school'
LEFT JOIN agencies AS f ON f.agency_number = s.tif_agency AND f.kind = 'tif'
LEFT JOIN tif_shares AS d ON d.tax_year = s.tax_year AND d.tax_code = s.tax_code
ORDER BY s.tax_year, s.tax_code;
