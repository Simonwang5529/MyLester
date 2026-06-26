"""Event Tape probe for the semiconductor-cluster Special Event Overlay (outside_lester).

Read-only Schwab market data only. Computes, per candidate:
  - location: above_open / above_vwap / dist_to_vwap / pct_from_open
  - structure (COMPLETED bars only, gated on bar freshness): three_green / volume_trend / at_new_high
  - Anti-Chase classification: BUY / WATCH / EXTENDED / OUT
And cluster-level: breadth, Confidence, sizing tier, rank in/out boundary stability.

Bug fixes baked in as spec:
  1. In-progress bar excluded from structure/volume (use todays[:-1]).
  2. 6-minute bar-freshness gate: if latest bar is stale, structure judgments disabled.

Run: PYTHONPATH=src .venv/bin/python runtime/lester_engine_backtests/decision_journal/event_tape_probe.py
"""
import json
import datetime as dt

from mypeice.agents.investment.brokers.schwab import SchwabBrokerClient
from mypeice.agents.investment.shadow_live.schwab_market_data import (
    SchwabMarketDataAdapter,
    ensure_market_data_only,
)

CAND = ['MU', 'NVDA', 'AVGO', 'AMD', 'ARM', 'MRVL', 'TSM', 'MPWR',
        'VRT', 'ETN', 'VST', 'CEG', 'ANET', 'CLS']
CTX = ['SMH', 'QQQ']
ALL = CAND + CTX
FRESH_MAX_MIN = 6.0


def _parse_dt(s):
    try:
        return dt.datetime.fromisoformat(str(s))
    except Exception:
        return None


def main():
    c = SchwabBrokerClient(profile='market_data')
    a = SchwabMarketDataAdapter(c)
    ensure_market_data_only(a)
    now = dt.datetime.now(dt.timezone.utc)
    today = now.date().isoformat()
    quotes = a.get_quotes(ALL)
    out = {}

    for t in ALL:
        bars = a.get_intraday_bars(t, frequency=5)
        todays = [b for b in bars if str(b.get('datetime', '')).startswith(today)]
        q = quotes.get(t)
        last = getattr(q, 'last', None) if q else None
        if last is None and todays:
            last = todays[-1]['close']
        last_bar_dt = _parse_dt(todays[-1]['datetime']) if todays else None
        age_min = ((now - last_bar_dt).total_seconds() / 60.0) if last_bar_dt else None
        fresh = (age_min is not None and age_min <= FRESH_MAX_MIN)
        completed = todays[:-1] if len(todays) >= 1 else []  # BUGFIX 1: drop in-progress bar
        day_open = todays[0]['open'] if todays else None
        den = sum(b['volume'] for b in todays)
        vwap = (sum(((b['high'] + b['low'] + b['close']) / 3.0) * b['volume'] for b in todays) / den) if den else None
        early_high = max((b['high'] for b in todays), default=None)
        above_open = (last > day_open) if (last is not None and day_open is not None) else None
        above_vwap = (last > vwap) if (last is not None and vwap is not None) else None
        dist_vwap = round((last / vwap - 1) * 100, 2) if (last and vwap) else None
        pct_open = round((last / day_open - 1) * 100, 2) if (last and day_open) else None

        three_green = volume_trend = at_new_high = None
        if fresh and len(completed) >= 3:  # BUGFIX 2: structure only when bars are fresh
            last3 = completed[-3:]
            three_green = all(b['close'] > b['open'] for b in last3)
            if len(completed) >= 4:
                recent = sum(b['volume'] for b in completed[-2:]) / 2.0
                prior = sum(b['volume'] for b in completed[-4:-2]) / 2.0
                volume_trend = ('expanding' if recent > prior * 1.05
                                else 'declining' if recent < prior * 0.95 else 'flat')
            at_new_high = (early_high is not None and completed[-1]['high'] >= early_high - 1e-9)

        out[t] = dict(
            last=last, day_open=day_open, vwap=vwap, early_high=early_high,
            above_open=above_open, above_vwap=above_vwap,
            dist_vwap_pct=dist_vwap, pct_from_open=pct_open,
            cum_volume=(sum(b['volume'] for b in todays) if todays else None),
            bars_today=len(todays) > 0, n_bars=len(todays), n_completed=len(completed),
            last_bar_age_min=(round(age_min, 1) if age_min is not None else None),
            bar_fresh=fresh, three_green=three_green, volume_trend=volume_trend,
            at_new_high=at_new_high, quote_time=q.quote_time_iso() if q else None,
        )

    have = all(out[t]['day_open'] is not None for t in ALL)
    structure_enabled = all(out[t]['bar_fresh'] for t in ALL)
    breadth = sum(1 for t in CAND if out[t]['above_open']) if have else None

    def classify(t):
        o = out[t]
        if not o['above_open']:
            return 'OUT'
        if o['dist_vwap_pct'] is not None and o['dist_vwap_pct'] > 3.0:
            return 'EXTENDED'
        if o['three_green'] and o['at_new_high']:
            return 'EXTENDED'
        if o['pct_from_open'] is not None and o['pct_from_open'] > 8.0:
            return 'WATCH'
        if (o['above_vwap'] and o['dist_vwap_pct'] is not None
                and o['dist_vwap_pct'] <= 1.8 and o['volume_trend'] != 'declining'):
            return 'BUY'
        return 'WATCH'

    cls = {t: classify(t) for t in CAND}
    strong = sorted([t for t in CAND if out[t]['above_vwap'] and out[t]['above_open']],
                    key=lambda t: out[t]['pct_from_open'] or -999, reverse=True)

    # Rank instability: only the in/out boundary (rank3 vs rank4) matters, not internal order.
    ao_ranked = sorted([t for t in CAND if out[t]['above_open']],
                       key=lambda t: out[t]['pct_from_open'] or -999, reverse=True)
    boundary = None
    if len(ao_ranked) >= 4:
        p3 = out[ao_ranked[2]]['pct_from_open'] or 0
        p4 = out[ao_ranked[3]]['pct_from_open'] or 0
        boundary = dict(rank3=ao_ranked[2], rank4=ao_ranked[3],
                        margin_pct=round(p3 - p4, 2), contested=(abs(p3 - p4) < 0.3))

    def confidence():
        if not have:
            return 'UNKNOWN'
        smh_ok = out['SMH']['above_open'] and out['SMH']['above_vwap']
        if smh_ok and out['QQQ']['above_vwap'] and (breadth or 0) >= 12:
            return 'HIGH'
        if smh_ok and (breadth or 0) >= 10:
            return 'MED'
        if (breadth or 0) >= 9:
            return 'LOW'
        return 'NONE'

    def sizing_tier():
        b = breadth or 0
        if b >= 12:
            return 'strong: total<=50%'
        if b >= 10:
            return 'normal: total<=30-40%'
        if b == 9:
            return 'probe: total<=20%'
        return 'none: WAIT'

    # Graduated QQQ macro gate
    qo, qv = out['QQQ']['above_open'], out['QQQ']['above_vwap']
    if qv:
        qqq_gate = 'clean'
    elif qo is False and qv is False:
        qqq_gate = 'risk_off_light_or_none'
    elif qo is False and qv:
        qqq_gate = 'below_open_above_vwap_light'
    else:
        qqq_gate = 'unknown'

    print(json.dumps(dict(
        connected=c.is_connected(), as_of_utc=now.isoformat(), today=today,
        intraday_bars_available=have, structure_enabled=structure_enabled,
        smh_above_open=out['SMH']['above_open'], smh_above_vwap=out['SMH']['above_vwap'],
        qqq_above_open=qo, qqq_above_vwap=qv, qqq_gate=qqq_gate,
        breadth_above_open=breadth, confidence=confidence(), sizing_tier=sizing_tier(),
        classification=cls,
        strong_ranked=[(t, out[t]['pct_from_open'], cls[t]) for t in strong],
        rank_boundary=boundary, tickers=out,
    ), indent=2, default=str))


if __name__ == '__main__':
    main()
