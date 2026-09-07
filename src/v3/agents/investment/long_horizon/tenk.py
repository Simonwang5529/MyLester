"""Customer concentration from 10-K text — the first L5 input with a source.

L5 thesis fragility shipped as a placeholder because its distinguishing
inputs (customer/product/geographic concentration) live in 10-K prose, not
in XBRL facts. This module covers the customer leg: fetch the newest 10-K at
or before `as_of` from EDGAR, strip it to text, and extract the standard
concentration disclosures ("no customer accounted for more than 10% of
revenue" / "two customers accounted for approximately 26% and 16% of net
sales"). Product and geographic concentration remain unbuilt — segment
tables need structure this regex pass cannot honestly claim to read.

Point-in-time: the parse is keyed to the filing's accession number and
filing date, cached under runtime/pit_data/edgar_10k/, and a cached filing
dated after `as_of` is refused rather than served. The row loop reads
cache-only; the nightly runner warms the cache for eligible and held names
(fetch=True), so a newly eligible name gets its concentration one run later
— a cache miss, not a defect.

ponytail: regex over stripped HTML, not an iXBRL section parser. The
standard disclosure phrasings cover the common case; a filer with exotic
wording reads as "found nothing", which returns None and leaves the gap
named — never a fabricated zero. Upgrade path: an LLM extraction pass over
the risk-factor section if regex recall proves too low.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[5]
CACHE = ROOT / "runtime" / "pit_data" / "edgar_10k"
UA = os.getenv("SEC_USER_AGENT", "MYPEICE research xw5529@gmail.com")
PAUSE = 0.12  # SEC allows 10 req/s; stay under it

_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"[\s ]+")

# "No customer accounted for more than 10% of revenue" and close variants.
_NONE_OVER = re.compile(
    # up to three words between "no" and "customer(s)": filers write "no
    # single customer", "no bottlers or customers", "no individual customer".
    r"no\s+(?:\w+\s+){0,3}?customers?\s+(?:accounted\s+for|represented|comprised)"
    r"[^.]{0,120}?10\s?%",
    re.IGNORECASE,
)
# A sentence naming customers and revenue/sales with explicit percentages.
_CUSTOMER_SENTENCE = re.compile(
    r"[^.]*?customers?[^.]*?(?:revenue|net sales|total sales|net revenues)[^.]*?\.",
    re.IGNORECASE,
)
_PCT = re.compile(r"(\d{1,2}(?:\.\d+)?)\s?%")


def extract_customer_concentration(text: str) -> dict[str, Any] | None:
    """None when the filing says nothing recognisable — never a made-up zero."""
    compact = _WS.sub(" ", re.sub(r"&#?\w+;", " ", text))
    none_hit = _NONE_OVER.search(compact)
    percents: list[float] = []
    statement = None
    for match in _CUSTOMER_SENTENCE.finditer(compact):
        sentence = match.group(0)
        # Flattened tables have no periods, so a "sentence" spanning one is
        # hundreds of words of cell values (KO's geographic table, first live
        # parse). A real disclosure sentence fits comfortably under 400 chars.
        if len(sentence) > 400:
            continue
        # A concentration disclosure, not a marketing sentence: it must carry
        # a percentage and speak of accounting shares of revenue.
        if not re.search(r"accounted for|represented|comprised|approximately", sentence, re.I):
            continue
        # "No customer accounted for more than 10%" carries a percentage too —
        # as a ceiling, not a customer. The negated form is handled below.
        if _NONE_OVER.search(sentence):
            continue
        # "our top 10 customers accounted for 90%" is a different metric — an
        # aggregate, not a single customer's share (CRDO's 10-K, caught on the
        # first live parse). max_customer_pct must mean what it says.
        if re.search(r"top\s+(?:\d+|two|three|four|five|ten)\s+customers", sentence, re.I):
            continue
        # Geography is not concentration. MU's 10-K: "approximately 80% of our
        # revenue ... shipped to customer locations outside the United States"
        # carries customer + revenue + a percentage and parsed as an 80%
        # single-customer share; that one number pushed fragility to HIGH and
        # anchored an UNSOUND ADD (52-decision review, 2026-08-07). A sentence
        # about where revenue goes says nothing about who it comes from.
        if re.search(
            r"shipped to|customer locations|located (?:in|outside)|headquarter"
            r"|outside the United States|geographic",
            sentence, re.I,
        ):
            continue
        found = [float(p) for p in _PCT.findall(sentence) if 10.0 <= float(p) <= 99.0]
        if found:
            percents.extend(found)
            if statement is None or max(found) == max(percents):
                statement = sentence.strip()[:300]
    if percents:
        return {
            "max_customer_pct": max(percents) / 100.0,
            "customers_over_10pct": len([p for p in percents if p >= 10.0]),
            "statement": statement,
        }
    if none_hit:
        return {
            "max_customer_pct": 0.10,  # bounded above by the filer's own words
            "customers_over_10pct": 0,
            "statement": _WS.sub(" ", none_hit.group(0))[:300],
        }
    return None


def _get_json(url: str) -> dict[str, Any] | None:
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            return json.loads(response.read())
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        return None


def _get_text(url: str) -> str | None:
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            return response.read().decode("utf-8", errors="replace")
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError):
        return None


def _latest_10k(cik: str, as_of: str) -> dict[str, str] | None:
    subs = _get_json(f"https://data.sec.gov/submissions/CIK{cik}.json")
    if not subs:
        return None
    recent = (subs.get("filings") or {}).get("recent") or {}
    rows = zip(
        recent.get("form") or [], recent.get("filingDate") or [],
        recent.get("accessionNumber") or [], recent.get("primaryDocument") or [],
        strict=False,
    )
    best = None
    for form, filed, accession, doc in rows:
        if form in ("10-K", "10-K/A") and filed <= as_of:
            if best is None or filed > best["filing_date"]:
                best = {"filing_date": filed, "accession": accession, "document": doc}
    return best


def customer_concentration(
    ticker: str, as_of: str, *, fetch: bool = False
) -> dict[str, Any] | None:
    """The cached parse for the newest 10-K at or before `as_of`.

    Cache-only unless `fetch=True`; a cached filing dated after `as_of` is
    refused (point-in-time), and "the filing said nothing recognisable" is
    cached too, so an unparseable filer costs one fetch, not one per night.
    """
    ticker = ticker.upper()
    path = CACHE / f"concentration_{ticker}.json"
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        cached = None
    if cached and str(cached.get("filing_date") or "9999") <= as_of:
        return cached
    if not fetch:
        return None

    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    from edgar_pit_adapter import cik_for  # noqa: E402  (same UA/conventions)

    cik = cik_for(ticker)
    if not cik:
        return None
    filing = _latest_10k(cik, as_of)
    if not filing:
        return None
    time.sleep(PAUSE)
    accession_path = filing["accession"].replace("-", "")
    html = _get_text(
        f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession_path}/{filing['document']}"
    )
    if html is None:
        return None
    extracted = extract_customer_concentration(_TAG.sub(" ", html))
    payload = {
        "ticker": ticker,
        "filing_date": filing["filing_date"],
        "accession": filing["accession"],
        "parsed": extracted is not None,
        **(extracted or {}),
    }
    CACHE.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    return payload
