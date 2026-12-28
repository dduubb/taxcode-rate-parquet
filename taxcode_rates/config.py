"""Paths and limits used by every step."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLERK_INPUTS = ROOT / "inputs" / "clerk"
LEGACY_INPUTS = ROOT / "inputs" / "legacy"
REFERENCE = ROOT / "reference"
OUTPUT = ROOT / "output"
TABLE = "taxcode_major_agencies"

RATE_FILES = "-tax-code-agency-rates"
TIF_FILES = "-tif-agency-distribution-summary"

# A new year with far fewer tax codes than the year before is treated as a partial file.
MAX_TAX_CODE_DROP = 0.10
