from __future__ import annotations

import pandas as pd

# Composite score weights
_W_RETURN = 0.5
_W_CONSIST = 0.3
_W_SLOPE = 0.2

# C-v2 warmup inputs + contribution controls
_WARMUP_LOOKBACK_TRADING_DAYS = 15
_WARMUP_MIN_TRADING_BARS = 10
_WARMUP_RECENT_TREND_BARS = 5
_WARMUP_TREND_WEIGHT = 0.45
_WARMUP_POSITION_WEIGHT = 0.25
_WARMUP_REBOUND_WEAK_WEIGHT = 0.15
_WARMUP_REBOUND_STRENGTH_WEIGHT = 0.15
_WARMUP_NARROW_RANGE_THRESHOLD = 0.006

# Clipping bounds for raw score normalization
_RAW_CLIP = 0.3
_RAW_RANGE = 2 * _RAW_CLIP


def _clamp(value: float, low: float, high: float) -> float:
    if value < low:
        return low
    if value > high:
        return high
    return value


def compute_trend_persistence_score(
    ticker: str,
    entry_date: str,
    as_of_ts: pd.Timestamp,
    entry_price: float,
    histories: dict[str, pd.DataFrame],
    version: str = "v2",
) -> float | None:
    """Score 0-100 indicating likelihood position keeps working over next ~5 trading days."""
    if version.lower() == "v1":
        return _compute_trend_persistence_score_v1(
            ticker=ticker,
            entry_date=entry_date,
            as_of_ts=as_of_ts,
            entry_price=entry_price,
            histories=histories,
        )
    return _compute_trend_persistence_score_v2(
        ticker=ticker,
        entry_date=entry_date,
        as_of_ts=as_of_ts,
        entry_price=entry_price,
        histories=histories,
    )


def _normalize_as_of_ts(as_of_ts: pd.Timestamp) -> pd.Timestamp:
    normalized = pd.Timestamp(as_of_ts)
    if normalized.tzinfo is None:
        return normalized.tz_localize("UTC")
    return normalized.tz_convert("UTC")


def _as_history_df(ticker: str, histories: dict[str, pd.DataFrame]) -> pd.DataFrame | None:
    df = histories.get(ticker.upper())
    if df is None or df.empty:
        return None
    df = df.copy()
    df.columns = df.columns.str.lower()
    df.index = pd.to_datetime(df.index, utc=True, errors="coerce")
    return df.dropna(how="all").sort_index()


def _daily_closes(df: pd.DataFrame) -> pd.Series:
    return df["close"].astype(float).groupby(df.index.date).last().sort_index()


def _trading_day_before_or_equal(df: pd.DataFrame, as_of_ts: pd.Timestamp) -> pd.Timestamp | None:
    days = sorted(set(df.index.date))
    target = as_of_ts.date()
    for d in reversed(days):
        if d <= target:
            return pd.Timestamp(d, tz="UTC")
    return None


def _trading_day_window(
    df: pd.DataFrame,
    anchor: pd.Timestamp,
    *,
    lookback_days: int,
) -> pd.Series:
    if df.empty or lookback_days <= 0:
        return pd.Series(dtype=float)
    closes = _daily_closes(df)
    days = list(closes.index)
    anchor_date = anchor.date()
    if anchor_date not in days:
        # entry-day close before execution day may not exist; use most recent prior trading day
        prior = _trading_day_before_or_equal(df, anchor)
        if prior is None or prior.date() not in days:
            return pd.Series(dtype=float)
        anchor_pos = days.index(prior.date())
    else:
        anchor_pos = days.index(anchor_date)
    start_pos = max(0, anchor_pos - lookback_days)
    return closes.iloc[start_pos:anchor_pos]


def _safe_last(value: pd.Series | None) -> float | None:
    if value is None or value.empty:
        return None
    try:
        return float(value.iloc[-1])
    except Exception:
        return None


def _compute_trend_persistence_score_v1(
    ticker: str,
    entry_date: str,
    as_of_ts: pd.Timestamp,
    entry_price: float,
    histories: dict[str, pd.DataFrame],
) -> float | None:
    """Original score using post-entry-only windows."""
    if entry_price <= 0:
        return None

    df = _as_history_df(ticker=ticker, histories=histories)
    if df is None:
        return None

    entry_ts = pd.Timestamp(entry_date).tz_localize("UTC")
    as_of_ts_utc = _normalize_as_of_ts(as_of_ts)
    since_entry = df[(df.index >= entry_ts) & (df.index <= as_of_ts_utc)]
    if since_entry.empty or len(since_entry) < 2:
        return None

    closes = since_entry["close"].astype(float)
    current_close = float(closes.iloc[-1])
    price_return = (current_close - entry_price) / entry_price

    daily_closes = since_entry.groupby(since_entry.index.date)["close"].last()
    if daily_closes.empty:
        consistency = 0.5
    else:
        consistency = (daily_closes > entry_price).sum() / len(daily_closes)

    recent_bars = since_entry[since_entry.index >= as_of_ts_utc - pd.Timedelta(days=2)]
    if len(recent_bars) >= 2:
        recent_close = float(recent_bars["close"].iloc[-1])
        first_close = float(recent_bars["close"].iloc[0])
        recent_slope = (recent_close - first_close) / first_close
    else:
        recent_slope = price_return

    raw = _W_RETURN * price_return + _W_CONSIST * (consistency - 0.5) + _W_SLOPE * recent_slope
    clipped = max(-_RAW_CLIP, min(_RAW_CLIP, raw))
    score = (clipped + _RAW_CLIP) / _RAW_RANGE * 100.0
    return round(score, 2)


def _compute_trend_persistence_score_v2(
    ticker: str,
    entry_date: str,
    as_of_ts: pd.Timestamp,
    entry_price: float,
    histories: dict[str, pd.DataFrame],
) -> float | None:
    """Signal with entry-window warmup context for reversal-aware C-v2."""
    if entry_price <= 0:
        return None

    df = _as_history_df(ticker=ticker, histories=histories)
    if df is None:
        return None

    entry_ts = pd.Timestamp(entry_date).tz_localize("UTC")
    as_of_ts_utc = _normalize_as_of_ts(as_of_ts)
    since_entry = df[(df.index >= entry_ts) & (df.index <= as_of_ts_utc)]
    if since_entry.empty or len(since_entry) < 2:
        return None

    closes = since_entry["close"].astype(float)
    current_close = float(closes.iloc[-1])
    price_return = (current_close - entry_price) / entry_price

    daily_closes = _daily_closes(since_entry)
    if daily_closes.empty:
        consistency = 0.5
    else:
        consistency = (daily_closes > entry_price).sum() / len(daily_closes)

    recent_bars = since_entry[since_entry.index >= as_of_ts_utc - pd.Timedelta(days=2)]
    if len(recent_bars) >= 2:
        recent_close = float(recent_bars["close"].iloc[-1])
        first_close = float(recent_bars["close"].iloc[0])
        recent_slope = (recent_close - first_close) / first_close
    else:
        recent_slope = price_return

    # Entry-side warmup: use 10-15 prior trading days (by date, not wall-clock days).
    pre_entry = df[df.index < entry_ts]
    warmup_signal = 0.0
    if not pre_entry.empty:
        pre_entry_daily = _daily_closes(pre_entry)
        if len(pre_entry_daily) >= _WARMUP_MIN_TRADING_BARS:
            # 15 trading day trend window (or earliest available)
            lookback_window = _trading_day_window(pre_entry, anchor=entry_ts, lookback_days=_WARMUP_LOOKBACK_TRADING_DAYS)
            if lookback_window.empty:
                lookback_window = pre_entry_daily.iloc[-_WARMUP_LOOKBACK_TRADING_DAYS:]

            pre_entry_anchor_close = _safe_last(lookback_window)
            pre_entry_price = _safe_last(pre_entry_daily)
            if pre_entry_anchor_close is None or pre_entry_price is None or pre_entry_price <= 0:
                return _score_from_components(price_return, consistency, recent_slope, 0.0)

            pre_entry_return_15d = (pre_entry_price - pre_entry_anchor_close) / pre_entry_anchor_close
            pre_entry_return_5d = None
            if len(pre_entry_daily) > _WARMUP_RECENT_TREND_BARS:
                pre_entry_recent = pre_entry_daily.iloc[-_WARMUP_RECENT_TREND_BARS:]
                pre_entry_recent_ago = float(pre_entry_recent.iloc[0])
                pre_entry_recent_return = (pre_entry_price - pre_entry_recent_ago) / pre_entry_recent_ago
                pre_entry_return_5d = pre_entry_recent_return

            pre_entry_high = float(pre_entry_daily.max())
            pre_entry_low = float(pre_entry_daily.min())
            pre_entry_position = 0.5
            if pre_entry_high > pre_entry_low:
                pre_entry_position = (entry_price - pre_entry_low) / (pre_entry_high - pre_entry_low)
                pre_entry_position = _clamp(pre_entry_position, 0.0, 1.0)

            warmup_trend_signal = _clamp(pre_entry_return_15d, -0.2, 0.2)
            pre_entry_position_score = (0.5 - pre_entry_position) * 0.5
            if pre_entry_high > pre_entry_low:
                range_width = pre_entry_high - pre_entry_low
                position_weight_scale = _clamp(range_width / (abs(entry_price) * _WARMUP_NARROW_RANGE_THRESHOLD), 0.0, 1.0)
            else:
                position_weight_scale = 0.0

            warmup_rebound_signal = _clamp((entry_price - pre_entry_price) / pre_entry_price, -0.12, 0.12)
            if pre_entry_return_5d is not None:
                # Reversal support: short-term recovery inside prior down move.
                warmup_reversal_signal = _clamp(pre_entry_return_5d - pre_entry_return_15d, -0.10, 0.10)
            else:
                warmup_reversal_signal = 0.0

            if pre_entry_return_15d < -0.06 and pre_entry_return_5d is not None and pre_entry_return_5d > 0:
                warmup_reversal_signal = max(warmup_reversal_signal, _clamp(pre_entry_return_5d * 1.2, 0.0, 0.10))
            elif pre_entry_return_15d > 0.15:
                # avoid over-favoring momentum continuation into expensive late-stage entries
                warmup_trend_signal *= 0.75

            warmup_signal = (
                _WARMUP_TREND_WEIGHT * warmup_trend_signal
                + _WARMUP_POSITION_WEIGHT * pre_entry_position_score * position_weight_scale
                + _WARMUP_REBOUND_WEAK_WEIGHT * warmup_reversal_signal
                + _WARMUP_REBOUND_STRENGTH_WEIGHT * warmup_rebound_signal
            )
            warmup_signal = _clamp(warmup_signal, -0.18, 0.18)

    return _score_from_components(price_return, consistency, recent_slope, warmup_signal)


def _score_from_components(
    price_return: float,
    consistency: float,
    recent_slope: float,
    warmup_signal: float,
) -> float | None:
    raw = _W_RETURN * price_return + _W_CONSIST * (consistency - 0.5) + _W_SLOPE * recent_slope + warmup_signal
    clipped = max(-_RAW_CLIP, min(_RAW_CLIP, raw))
    return round((clipped + _RAW_CLIP) / _RAW_RANGE * 100.0, 2)
