from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from xml.etree import ElementTree as ET

import httpx

from mypeice.satellite.insider.models import InsiderPurchase

SEC_DAILY_INDEX_URL = (
    "https://www.sec.gov/Archives/edgar/daily-index/{year}/QTR{quarter}/form.{yyyymmdd}.idx"
)
SEC_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik_padded}.json"


def parse_form4_xml(xml_text: str, filing_url: str, accepted_at: datetime) -> list[InsiderPurchase]:
    root = ET.fromstring(_extract_ownership_document(xml_text))
    acceptance_text = _text(root, ".//acceptanceDatetime")
    if acceptance_text:
        accepted_at = _parse_acceptance_datetime(acceptance_text)
    ticker = _text(root, ".//issuerTradingSymbol").upper()
    cik = _text(root, ".//issuerCik")
    owner = _text(root, ".//rptOwnerName")
    is_director = _text(root, ".//isDirector") in {"1", "true", "True"}
    is_officer = _text(root, ".//isOfficer") in {"1", "true", "True"}
    is_ten_percent = _text(root, ".//isTenPercentOwner") in {"1", "true", "True"}
    role = "officer" if is_officer else "director" if is_director else "other"
    accession = _archive_accession(filing_url) or filing_url

    rows: list[InsiderPurchase] = []
    for tx in root.findall(".//nonDerivativeTransaction"):
        code = _text(tx, ".//transactionCode")
        tx_date = date.fromisoformat(_text(tx, ".//transactionDate/value"))
        shares = float(_text(tx, ".//transactionShares/value") or 0.0)
        price = float(_text(tx, ".//transactionPricePerShare/value") or 0.0)
        rows.append(
            InsiderPurchase(
                ticker=ticker,
                cik=cik,
                insider_name=owner,
                role=role,
                transaction_code=code,
                transaction_date=tx_date,
                accepted_at=accepted_at,
                shares=shares,
                price=price,
                value_usd=shares * price,
                accession=accession,
                filing_url=filing_url,
                is_officer_or_director=is_director or is_officer,
                is_ten_percent_owner=is_ten_percent,
            )
        )
    return rows


def fetch_form4(
    day: date,
    *,
    client: httpx.Client | None = None,
    user_agent: str | None = None,
    max_filings: int | None = None,
) -> list[InsiderPurchase]:
    if not user_agent:
        raise ValueError("SEC User-Agent is required")

    owns_client = client is None
    http = client or httpx.Client(headers={"User-Agent": user_agent}, timeout=20.0)
    try:
        index_url = _daily_index_url(day)
        try:
            index_resp = http.get(index_url)
            index_resp.raise_for_status()
        except Exception:
            return []

        rows: list[InsiderPurchase] = []
        submissions_cache: dict[str, dict[str, datetime] | None] = {}
        filing_rows = _iter_form4_rows(index_resp.text)
        if max_filings is not None:
            filing_rows = filing_rows[:max_filings]
        for _filing_cik, filing_date, filing_path in filing_rows:
            filing_url = _to_archive_url(filing_path)
            accepted_at = _accepted_at_from_filing_date(filing_date)
            try:
                form4_resp = http.get(filing_url)
                form4_resp.raise_for_status()
                filing_accepted_at = _accepted_at_from_filing_text(form4_resp.text)
                if filing_accepted_at is not None:
                    accepted_at = filing_accepted_at
                else:
                    submissions_accepted_at = _submission_acceptance_datetime(
                        http,
                        cik=_filing_cik,
                        filing_path=filing_path,
                        cache=submissions_cache,
                    )
                    if submissions_accepted_at is not None:
                        accepted_at = submissions_accepted_at
                rows.extend(
                    parse_form4_xml(
                        form4_resp.text,
                        filing_url=filing_url,
                        accepted_at=accepted_at,
                    )
                )
            except Exception:
                continue
        return rows
    finally:
        if owns_client:
            http.close()


_XML_BLOCK_RE = re.compile(r"<XML>\s*(.*?)\s*</XML>", re.DOTALL | re.IGNORECASE)


def _extract_ownership_document(text: str) -> str:
    """Return the bare Form 4 XML for parsing.

    The form.idx "File Name" points at the full submission .txt, which wraps the
    Form 4 XML in an SGML ``<XML>...</XML>`` block (and may carry other documents
    such as exhibits). Parsing the raw .txt as XML raises, so extract the embedded
    ownershipDocument first. Already-bare XML (a direct XML document or a test
    fixture) passes through unchanged.
    """
    for match in _XML_BLOCK_RE.finditer(text):
        block = match.group(1).strip()
        if "ownershipDocument" in block:
            return block
    return text.strip()


def _text(root: ET.Element, path: str) -> str:
    found = root.find(path)
    return "" if found is None or found.text is None else found.text.strip()


def _daily_index_url(day: date) -> str:
    quarter = (day.month - 1) // 3 + 1
    return SEC_DAILY_INDEX_URL.format(
        year=day.year,
        quarter=quarter,
        yyyymmdd=day.strftime("%Y%m%d"),
    )


def _accepted_at_from_filing_date(filing_date: str) -> datetime:
    # Visibility fallback only: when neither XML nor submissions JSON carries
    # a usable acceptance timestamp, keep midnight filing-date visibility.
    return datetime.fromisoformat(filing_date).replace(tzinfo=timezone.utc)


def _accepted_at_from_filing_text(filing_text: str) -> datetime | None:
    for pattern in (
        r"<ACCEPTANCE-DATETIME>\s*([0-9T:Z+\-]+)",
        r"<acceptanceDatetime>\s*([^<\s]+)",
    ):
        match = re.search(pattern, filing_text, flags=re.IGNORECASE)
        if match:
            return _parse_acceptance_datetime(match.group(1))
    return None


def _to_archive_url(archive_path: str) -> str:
    normalized = archive_path.lstrip("/")
    if normalized.lower().startswith("http://") or normalized.lower().startswith("https://"):
        return normalized
    return f"https://www.sec.gov/Archives/{normalized}"


def _iter_form4_rows(index_text: str) -> list[tuple[str, str, str]]:
    rows: list[tuple[str, str, str]] = []
    for line in index_text.splitlines():
        parsed = _parse_index_line(line)
        if parsed is None:
            continue
        cik, form, filing_date, path = parsed
        if form != "4":
            continue
        rows.append((cik, filing_date, path))
    return rows


def _submission_acceptance_datetime(
    http: httpx.Client,
    *,
    cik: str,
    filing_path: str,
    cache: dict[str, dict[str, datetime] | None],
) -> datetime | None:
    accession = _archive_accession(filing_path)
    if accession is None:
        return None

    cik_padded = cik.zfill(10)
    if cik_padded not in cache:
        try:
            resp = http.get(SEC_SUBMISSIONS_URL.format(cik_padded=cik_padded))
            resp.raise_for_status()
            cache[cik_padded] = _recent_submission_acceptance_map(resp.text)
        except Exception:
            # Fail open here: a missing/bad submissions payload should not hide
            # a filing that is otherwise visible in the daily index.
            cache[cik_padded] = None
            return None

    acceptance_map = cache[cik_padded]
    if not acceptance_map:
        return None
    return acceptance_map.get(_normalize_accession(accession))


def _recent_submission_acceptance_map(payload_text: str) -> dict[str, datetime]:
    payload = json.loads(payload_text)
    recent = payload.get("filings", {}).get("recent", {})
    accessions = recent.get("accessionNumber", [])
    accepted_times = recent.get("acceptanceDateTime", [])
    rows: dict[str, datetime] = {}
    for accession, accepted_at in zip(accessions, accepted_times, strict=False):
        if not accession or not accepted_at:
            continue
        rows[_normalize_accession(str(accession))] = _parse_acceptance_datetime(str(accepted_at))
    return rows


def _archive_accession(filing_path: str) -> str | None:
    parts = filing_path.strip("/").split("/")
    for part in parts:
        normalized = _normalize_accession(part)
        if normalized.isdigit() and len(normalized) >= 18:
            return part
        stem = part.rsplit(".", 1)[0]
        normalized_stem = _normalize_accession(stem)
        if normalized_stem.isdigit() and len(normalized_stem) >= 18:
            return stem
    if len(parts) < 2:
        return None
    return parts[-2] if "." in parts[-1] else parts[-1]


def _normalize_accession(accession: str) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", accession).upper()


def _parse_acceptance_datetime(value: str) -> datetime:
    normalized = value.strip()
    if not normalized:
        raise ValueError("missing acceptance datetime")
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    if normalized.isdigit() and len(normalized) == 14:
        parsed = datetime.strptime(normalized, "%Y%m%d%H%M%S")
        return parsed.replace(tzinfo=timezone.utc)
    parsed = datetime.fromisoformat(normalized)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


_IDX_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _parse_index_line(line: str) -> tuple[str, str, str, str] | None:
    text = line.strip()
    if not text or text.lower().startswith(("description", "-----", "cik", "company")):
        return None

    if "|" in line:
        parts = [part.strip() for part in line.split("|")]
        if len(parts) >= 6 and parts[0].isdigit() and parts[2] and parts[3] and parts[5]:
            return parts[0], parts[2], parts[3], parts[5]

    fixed_width_match = re.match(
        r"\s*(\S+)\s+.+?\s+(\d{1,10})\s+(\d{8}|\d{4}-\d{2}-\d{2})\s+(edgar/data/\S+)",
        line,
    )
    if fixed_width_match:
        form, cik, filing_date, path = fixed_width_match.groups()
        return cik, form, _normalize_index_date(filing_date), path

    # Conservative fixed-width / whitespace format parser
    if not line[:1].isdigit():
        return None

    match_cik = re.match(r"\s*(\d{7,10})\s+", line)
    if not match_cik:
        return None
    cik = match_cik.group(1)

    tokens = line.split()
    if len(tokens) < 4:
        return None

    # Pick the first standalone form code "4" token.
    try:
        form_idx = tokens.index("4")
    except ValueError:
        return None

    filing_date: str | None = None
    for token in tokens[form_idx + 1 :]:
        if _IDX_DATE_RE.fullmatch(token):
            filing_date = token
            break
    if filing_date is None:
        return None

    path: str | None = None
    for token in tokens[form_idx + 1 :]:
        if "edgar/" in token or token.lower().endswith(".xml") or token.lower().endswith(".htm"):
            path = token.strip("/")
            break
    if path is None:
        return None

    return cik, "4", filing_date, path


def _normalize_index_date(value: str) -> str:
    if re.fullmatch(r"\d{8}", value):
        return f"{value[:4]}-{value[4:6]}-{value[6:8]}"
    return value
