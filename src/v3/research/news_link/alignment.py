"""事件时间戳 → 交易时段归属 → R₀/drift 窗口(spec §5.1)。

R₀ = 事件前最后收盘 → 归属时段收盘;drift = 归属时段收盘 → +h 个交易日收盘。
纯函数,日历由调用方从基准日线序列的键提供(PIT 一致)。
"""
from __future__ import annotations

import bisect
from datetime import datetime
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
_CLOSE_MINUTES = 16 * 60

# AV NEWS_SENTIMENT time_published 时区,由 scripts/research/probe_av_news_tz.py
# 于 2026-08-05 标定(证据:财报通稿小时峰值)。改动必须重跑探针。
AV_TIME_PUBLISHED_TZ = "UTC"


def parse_time_published(raw: str, *, source_tz: str) -> datetime:
    dt = datetime.strptime(str(raw)[:15], "%Y%m%dT%H%M%S")
    return dt.replace(tzinfo=ZoneInfo(source_tz)).astimezone(ET)


def assign_session(ts_et: datetime, trading_days: list[str]) -> str | None:
    d = ts_et.astimezone(ET).date().isoformat()
    minutes = ts_et.astimezone(ET).hour * 60 + ts_et.astimezone(ET).minute
    if d in trading_days and minutes < _CLOSE_MINUTES:
        return d
    i = bisect.bisect_right(trading_days, d)
    return trading_days[i] if i < len(trading_days) else None


def event_windows(
    session: str, trading_days: list[str], horizons: tuple[int, ...] = (5, 20)
) -> dict | None:
    i = bisect.bisect_left(trading_days, session)
    if i >= len(trading_days) or trading_days[i] != session or i == 0:
        return None
    drift = {h: trading_days[i + h] if i + h < len(trading_days) else None for h in horizons}
    return {"prev": trading_days[i - 1], "session": session, "drift": drift}


def _ret(closes: dict[str, float], a: str | None, b: str | None) -> float | None:
    if not a or not b:
        return None
    ca, cb = closes.get(a), closes.get(b)
    if not ca or not cb:
        return None
    return cb / ca - 1.0


def compute_returns(
    closes: dict[str, float],
    bench_closes: dict[str, float],
    windows: dict,
    horizons: tuple[int, ...] = (5, 20),
) -> dict:
    out: dict = {}
    r = _ret(closes, windows["prev"], windows["session"])
    b = _ret(bench_closes, windows["prev"], windows["session"])
    out["r0"] = None if r is None or b is None else r - b
    for h in horizons:
        end = windows["drift"].get(h)
        r = _ret(closes, windows["session"], end)
        b = _ret(bench_closes, windows["session"], end)
        out[f"resid_{h}d"] = None if r is None or b is None else r - b
    return out
