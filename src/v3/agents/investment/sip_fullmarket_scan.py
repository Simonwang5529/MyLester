"""src/v3/agents/investment/sip_fullmarket_scan.py

Full-market SIP universe — PARALLEL capture lane (spec freeze 7515f3fa6).

The main scan's candidate feed is a Yahoo attention-list keyhole; this lane
screens the ENTIRE US common-stock listing against the SAME frozen
thresholds, into its own ledger, so that months of PIT-clean full-market
accrual exist by the time H1's verdict decides whether H1' (the full-market
hypothesis, its own future spec) is worth registering. Its first deliverable
is the daily `coverage_vs_keyhole` block: exactly what the keyhole misses.

OBSERVATION ONLY: feeds no gate, score, selector, or lane. The frozen H1
feed and ledger are untouched (the main ledger is read read-only for the
coverage comparison). The scan body IS `run_sip_scan` — same screen math,
same consensus-date rule, same provenance, same catalyst capture — with an
injected candidate list and an in-memory batch price service; the lanes
cannot drift.
"""
from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from v3.agents.investment.sip_scan import (
    DEFAULT_LEDGER_PATH as MAIN_LEDGER_PATH,
    _default_earnings_fetcher,
    _fetch_ticker_meta,
    _read_prior_ledger_row,
    run_sip_scan,
)

log = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_LEDGER_PATH = _REPO_ROOT / "runtime" / "shadow_live" / "phase13" / "sip_fullmarket_ledger.jsonl"
DEFAULT_ARTIFACT_PATH = _REPO_ROOT / "runtime" / "pool_intelligence" / "sip_fullmarket_latest.json"
DEFAULT_FORWARD_TRACKING_PATH = (
    _REPO_ROOT / "runtime" / "shadow_live" / "phase13" / "sip_fullmarket_forward_tracking.jsonl"
)
DEFAULT_SYMBOLS_CACHE_PATH = _REPO_ROOT / "runtime" / "pool_intelligence" / "us_symbols_cache.json"

FULLMARKET_SPEC_SHA = "7515f3fa6"

_SYMBOL_DIRECTORY_URLS = (
    "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt",
    "https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt",
)
_COMMON_STOCK_RE = re.compile(r"^[A-Z]{1,5}$")
# Nasdaq 5-letter W/R/U suffix classes (warrants/rights/units) pass the symbol
# regex but are not common stock; the directory's Security Name is the
# standard way to exclude them (revision noted in the spec, pre-first-row).
_NON_COMMON_NAME_RE = re.compile(r"\b(warrants?|rights?|units?)\b", re.IGNORECASE)
_BATCH_CHUNK = 400
_CHUNK_PAUSE_SECONDS = 1.0  # stay under Yahoo's rate limiter
_RETRY_COOLDOWN_SECONDS = 15.0
_COVARIATE_COOLDOWN_SECONDS = 45.0


def is_enabled() -> bool:
    """Kill-switch: the lane is network-heavy (full-market daily bars)."""
    return os.getenv("MYPEICE_SIP_FULLMARKET_ENABLED", "1").strip().lower() in {"1", "true", "yes", "on"}


def parse_symbol_directory(text: str) -> list[str]:
    """Common stocks from one NASDAQ Trader symbol directory (frozen filter:
    Test Issue == N, ETF == N, symbol =~ ^[A-Z]{1,5}$ — units, warrants,
    preferreds, and dotted share classes are uniformly excluded)."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return []
    header = [col.strip() for col in lines[0].split("|")]
    try:
        sym_idx = next(i for i, c in enumerate(header) if c in ("Symbol", "ACT Symbol"))
        name_idx = header.index("Security Name")
        test_idx = header.index("Test Issue")
        etf_idx = header.index("ETF")
    except (StopIteration, ValueError):
        return []
    out: list[str] = []
    for line in lines[1:]:
        if line.startswith("File Creation Time"):
            continue
        cols = [c.strip() for c in line.split("|")]
        if len(cols) <= max(sym_idx, name_idx, test_idx, etf_idx):
            continue
        symbol = cols[sym_idx].upper()
        if cols[test_idx] != "N" or cols[etf_idx] != "N" or not _COMMON_STOCK_RE.match(symbol):
            continue
        if _NON_COMMON_NAME_RE.search(cols[name_idx]):
            continue
        out.append(symbol)
    return out


def _http_get(url: str) -> str:
    import httpx

    with httpx.Client(timeout=30.0, follow_redirects=True) as client:
        resp = client.get(url)
        resp.raise_for_status()
        return resp.text


def fetch_us_common_stock_symbols(
    *,
    http_get: Callable[[str], str] | None = None,
    cache_path: Path = DEFAULT_SYMBOLS_CACHE_PATH,
) -> tuple[list[str], str]:
    """(symbols, source). Write-through cache so one failed directory fetch
    cannot hole the forward accrual; `source` ("directory" | "cache") is
    recorded on the row. Raises only when the directories AND the cache fail.
    """
    get = http_get or _http_get
    try:
        symbols = sorted(
            {s for url in _SYMBOL_DIRECTORY_URLS for s in parse_symbol_directory(get(url))}
        )
        if not symbols:
            raise RuntimeError("symbol directories parsed to zero symbols")
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(
            {"fetched_at": datetime.now(timezone.utc).isoformat(), "symbols": symbols}))
        return symbols, "directory"
    except Exception as exc:
        try:
            cached = json.loads(cache_path.read_text())["symbols"]
            log.warning("Symbol directory fetch failed (%s); using cached list of %d", exc, len(cached))
            return list(cached), "cache"
        except Exception:
            raise RuntimeError(f"symbol directories and cache both unavailable: {exc}") from exc


class BatchBars:
    """In-memory get_price_range over a pre-downloaded batch — what lets
    run_sip_scan screen thousands of names without per-ticker fetches."""

    def __init__(self, bars_by_ticker: dict[str, list[dict]]) -> None:
        self.bars_by_ticker = bars_by_ticker

    def get_price_range(self, ticker: str, start: str, end: str) -> list[dict]:
        return [
            b for b in self.bars_by_ticker.get(ticker.upper(), [])
            if start <= b.get("date", "") <= end
        ]


def batch_daily_bars(
    symbols: list[str], *, start: str, end: str
) -> tuple[dict[str, list[dict]], int]:
    """(bars_by_ticker, sanity_dropped) via chunked yfinance batch download.
    Per-ticker sanity reuses PriceService._history_is_sane (the per-bar jump
    check that already guards the main lane); insane series are dropped and
    counted rather than screened.
    """
    import time as _time

    import yfinance as yf

    from v3.agents.investment.prices import PriceService

    # A full-market sweep would otherwise emit hundreds of per-symbol
    # "possibly delisted" lines into the scheduler log every day.
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)

    out: dict[str, list[dict]] = {}
    sanity_dropped = 0

    def _sweep(targets: list[str]) -> None:
        nonlocal sanity_dropped
        for i in range(0, len(targets), _BATCH_CHUNK):
            chunk = targets[i : i + _BATCH_CHUNK]
            try:
                # threads=False is load-bearing: yfinance's multitasking spawns
                # one thread per ticker, and each thread leaks a curl_cffi
                # session (2 pipes + 1 socket) plus a peewee sqlite connection
                # to the tz cache that GC never reclaims. A full-market sweep
                # under threads=True floods the scheduler's fd table (~2,400 fds
                # observed live 2026-07-29) and every open() afterwards raises
                # EBADF until the process restarts. Serial is ~108ms/symbol
                # (~12min for the sweep) and holds fds flat.
                frame = yf.download(
                    chunk, start=start, end=end, auto_adjust=True,
                    group_by="ticker", threads=False, progress=False,
                )
            except Exception as exc:
                log.warning("Full-market batch chunk failed (%s)", exc)
                continue
            if frame is None or frame.empty:
                continue
            for symbol in chunk:
                try:
                    sub = frame[symbol] if len(chunk) > 1 else frame
                except (KeyError, IndexError):
                    continue
                sub = sub.dropna(subset=["Close"])
                if sub.empty:
                    continue
                if not PriceService._history_is_sane(sub):
                    sanity_dropped += 1
                    continue
                bars = []
                for idx, row in sub.iterrows():
                    bars.append(
                        {
                            "date": idx.date().isoformat() if hasattr(idx, "date") else str(idx)[:10],
                            "open": float(row["Open"]),
                            "high": float(row["High"]),
                            "low": float(row["Low"]),
                            "close": float(row["Close"]),
                            "volume": float(row["Volume"]) if row.get("Volume") == row.get("Volume") else 0.0,
                        }
                    )
                out[symbol] = bars
            _time.sleep(_CHUNK_PAUSE_SECONDS)  # stay under Yahoo's rate limiter

    _sweep(symbols)
    # One retry pass for whatever the limiter ate (observed live: a handful
    # of YFRateLimitError per few hundred names). Genuinely dead symbols
    # simply fail again and surface as fetch_fail in provenance.
    missing = [s for s in symbols if s not in out]
    if missing and len(missing) < len(symbols):
        _time.sleep(_RETRY_COOLDOWN_SECONDS)
        _sweep(missing)
    return out, sanity_dropped


def _with_rate_limit_retry(
    fetch: Callable[[str], Any],
    *,
    cooldown: float = _COVARIATE_COOLDOWN_SECONDS,
    sleeper: Callable[[float], None] | None = None,
) -> Callable[[str], Any]:
    """Retry-once wrapper for the per-finalist covariate fetchers
    (meta/earnings), which hit Yahoo's quoteSummary endpoint right after the
    full-market batch download has exhausted its rate budget — observed live
    2026-07-17: 20/20 finalists lost earnings_window AND sector to rate
    limiting, which starves the H2 family (every member `unclassified`).
    First failure sleeps ONCE globally (the limiter window refills), then
    every ticker gets a single immediate retry; a second failure propagates
    so the scan's honest-None handling stays exactly as frozen (f1a4b268a).
    """
    if sleeper is None:
        import time as _time

        sleeper = _time.sleep
    state = {"cooled": False}

    def wrapped(ticker: str) -> Any:
        try:
            return fetch(ticker)
        except Exception:
            if not state["cooled"]:
                state["cooled"] = True
                sleeper(cooldown)
            return fetch(ticker)

    return wrapped


def run_fullmarket_scan(
    *,
    ledger_path: Path = DEFAULT_LEDGER_PATH,
    artifact_path: Path = DEFAULT_ARTIFACT_PATH,
    forward_tracking_path: Path = DEFAULT_FORWARD_TRACKING_PATH,
    main_ledger_path: Path = MAIN_LEDGER_PATH,
    symbol_fetcher: Callable[[], tuple[list[str], str]] | None = None,
    bars_fetcher: Callable[..., tuple[dict[str, list[dict]], int]] | None = None,
    intraday_fetcher: Callable[[str], list[dict]] | None = None,
    meta_fetcher: Callable[[str], dict] | None = None,
    earnings_fetcher: Callable[[str], dict] | None = None,
    news_fetcher: Callable[[str], list[dict]] | None = None,
    now: datetime | None = None,
) -> dict:
    """One full-market capture cycle: symbols -> batch bars -> the SAME
    frozen screen via run_sip_scan -> parallel ledger row annotated with the
    lane marker and the coverage-vs-keyhole block."""
    now = now or datetime.now(timezone.utc)
    try:
        symbols, symbol_source = (symbol_fetcher or fetch_us_common_stock_symbols)()
    except Exception as exc:
        log.error("Full-market scan: no symbols (%s)", exc)
        return {"skipped": "no_symbols"}

    from v3.agents.investment.sip_scan import _DAILY_LOOKBACK_DAYS
    from datetime import timedelta

    end_date = now.date().isoformat()
    start_date = (now.date() - timedelta(days=_DAILY_LOOKBACK_DAYS)).isoformat()
    fetch_bars = bars_fetcher or (
        lambda syms, start, end: batch_daily_bars(syms, start=start, end=end)
    )
    # Default covariate fetchers get the rate-limit retry wrapper on THIS
    # lane only (the main scan has no preceding batch download to starve it);
    # injected fetchers (tests) pass through untouched.
    if meta_fetcher is None:
        meta_fetcher = _with_rate_limit_retry(_fetch_ticker_meta)
    if earnings_fetcher is None:
        earnings_fetcher = _with_rate_limit_retry(_default_earnings_fetcher())
    # QQQ rides along: run_sip_scan needs it for the qqq_day_return covariate.
    bars_by_ticker, sanity_dropped = fetch_bars([*symbols, "QQQ"], start_date, end_date)

    def _finalize(row: dict) -> dict[str, Any]:
        extra: dict[str, Any] = {
            "lane": "fullmarket",
            "spec_sha": FULLMARKET_SPEC_SHA,
            "symbol_source": symbol_source,
            "symbols_screened": len(symbols),
            "sanity_dropped": sanity_dropped,
        }
        main_row = _read_prior_ledger_row(Path(main_ledger_path))
        if main_row and main_row.get("date") == row.get("date"):
            keyhole = {t["ticker"] for t in main_row.get("tickers") or []}
            full = {t["ticker"] for t in row.get("tickers") or []}
            extra["coverage_vs_keyhole"] = {
                "keyhole_finalists": sorted(keyhole),
                "fullmarket_finalists": sorted(full),
                "overlap": sorted(keyhole & full),
                "keyhole_only": sorted(keyhole - full),
                "fullmarket_only": sorted(full - keyhole),
            }
        return extra

    return run_sip_scan(
        ledger_path=Path(ledger_path),
        artifact_path=Path(artifact_path),
        forward_tracking_path=Path(forward_tracking_path),
        candidate_tickers=list(symbols),
        replace_feed=True,
        price_service=BatchBars(bars_by_ticker),
        intraday_fetcher=intraday_fetcher,
        meta_fetcher=meta_fetcher,
        earnings_fetcher=earnings_fetcher,
        news_fetcher=news_fetcher,
        now=now,
        row_finalizer=_finalize,
    )
