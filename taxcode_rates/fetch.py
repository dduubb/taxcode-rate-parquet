"""Download new years of the Clerk's rate workbooks and TIF summaries.

The links are read from the Clerk's index pages, because the file names and folders change every
year. The folder date in a URL is the upload date, never the tax year.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urljoin, urlsplit
from urllib.request import Request, urlopen

from .clerk import SourceError
from .config import CLERK_INPUTS, RATE_FILES, REFERENCE, TIF_FILES

LOG_FIELDS = ("tax_year", "file", "source_url", "bytes", "sha256", "downloaded_utc")
XLS_SIGNATURE = bytes.fromhex("D0CF11E0A1B11AE1")


@dataclass(frozen=True)
class Series:
    """One yearly workbook and the page that links to it."""

    index_url: str
    saved_as: str  # the end of the name we save it under
    link_contains: tuple[str, ...]  # letters and digits of the linked file name
    year_is_link_label: bool  # otherwise the year is in the file name


RATES = Series(
    "https://www.cookcountyclerkil.gov/property-taxes/tax-extension-and-rates",
    RATE_FILES,
    ("taxcodeagency",),
    True,
)
TIF = Series(
    "https://www.cookcountyclerkil.gov/property-taxes/tifs-tax-increment-financing/tif-reports",
    TIF_FILES,
    ("tifagencydistribution", "tifdistributionsummary"),
    False,
)


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._label = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self._href, self._label = dict(attrs).get("href"), ""

    def handle_data(self, data: str) -> None:
        self._label += data

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._href:
            self.links.append((self._href, self._label.strip()))
            self._href = None


def discover(html: str, series: Series) -> dict[int, str]:
    """Tax year -> URL of the workbook."""
    parser = _Links()
    parser.feed(html)
    found: dict[int, str] = {}
    for href, label in parser.links:
        path = PurePosixPath(unquote(urlsplit(href).path))
        name = re.sub("[^a-z0-9]", "", path.name.lower())
        if path.suffix.lower() not in (".xls", ".xlsx"):
            continue
        if not any(text in name for text in series.link_contains):
            continue
        years = re.findall(r"20\d{2}", label if series.year_is_link_label else path.stem)
        if len(set(years)) != 1 or (series.year_is_link_label and label != years[0]):
            raise SourceError(f"cannot tell the tax year of the link {label!r}: {href}")
        # Some older links still name the Clerk's previous server; the files moved to www.
        url = urljoin(series.index_url, href).replace("//drupal9.", "//www.")
        if found.setdefault(int(years[0]), url) != url:
            raise SourceError(f"two different links for {years[0]} on {series.index_url}")
    if not found:
        raise SourceError(f"no workbook links on {series.index_url}; the page may have changed")
    return found


def check_is_excel(data: bytes, suffix: str) -> None:
    """Catch an error page saved under an Excel name."""
    is_excel = (
        data.startswith(XLS_SIGNATURE) if suffix == ".xls" else zipfile.is_zipfile(io.BytesIO(data))
    )
    if not is_excel:
        raise SourceError(f"the download is not a {suffix} workbook")


def download(url: str) -> bytes:
    request = Request(url, headers={"User-Agent": "taxcode-rate-parquet/1.0"})
    with urlopen(request, timeout=60) as response:
        content: bytes = response.read()
    return content


def _record(log: Path, new: dict[str, str]) -> None:
    """Add or replace the line for one saved workbook."""
    with log.open(encoding="utf-8", newline="") as stream:
        records = {Path(row["file"]).stem: row for row in csv.DictReader(stream)}
    records[Path(new["file"]).stem] = new
    with log.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, LOG_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(records[name] for name in sorted(records))


def fetch_new_years(
    refresh: bool = False,
    folder: Path = CLERK_INPUTS,
    log: Path = REFERENCE / "clerk_files.csv",
    get: Callable[[str], bytes] = download,
) -> list[str]:
    """Save workbooks we do not have yet and record where each one came from."""
    messages: list[str] = []
    for series in (RATES, TIF):
        for year, url in sorted(discover(get(series.index_url).decode("utf-8"), series).items()):
            existing = list(folder.glob(f"{year}{series.saved_as}.xls*"))
            if existing and not refresh:
                continue
            data = get(url)
            suffix = PurePosixPath(urlsplit(url).path).suffix.lower()
            check_is_excel(data, suffix)
            digest = hashlib.sha256(data).hexdigest()
            if existing and digest == hashlib.sha256(existing[0].read_bytes()).hexdigest():
                continue
            target = folder / f"{year}{series.saved_as}{suffix}"
            target.write_bytes(data)
            for old in existing:
                if old != target:
                    old.unlink()
            _record(
                log,
                {
                    "tax_year": str(year),
                    "file": target.name,
                    "source_url": url,
                    "bytes": str(len(data)),
                    "sha256": digest,
                    "downloaded_utc": datetime.now(UTC).isoformat(timespec="seconds"),
                },
            )
            messages.append(f"{'replaced' if existing else 'added'} {target.name}")
    return messages or ["No new or changed files on the Clerk's site."]
