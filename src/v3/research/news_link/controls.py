"""分析期控制变量(预注册§2.3):mom_12_1 / dv60 / 财报窗标签。

纯函数吃 ticker 自己的日线 bar 序列(dict 列表,升序),session 为 ISO 日期。
数据不足一律 None,不猜。
"""
from __future__ import annotations

import bisect
from typing import Any


def _idx_before(bars: list[dict[str, Any]], session: str) -> int | None:
    """严格早于 session 的最后一根 bar 的下标。"""
    dates = [b["date"] for b in bars]
    i = bisect.bisect_left(dates, session) - 1
    return i if i >= 0 else None


def mom_12_1(bars: list[dict[str, Any]], session: str) -> float | None:
    """12-1 动量:t-252 到 t-21 的复权收益(跳过最近一个月),t=session 前一根 bar。"""
    i = _idx_before(bars, session)
    if i is None or i - 252 < 0:
        return None
    a, b = bars[i - 252]["adj_close"], bars[i - 21]["adj_close"]
    if not a or not b:
        return None
    return b / a - 1.0


def dv60(bars: list[dict[str, Any]], session: str) -> float | None:
    """session 前 60 根 bar 的中位 dollar-volume(raw close × volume)。"""
    i = _idx_before(bars, session)
    if i is None or i - 59 < 0:
        return None
    vals = sorted(b["close"] * b["volume"] for b in bars[i - 59 : i + 1])
    return vals[len(vals) // 2]


def price_at(bars: list[dict[str, Any]], session: str) -> float | None:
    i = _idx_before(bars, session)
    return bars[i]["close"] if i is not None else None


def earnings_window_flag(
    report_dates: list[str], session: str, trading_days: list[str], *, radius: int = 1
) -> bool:
    """session 是否落在任一财报日 ±radius 个交易日内(预注册§4)。"""
    return earnings_rel_day(report_dates, session, trading_days, radius=radius) is not None


def earnings_rel_day(
    report_dates: list[str], session: str, trading_days: list[str], *, radius: int = 1
) -> int | None:
    """session 相对最近财报日的交易日差(Amendment 1):−1=报告前一日,0=当日,+1=后一日。
    超出 ±radius 或无匹配 → None。"""
    si = bisect.bisect_left(trading_days, session)
    if si >= len(trading_days) or trading_days[si] != session:
        return None
    best: int | None = None
    for rd in report_dates:
        ri = bisect.bisect_left(trading_days, rd)  # 非交易日财报映射到下一时段
        if ri >= len(trading_days):
            continue
        rel = si - ri
        if abs(rel) <= radius and (best is None or abs(rel) < abs(best)):
            best = rel
    return best
