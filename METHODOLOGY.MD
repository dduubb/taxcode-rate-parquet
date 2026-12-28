# Standalone GitHub methodology

This project uses a GitHub repository as a small, reproducible data pipeline. The source files,
reference tables, transformation code, checks and published Parquet files live together. Git
history records changes; no server or database is required.

1. **Keep the evidence.** Save the Clerk's original workbooks in `inputs/clerk/` and record their
   origin and checksums in `reference/clerk_files.csv`. The older office data is in `inputs/legacy/`.
   Keep lookups and explained source corrections in `reference/`, rather than silently changing
   the original files.
2. **Build from the inputs.** Python and DuckDB read the sources and reference tables, apply the
   rules, and write one Parquet partition per tax year to `output/`. The manifest records input
   checksums, row counts and warnings. The additional year is explicitly provisional, not a
   published Clerk rate.
3. **Check before publishing.** GitHub Actions runs formatting, lint, type checks, the build and
   tests. Build checks stop publication on errors; warnings still need a person's review. Pull
   requests run the checks but do not commit their results.
4. **Update and publish.** Run **Actions → Publish tax code rates → Run workflow** to look for
   new Clerk files, or add files and reference updates by hand. Relevant pushes to `main` also
   run the workflow. A successful run on `main` commits changed inputs, references and output;
   there is no scheduled fetch.
5. **Review and correct openly.** Read the run summary, investigate failures and warnings, and
   document corrections instead of weakening checks. Revert a publish commit to undo it.

The table supports reference and analysis; the Clerk's certified records remain authoritative.
See the [README](README.md) for operating instructions and data limitations.
