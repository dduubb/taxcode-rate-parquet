# Cook County tax code rates → Parquet

One row per **tax code** and **tax year**, 1992 to 2025: the municipality, school districts, township and
TIF district of the tax code, and how its composite tax rate splits between them. One more year is always added
as **provisional**, so that first installment bills have districts before the Clerk publishes that year's rates.

The sources are two yearly workbooks from the Cook County Clerk: "tax code agency rates" and the "TIF agency
distribution summary". Everything runs in GitHub
Actions: add a workbook, and the workflow tests, builds, checks and commits the table to `output/`. There
is no server or database.

## Use the table

The table is a Hive-partitioned Parquet folder, one file per tax year, sorted by tax code:

```
output/taxcode_major_agencies/tax_year=2025/data.parquet
```

```sql
-- DuckDB, from the root of a clone
SELECT tax_code, municipality, composite_rate, municipal_rate, other_rate
FROM read_parquet('output/taxcode_major_agencies/*/*.parquet', hive_partitioning = true)
WHERE tax_year = 2025 AND municipality = 'Evanston';
```

| Column | Meaning |
|---|---|
| `tax_year` | Tax year (from the folder name) |
| `tax_code` | Five-digit tax code, **text** |
| `year_status` | `final`, or `provisional` for the added year |
| `tax_code_type` | `standard`, `tif`, `transit_tif` or `arrearage` (see below) |
| `original_tax_code` | Arrearage codes only: the tax code the back taxes came from. Empty if not known |
| `township` | Township, from the first two digits of the tax code |
| `municipality` | Municipality, or `Unic. <township>` when unincorporated. Empty when not known (three arrearage codes) |
| `municipality_agency`, `municipality_agency_name` | Its agency number (text) and full name. Unincorporated: the township's number, no name |
| `secondary_school`, `secondary_agency` | High school district, or unit district (such as the Chicago Board of Education) |
| `primary_school`, `primary_agency` | Elementary district; empty where a unit district covers all grades |
| `composite_rate` | The tax code's total rate |
| `municipal_rate` | Municipality, including its library fund, special service areas and other funds |
| `secondary_school_rate`, `primary_school_rate` | The school districts themselves, without separate bond or finance authority agencies |
| `other_rate` | Everything else: composite less the three rates above |
| `tif_agency`, `tif_name` | TIF district, if any |
| `tif_distribution_pct` | Percent of the tax code's tax that goes to the TIF, as published, 2006 to 2023 |
| `estimated_tif_distribution_pct` | The same percent worked out by us, only for years when the Clerk does not publish it (2024 on). Provisional year: last year's percent |
| `estimated_composite_rate`, `estimated_municipal_rate`, `estimated_secondary_school_rate`, `estimated_primary_school_rate`, `estimated_other_rate` | Provisional year only: estimates of the five rates above, which are empty in that year |
| `estimated_rate_basis` | `prior_year`, or `office_estimate` if any of the tax code's agencies is in `reference/estimated_agency_rates.csv` |

**Rates are percentages**, as the Clerk publishes them: `7.328048` means 7.328048%. They are exact decimals.

Queries written for the office table `tbl_taxcode2MajorAgencies` can use
[sql/legacy_view.sql](sql/legacy_view.sql), which gives the old column names and fractions.

## First installment: the provisional year

The Clerk publishes a year's rates in time for the second installment. Until then the table has a provisional year,
one after the last published year (now 2026). It repeats the last year's tax codes, districts and TIFs. For the
first installment, look up the bill's own tax year as usual:

```sql
SELECT tax_code, municipality, secondary_school, primary_school, estimated_composite_rate
FROM read_parquet('output/taxcode_major_agencies/*/*.parquet', hive_partitioning = true)
WHERE tax_year = 2026;
```

- **The published rate columns are empty, not 0,** so an estimate cannot be mistaken for a Clerk rate.
- **For the latest real rates, filter on `year_status = 'final'`.** `max(tax_year)` is the provisional year.
- **When the Clerk's file is added**, that year becomes final and the next one is added. Nothing needs to be removed.
- **Do not work out a bill from the estimated rates.** They are for reports and planning.

By default each estimate is last year's rate. To use a better one, add a line to
`reference/estimated_agency_rates.csv` and push:

```
tax_year,agency_number,estimated_rate,source
2026,040270000,3.1,Example only: district's levy request
```

`agency_number` is the full number, as text. `estimated_rate` is the agency's total rate in **percent**, on every tax
code it covers. `source` is required. The parts and the total of each tax code are added up again. Lines for years that
are now final are ignored.

First installment bills carry the PIN's old tax code, so a PIN moving to a new code still matches here. Look up the
code on the bill, not a newer one from another file.

What the provisional year cannot show: tax codes that are new that year (52 to 138 a year since 2015), and TIF changes
(9 to 128 tax codes a year). On tax codes that continued, the municipality and school districts never changed in
those years.

## Add a new tax year

**From GitHub:** Actions → *Publish tax code rates* → *Run workflow*. It looks for new years on the
Clerk's [rates](https://www.cookcountyclerkil.gov/property-taxes/tax-extension-and-rates) and
[TIF reports](https://www.cookcountyclerkil.gov/property-taxes/tifs-tax-increment-financing/tif-reports) pages,
downloads them, and publishes.

**By hand**, if the download fails: save the Clerk's "Tax Code Agency Rates" Excel file as
`inputs/clerk/2026-tax-code-agency-rates.xlsx` and the "TIF Agency Distribution Summary" file as
`inputs/clerk/2026-tif-agency-distribution-summary.xlsx` (the year is the *tax year*), add a line for each to
`reference/clerk_files.csv`, and push to `main`. The TIF file can come later; until then its two columns are empty.

Then read the run's summary:

1. **A check failed.** Nothing was published. The message names the tax codes. See the next section.
2. **"agencies not in reference/agencies.csv".** The table is published with the Clerk's own spelling.
   Add the agency to that file for a tidy name, then push.
3. **"arrearage tax codes not in reference/arrearage_codes.csv".** Add each code with the year owed, its
   municipality's agency number, and the original tax code if you can confirm it. Leave blank rather than guess.
4. **"TIF summary rows that do not match".** The rate file can leave out new TIF districts (16 tax codes in 2025). Add
   each to `reference/source_corrections.csv` with the action `add_tif`.

## When a check fails

| Message | Usual cause |
|---|---|
| `missing columns` | The Clerk renamed a heading. Add the new name to `HEADINGS` in `taxcode_rates/clerk.py`. |
| `agency rates do not add up to the composite rate` | A misprint or a new layout. Look at the tax code in the workbook first. |
| `no longer gives the Clerk's published TIF percent` | The Clerk changed how the percent is worked out. Do not publish an estimate until it is understood. |
| `far fewer tax codes than the year before` | A partial file. Download it again. |
| `reference/estimated_agency_rates.csv is incomplete or repeated`, `not in the provisional year` | A line in that file has a blank, a repeat, a wrong agency number or a later year. |
| `the source now shows ...; review it` | The Clerk fixed something we had corrected. Remove that correction. |

Never loosen a check to get a file through. If the source itself is wrong, add a line to
`reference/source_corrections.csv` that says why. Every correction is applied openly, and stops the build if
the source changes.

To undo a publish, revert its commit.

## Run it on your computer

Python 3.12:

```
pip install -r requirements-dev.txt
python -m taxcode_rates fetch     # optional: get new years
python -m taxcode_rates build
python -m pytest -q
```

## What is in here

```
inputs/clerk/        the Clerk's original workbooks: rates 2006 on, TIF summaries 2014 on
inputs/legacy/       1992-2005, from the office's TaxCodeRates.csv
reference/           agencies.csv                  names for municipalities, schools and TIFs
                     townships.csv                 tax code prefix -> township
                     tif_distribution_percent_2006_2013.csv  the office's TIF percents, before the Clerk's files
                     arrearage_codes.csv           arrearage codes, the year owed, the original code
                     source_corrections.csv        known source errors, each with its reason
                     estimated_agency_rates.csv    optional rate estimates for the provisional year
                     clerk_files.csv               where each workbook came from, with checksums
taxcode_rates/       clerk.py and tif.py read the workbooks; transform.sql holds the rules; checks.py; build.py; fetch.py
sql/                 the view with the old column names
scripts/             compare_with_office_table.py (needs the office network)
output/              the table and manifest.json (row counts, warnings, input checksums)
```

## Things to know about the data

- **1992-1998 have no rates.** The legacy file lists the agencies but shows every rate as 0, so the rates
  here are empty. The agencies are usable.
- **1999-2005 come only from the office's legacy file.** The Clerk's site has no Excel files for those years.
  The legacy file agrees with the Clerk on every shared row for 2006-2023, which is good evidence but not
  proof for the earlier years.
- **Since 2024 the Clerk lists some agencies once per fund.** `AuthRate` is the agency's total, repeated on
  every fund row; `SubRate` is the fund's share. Adding up `AuthRate` counts the agency several times.
- **2024 misprint.** For agency `080180021`, `SubRate` is 0.00112 but the total is 0.059027, on 50 tax codes.
  The total is what adds up to the composite rate, so it is used.
- **Cicero** is a township that is also the municipality, and is treated as the municipality.
- **Special service areas on unincorporated tax codes** are in `other_rate`, because there is no municipality.
- **`tif_distribution_pct`** is the Clerk's own figure for 2014-2023 and the office's for 2006-2013. The Clerk
  stopped publishing it in 2024. For 2006-2013 the source files are not available to check it.
- **`estimated_tif_distribution_pct`** is the Clerk's tax code increment / tax code EAV, or 0 when its PINs have no EAV. This gives the
  Clerk's own percent on every 2014-2023 row, and each build checks that again. It is an estimate, not a Clerk figure.
  The two columns are never both filled. `coalesce(tif_distribution_pct, estimated_tif_distribution_pct)` joins them.
- **Do not read 2023 to 2024 as a pure trend.** Through 2023 the Clerk's increment was the tax code's EAV less its frozen
  EAV. From 2024 it is often higher, only on tax codes with more than one PIN, which suggests it is now added up PIN by
  PIN. On average that puts the percent about 5 points above the old method. The estimate keeps the Clerk's
  published increment (decided December 28, 2026), because it matches the TIF revenue the Clerk reports.
- **TIF tax codes missing from the Clerk's TIF summary** have no percent or estimate: 66 in 2024 and 256 in 2025.
  Another 180 in 2024 are listed with no PINs, and are also left empty.
- **Arrearage codes do not carry usable rates.** They exist only to bill back taxes. The third digit of the earlier
  tax code is changed to 4, or higher if that number is taken: 10421 comes from 10021. There are 60, of which 47 are
  for tax year 2020 and appear in 2022-2024. Their rates here are 0 or partial.
  Use the rate of `original_tax_code` for the year owed, which is in `reference/arrearage_codes.csv`.
- **`original_tax_code` is filled for 37 of the 60**, where the agencies match only one earlier code. The other 23
  are marked "To review" in that file, with the likely codes where there are any.
- **An arrearage code's municipality** comes from `reference/arrearage_codes.csv`: the Clerk's arrearage agency number,
  or else the original code's municipality in the year owed. 16413, 20401 and 25401 are empty because neither exists.
- This table is for reference and analysis. The Clerk's certified records are the authority for a tax rate.
