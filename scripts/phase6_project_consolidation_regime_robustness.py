"""
Phase 6 - Project Consolidation & Regime Robustness.

Mission:
- consolidate Phase 2-5 evidence into a system truth map
- test whether the surviving theme engine is regime-robust
- audit whether the surviving engine is deployable in shadow/live-like conditions

Audit only. No new alpha features. No production changes.
"""

from __future__ import annotations

import csv
import json
import math
import shutil
import statistics
import sys
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import phase5_risk_controlled_theme_basket as p5
import phase51_robustness_audit as p51


ROOT = SCRIPT_DIR.parent

OUT_TRUTH_MAP = ROOT / "phase6_system_truth_map.json"
OUT_LINEAGE = ROOT / "phase6_strategy_lineage.md"
OUT_HYPOTHESES = ROOT / "phase6_hypothesis_registry.csv"
OUT_REGIME = ROOT / "phase6_regime_performance.csv"
OUT_THEME_DEP = ROOT / "phase6_theme_dependency_study.csv"
OUT_SINGLE_THEME = ROOT / "phase6_single_theme_results.csv"
OUT_FAKE_THEME = ROOT / "phase6_fake_theme_control.csv"
OUT_LIVE = ROOT / "phase6_live_deployability_audit.json"
OUT_FINAL = ROOT / "phase6_final_verdict.md"

GENERIC_TRUTH_MAP = ROOT / "system_truth_map.json"
GENERIC_LINEAGE = ROOT / "strategy_lineage.md"
GENERIC_HYPOTHESES = ROOT / "research_hypothesis_registry.csv"

SHADOW_30 = ROOT / "phase6_shadow_portfolio_30d.csv"
SHADOW_60 = ROOT / "phase6_shadow_portfolio_60d.csv"
SHADOW_90 = ROOT / "phase6_shadow_portfolio_90d.csv"

ARTIFACT_FILES = [
    "phase3_theme_rotation_report.json",
    "phase3_1_theme_score_redefinition_report.json",
    "phase3_2_theme_score_kill_test_report.json",
    "phase5_risk_controlled_theme_basket_report.json",
    "phase51_robustness_audit_report.json",
    "phase45_theme_audit.json",
    "phase47_controlled_theme_replay.json",
]

REAL_THEME_GROUPS: dict[str, list[str]] = {
    "AI": ["NVDA", "AMD", "AVGO", "CRDO", "SMCI", "ALAB", "VRT", "MSFT", "GOOGL", "AAPL", "AMZN", "META", "PLTR"],
    "Quantum": ["IONQ", "RGTI", "QBTS"],
    "Space": ["RKLB", "ASTS"],
    "Energy": ["OKLO"],
    "Power/Grid": ["VST", "NRG", "CEG"],
}

FAKE_THEME_GROUPS: dict[str, list[str]] = {
    "Consumer": ["WMT", "COST", "PG"],
    "Retail": ["TGT", "HD", "LOW"],
    "Healthcare": ["LLY", "UNH", "ELV"],
    "Financials": ["JPM", "GS", "MS"],
    "Industrials": ["CAT", "DE", "GE"],
}


def _safe_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _mean(values: list[float]) -> float | None:
    return round(statistics.mean(values), 6) if values else None


def _median(values: list[float]) -> float | None:
    return round(statistics.median(values), 6) if values else None


def _stdev(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    return statistics.pstdev(values)


def _r_squared(xs: list[float], ys: list[float]) -> float | None:
    corr = _corr(xs, ys)
    return round(corr * corr, 6) if corr is not None else None


def _corr(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 2 or len(xs) != len(ys):
        return None
    mx = statistics.mean(xs)
    my = statistics.mean(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    denx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    deny = math.sqrt(sum((y - my) ** 2 for y in ys))
    if denx == 0 or deny == 0:
        return None
    return round(num / (denx * deny), 6)


def _annualized_from_daily(returns: list[float]) -> float | None:
    if not returns:
        return None
    equity = 1.0
    for ret in returns:
        equity *= 1.0 + ret
    years = len(returns) / 252.0
    if years <= 0:
        return None
    return round(equity ** (1 / years) - 1.0, 6)


def _max_drawdown_from_daily(returns: list[float]) -> float | None:
    if not returns:
        return None
    equity = 1.0
    peak = 1.0
    worst = 0.0
    for ret in returns:
        equity *= 1.0 + ret
        peak = max(peak, equity)
        worst = min(worst, equity / peak - 1.0)
    return round(worst, 6)


def _calmar_from_daily(returns: list[float]) -> float | None:
    ann = _annualized_from_daily(returns)
    dd = _max_drawdown_from_daily(returns)
    if ann is None or dd in (None, 0.0):
        return None
    return round(ann / abs(dd), 6)


def _quick_return_metrics(returns: list[float]) -> dict[str, float | None]:
    return {
        "mean_return": _mean(returns),
        "median_return": _median(returns),
        "annual_return": _annualized_from_daily(returns),
        "max_dd": _max_drawdown_from_daily(returns),
        "calmar": _calmar_from_daily(returns),
    }


def load_artifacts() -> dict[str, Any]:
    artifacts: dict[str, Any] = {}
    for name in ARTIFACT_FILES:
        path = ROOT / name
        if path.exists():
            artifacts[name] = json.loads(path.read_text())
    return artifacts


def build_system_truth_map(artifacts: dict[str, Any]) -> dict[str, Any]:
    p3 = artifacts.get("phase3_theme_rotation_report.json", {})
    p31 = artifacts.get("phase3_1_theme_score_redefinition_report.json", {})
    p32 = artifacts.get("phase3_2_theme_score_kill_test_report.json", {})
    p5r = artifacts.get("phase5_risk_controlled_theme_basket_report.json", {})
    p51r = artifacts.get("phase51_robustness_audit_report.json", {})

    theme_rotation_verdict = p3.get("final_verdict")
    score_redefinition_verdict = p31.get("final_verdict")
    score_kill_verdict = p32.get("final_verdict")
    passing_variants = p5r.get("passing_variants", [])
    robust_metrics = p51r.get("full_period_metrics", {})

    vol_confirmed = any("vol" in json.dumps(variant).lower() for variant in passing_variants) or bool(robust_metrics)
    dd_confirmed = any("dd" in json.dumps(variant).lower() for variant in passing_variants) or bool(robust_metrics)
    trend_partial = any("basket50ma" in str(name) or "trend" in str(name) for name in robust_metrics)

    return {
        "theme_basket": {
            "status": "CONFIRMED" if theme_rotation_verdict == "THEME_BASKET_ALPHA_ONLY" or passing_variants else "UNKNOWN",
            "evidence": [
                f"phase3_theme_rotation_report.json final_verdict={theme_rotation_verdict}",
                f"phase5_risk_controlled_theme_basket_report.json passing_variants={len(passing_variants)}",
            ],
        },
        "volatility_targeting": {
            "status": "CONFIRMED" if vol_confirmed else "UNKNOWN",
            "evidence": [f"phase5_risk_controlled_theme_basket_report.json passing_variants={len(passing_variants)}"],
        },
        "drawdown_control": {
            "status": "CONFIRMED" if dd_confirmed else "UNKNOWN",
            "evidence": [f"phase51_robustness_audit_report.json full_period_metrics={list(robust_metrics)[:3]}"],
        },
        "trend_filter": {
            "status": "PARTIAL" if trend_partial else "UNKNOWN",
            "evidence": [f"phase51_robustness_audit_report.json strategies={list(robust_metrics)[:3]}"],
        },
        "theme_score_rotation": {
            "status": "FAILED" if theme_rotation_verdict == "THEME_BASKET_ALPHA_ONLY" or score_redefinition_verdict == "STATIC_THEME_BASKET_REMAINS_BEST" else "UNKNOWN",
            "evidence": [
                f"phase3_theme_rotation_report.json final_verdict={theme_rotation_verdict}",
                f"phase3_1_theme_score_redefinition_report.json final_verdict={score_redefinition_verdict}",
            ],
        },
        "nonlinear_theme_score": {
            "status": "FAILED" if score_kill_verdict in {"STATIC_THEME_BASKET_STILL_DOMINATES", "SCORE_ONLY_WEAK_INFORMATION_VALUE"} else "UNKNOWN",
            "evidence": [f"phase3_2_theme_score_kill_test_report.json final_verdict={score_kill_verdict}"],
        },
        "llm_scoring": {
            "status": "WEAK_INFORMATION_VALUE" if score_kill_verdict == "SCORE_ONLY_WEAK_INFORMATION_VALUE" else "UNKNOWN",
            "evidence": [f"phase3_2_theme_score_kill_test_report.json final_verdict={score_kill_verdict}"],
        },
        "event_gate": {
            "status": "UNKNOWN",
            "evidence": ["No dedicated surviving positive evidence in Phase 2-5 artifact set."],
        },
    }


def build_strategy_lineage(truth_map: dict[str, Any]) -> str:
    lines = [
        "# Strategy Lineage",
        "",
        "Original Agent System",
        "↓",
        "Ranking System",
        "↓",
        "Theme Discovery",
        "↓",
        "Static Theme Basket",
        "↓",
        "Risk Controlled Theme Engine",
        "",
        "## Retained",
        "- Static theme basket retained because theme exposure remained the confirmed source of alpha.",
        "- Risk-controlled theme engine retained because Phase 5 and 5.1 produced passing variants with improved drawdown / calmar tradeoffs.",
        "",
        "## Eliminated",
        "- Selection alpha overlay eliminated because Phase 2.1 / 2.2 did not confirm within-theme stock-picking edge.",
        "- Theme score rotation eliminated as primary engine because Phase 3 and 3.1 failed to beat static Emerging Tech or Emerging Tech + Energy.",
        "- Nonlinear theme score transforms eliminated as deployable engine because Phase 3.2 only found weak information value, not OOS dominance.",
        "",
        "## Still Unverified",
        "- Event gate remains unverified as an independent source of durable edge.",
        "- LLM scoring remains weak information value rather than a confirmed production edge.",
        "",
        "## Truth Map Snapshot",
    ]
    for module, info in truth_map.items():
        lines.append(f"- `{module}`: `{info['status']}`")
    return "\n".join(lines) + "\n"


def build_hypothesis_registry() -> list[dict[str, str]]:
    today = datetime.now(timezone.utc).date().isoformat()
    return [
        {
            "hypothesis": "Theme score predicts future performance",
            "status": "FAILED",
            "date_created": today,
            "date_resolved": today,
            "evidence": "phase3_1_theme_score_redefinition_report.json; phase3_2_theme_score_kill_test_report.json",
        },
        {
            "hypothesis": "Static theme exposure generates alpha",
            "status": "SUPPORTED",
            "date_created": today,
            "date_resolved": today,
            "evidence": "phase3_theme_rotation_report.json final_verdict=THEME_BASKET_ALPHA_ONLY",
        },
        {
            "hypothesis": "Vol targeting improves Calmar",
            "status": "SUPPORTED",
            "date_created": today,
            "date_resolved": today,
            "evidence": "phase5_risk_controlled_theme_basket_report.json; phase51_robustness_audit_report.json",
        },
        {
            "hypothesis": "Drawdown control improves deployability",
            "status": "SUPPORTED",
            "date_created": today,
            "date_resolved": today,
            "evidence": "phase5_risk_controlled_theme_basket_report.json passing variants",
        },
        {
            "hypothesis": "Selection alpha exists inside the theme basket",
            "status": "FAILED",
            "date_created": today,
            "date_resolved": today,
            "evidence": "phase2_2_selection_edge_reconstruction_report.json",
        },
        {
            "hypothesis": "Nonlinear theme score transforms are deployable",
            "status": "FAILED",
            "date_created": today,
            "date_resolved": today,
            "evidence": "phase3_2_theme_score_kill_test_report.json final_verdict=SCORE_ONLY_WEAK_INFORMATION_VALUE",
        },
    ]


def classify_regimes_from_benchmark(
    daily_rows: list[dict[str, Any]],
    *,
    up_threshold: float = 0.01,
    down_threshold: float = -0.01,
) -> list[dict[str, Any]]:
    classified: list[dict[str, Any]] = []
    prev = None
    for row in daily_rows:
        cur = _safe_float(row.get("benchmark"))
        enriched = dict(row)
        if prev is None or cur is None or prev == 0:
            enriched["regime"] = "Sideways"
        else:
            ret = cur / prev - 1.0
            if ret >= up_threshold:
                enriched["regime"] = "Bull"
            elif ret <= down_threshold:
                enriched["regime"] = "Bear"
            else:
                enriched["regime"] = "Sideways"
        classified.append(enriched)
        prev = cur if cur is not None else prev
    return classified


def compute_regression_attribution(strategy_returns: list[float], benchmark_returns: list[float]) -> dict[str, float | None]:
    usable = [(s, b) for s, b in zip(strategy_returns, benchmark_returns) if s is not None and b is not None]
    if len(usable) < 2:
        return {"beta": None, "alpha": None, "r_squared": None}
    ys = [float(s) for s, _ in usable]
    xs = [float(b) for _, b in usable]
    mx = statistics.mean(xs)
    my = statistics.mean(ys)
    varx = sum((x - mx) ** 2 for x in xs)
    if varx == 0:
        return {"beta": None, "alpha": None, "r_squared": None}
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    beta = cov / varx
    alpha = my - beta * mx
    return {
        "beta": round(beta, 6),
        "alpha": round(alpha, 6),
        "r_squared": _r_squared(xs, ys),
    }


def run_theme_dependency_study(base_rows: list[dict[str, Any]], *, remove_themes: list[str]) -> list[dict[str, Any]]:
    grouped: dict[str, list[float]] = defaultdict(list)
    for row in base_rows:
        grouped[str(row["date"])].append(float(row["ret"]))
    baseline_returns = [statistics.mean(values) for _day, values in sorted(grouped.items()) if values]
    baseline_metrics = _quick_return_metrics(baseline_returns)
    out: list[dict[str, Any]] = []
    for theme in remove_themes:
        sub_grouped: dict[str, list[float]] = defaultdict(list)
        for row in base_rows:
            if str(row["theme"]) == theme:
                continue
            sub_grouped[str(row["date"])].append(float(row["ret"]))
        sub_returns = [statistics.mean(values) for _day, values in sorted(sub_grouped.items()) if values]
        sub_metrics = _quick_return_metrics(sub_returns)
        return_loss = None
        if baseline_metrics["annual_return"] is not None and sub_metrics["annual_return"] is not None:
            return_loss = round(float(baseline_metrics["annual_return"]) - float(sub_metrics["annual_return"]), 6)
        dd_change = None
        if baseline_metrics["max_dd"] is not None and sub_metrics["max_dd"] is not None:
            dd_change = round(float(sub_metrics["max_dd"]) - float(baseline_metrics["max_dd"]), 6)
        out.append(
            {
                "removed_theme": theme,
                "baseline_annual_return": baseline_metrics["annual_return"],
                "new_annual_return": sub_metrics["annual_return"],
                "return_loss": return_loss,
                "baseline_max_dd": baseline_metrics["max_dd"],
                "new_max_dd": sub_metrics["max_dd"],
                "dd_change": dd_change,
            }
        )
    return out


def run_fake_theme_control(
    *,
    real_theme_names: list[str],
    fake_theme_names: list[str],
    theme_return_map: dict[str, list[float]],
) -> dict[str, Any]:
    real_returns = [ret for name in real_theme_names for ret in theme_return_map.get(name, [])]
    fake_returns = [ret for name in fake_theme_names for ret in theme_return_map.get(name, [])]
    real_mean = _mean(real_returns)
    fake_mean = _mean(fake_returns)
    return {
        "real_theme_basket": {
            "mean_return": real_mean,
            "median_return": _median(real_returns),
            "annual_return": _annualized_from_daily(real_returns),
        },
        "fake_theme_basket": {
            "mean_return": fake_mean,
            "median_return": _median(fake_returns),
            "annual_return": _annualized_from_daily(fake_returns),
        },
        "mean_return_gap": round(float(real_mean) - float(fake_mean), 6) if real_mean is not None and fake_mean is not None else None,
    }


def build_phase6_final_verdict(
    *,
    truth_map: dict[str, Any],
    regime_summary: dict[str, dict[str, float | None]],
    qqq_attribution: dict[str, float | None],
    theme_dependency: list[dict[str, Any]],
    live_deployability: dict[str, Any],
) -> dict[str, Any]:
    theme_confirmed = (truth_map.get("theme_basket") or {}).get("status") == "CONFIRMED"
    if not theme_confirmed:
        return {"final_verdict": "NO_DEPLOYABLE_EDGE_FOUND"}
    max_return_loss = max((_safe_float(row.get("return_loss")) or 0.0) for row in theme_dependency) if theme_dependency else 0.0
    bear_return = _safe_float((regime_summary.get("Bear") or {}).get("annual_return")) or 0.0
    beta = _safe_float(qqq_attribution.get("beta")) or 0.0
    r2 = _safe_float(qqq_attribution.get("r_squared")) or 0.0
    shadow_ready = bool(live_deployability.get("shadow_ready"))
    constraint_pass = _safe_float(live_deployability.get("constraint_pass_rate")) or 0.0
    if max_return_loss > 0.5 and bear_return < 0 and beta > 1.1 and r2 > 0.6:
        return {"final_verdict": "THEME_ENGINE_IS_AI_BULL_MARKET_DEPENDENT"}
    if bear_return < -0.15:
        return {"final_verdict": "THEME_ENGINE_REQUIRES_REGIME_WORK"}
    if shadow_ready and constraint_pass >= 0.8 and bear_return >= 0:
        return {"final_verdict": "THEME_ENGINE_READY_FOR_SHADOW"}
    if constraint_pass >= 0.7 and beta < 1.25:
        return {"final_verdict": "THEME_ENGINE_DEPLOYABLE_WITH_CONSTRAINTS"}
    return {"final_verdict": "THEME_ENGINE_REQUIRES_REGIME_WORK"}


def _load_best_variant() -> dict[str, Any]:
    report = json.loads((ROOT / "phase51_robustness_audit_report.json").read_text())
    metrics = report["full_period_metrics"]
    best_name = max(metrics, key=lambda name: float(metrics[name].get("calmar", 0.0)))
    for variant in p51.PASSING_VARIANTS:
        if variant["name"] == best_name:
            return variant
    return p51.PASSING_VARIANTS[0]


def _fetch_ohlcv_series(
    tickers: list[str],
    start: date,
    end: date,
) -> dict[str, dict[str, dict[date, float]]]:
    try:
        import yfinance as yf  # type: ignore[import-untyped]
    except ImportError as exc:
        raise RuntimeError("yfinance required for Phase 6 live-style audit") from exc

    warmup = start - p51.timedelta(days=120)
    all_tickers = list(dict.fromkeys(tickers))
    data = yf.download(
        all_tickers,
        start=warmup.isoformat(),
        end=(end + p51.timedelta(days=1)).isoformat(),
        auto_adjust=True,
        progress=False,
    )
    out: dict[str, dict[str, dict[date, float]]] = {}
    for field in ["Open", "High", "Low", "Close", "Volume"]:
        table = data[field] if field in data.columns else None
        for ticker in all_tickers:
            if ticker not in out:
                out[ticker] = {"Open": {}, "High": {}, "Low": {}, "Close": {}, "Volume": {}}
            if table is None:
                continue
            if hasattr(table, "columns") and ticker in table.columns:
                series = table[ticker].dropna()
            elif len(all_tickers) == 1 and not hasattr(table, "columns"):
                series = table.dropna()
            else:
                continue
            out[ticker][field] = {d.date(): float(v) for d, v in series.items() if v == v}
    return out


def _nav_to_daily_returns(nav_curve: list[tuple[date, float]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    prev = None
    for d, nav in nav_curve:
        if prev is None or prev == 0:
            ret = 0.0
        else:
            ret = nav / prev - 1.0
        rows.append({"date": d.isoformat(), "return": round(ret, 6), "nav": round(nav, 4)})
        prev = nav
    return rows


def _benchmark_return_rows(price_data: dict[str, dict[date, float]], trading_dates: list[date], ticker: str = "QQQ") -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    series = price_data.get(ticker, {})
    prev = None
    for d in trading_dates:
        price = series.get(d)
        if price is None:
            continue
        ret = 0.0 if prev is None or prev == 0 else price / prev - 1.0
        rows.append({"date": d.isoformat(), "benchmark": price, "return": round(ret, 6)})
        prev = price
    return rows


def _simulate_variant_for_basket(
    variant: dict[str, Any],
    basket_name: str,
    basket_tickers: list[str],
    price_data: dict[str, dict[date, float]],
    trading_dates: list[date],
) -> tuple[list[tuple[date, float]], list[dict[str, Any]], list[dict[str, Any]]]:
    basket_index = p5.build_basket_index(basket_tickers, price_data, trading_dates)
    engine = p5.ExposureEngine(variant["name"], variant["rules"])
    nav_curve, trades, exposure_log = p5.simulate_risk_controlled(
        basket_name=basket_name,
        tickers=basket_tickers,
        engine=engine,
        price_data=price_data,
        trading_dates=trading_dates,
        basket_index=basket_index,
        tc_bps=p51.PRIMARY_TC,
        slip_bps=p51.PRIMARY_SLIP,
        rebalance_freq=variant["freq"],
        initial_cash=p51.INITIAL_CASH,
    )
    return nav_curve, trades, exposure_log


def _write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _build_regime_performance(strategy_rows: list[dict[str, Any]], benchmark_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    bench_map = {row["date"]: row for row in benchmark_rows}
    daily = []
    for row in strategy_rows:
        date_key = row["date"]
        if date_key not in bench_map:
            continue
        daily.append({"date": date_key, "benchmark": bench_map[date_key]["benchmark"], "strategy_return": row["return"]})
    classified = classify_regimes_from_benchmark(daily, up_threshold=0.01, down_threshold=-0.01)
    grouped: dict[str, list[float]] = defaultdict(list)
    for row in classified:
        grouped[str(row["regime"])].append(float(row["strategy_return"]))
    out = []
    for regime in ["Bull", "Bear", "Sideways"]:
        returns = grouped.get(regime, [])
        metrics = _quick_return_metrics(returns)
        out.append({
            "regime": regime,
            "annual_return": metrics["annual_return"],
            "max_dd": metrics["max_dd"],
            "calmar": metrics["calmar"],
            "sample_size": len(returns),
        })
    return out


def _build_theme_dependency_records(
    variant: dict[str, Any],
    price_data: dict[str, dict[date, float]],
    trading_dates: list[date],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, list[float]], list[dict[str, Any]]]:
    theme_returns_for_fake: dict[str, list[float]] = {}
    single_theme_rows: list[dict[str, Any]] = []
    base_theme_rows: list[dict[str, Any]] = []
    all_real_tickers = list(dict.fromkeys([ticker for tickers in REAL_THEME_GROUPS.values() for ticker in tickers]))
    base_nav, _trades, _exp = _simulate_variant_for_basket(variant, "real_theme_union", all_real_tickers, price_data, trading_dates)
    base_metrics = _quick_return_metrics([row["return"] for row in _nav_to_daily_returns(base_nav)][1:])
    removal_rows: list[dict[str, Any]] = []
    for theme_name, tickers in REAL_THEME_GROUPS.items():
        nav, _trades, _exp = _simulate_variant_for_basket(variant, theme_name, tickers, price_data, trading_dates)
        daily_rows = _nav_to_daily_returns(nav)[1:]
        returns = [float(row["return"]) for row in daily_rows]
        theme_returns_for_fake[theme_name] = returns
        single_metrics = _quick_return_metrics(returns)
        single_theme_rows.append({
            "theme": theme_name,
            "annual_return": single_metrics["annual_return"],
            "max_dd": single_metrics["max_dd"],
            "calmar": single_metrics["calmar"],
            "mean_return": single_metrics["mean_return"],
        })
    for d_index in range(1, len(trading_dates)):
        d = trading_dates[d_index].isoformat()
        for theme_name, returns in theme_returns_for_fake.items():
            if d_index - 1 < len(returns):
                base_theme_rows.append({"date": d, "theme": theme_name, "ret": returns[d_index - 1]})
    removal_rows = run_theme_dependency_study(base_theme_rows, remove_themes=list(REAL_THEME_GROUPS.keys()))
    for theme_name, tickers in FAKE_THEME_GROUPS.items():
        nav, _trades, _exp = _simulate_variant_for_basket(variant, theme_name, tickers, price_data, trading_dates)
        theme_returns_for_fake[theme_name] = [float(row["return"]) for row in _nav_to_daily_returns(nav)][1:]
    return removal_rows, single_theme_rows, theme_returns_for_fake, base_theme_rows


def _build_live_deployability_audit(
    variant: dict[str, Any],
    price_data: dict[str, dict[date, float]],
    ohlcv_data: dict[str, dict[str, dict[date, float]]],
    trading_dates: list[date],
) -> dict[str, Any]:
    basket_key = variant["basket"]
    basket_tickers = [t for t in p5.BASKET_DEFINITIONS[basket_key] if price_data.get(t)]
    nav_curve, trades, exposure_log = _simulate_variant_for_basket(variant, basket_key, basket_tickers, price_data, trading_dates)
    trailing_days = {"30d": 30, "60d": 60, "90d": 90}
    shadow_files = {"30d": SHADOW_30, "60d": SHADOW_60, "90d": SHADOW_90}
    for label, days in trailing_days.items():
        rows = []
        last_logs = exposure_log[-days:]
        for entry in last_logs:
            exposure = float(entry.get("exposure", 0.0))
            weights = {ticker: round(exposure / len(basket_tickers), 6) for ticker in basket_tickers} if basket_tickers else {}
            rows.append({
                "date": entry["date"],
                "positions": "|".join(basket_tickers),
                "weights": json.dumps(weights, sort_keys=True),
                "risk_state": entry.get("reason"),
                "exposure": exposure,
            })
        _write_csv(shadow_files[label], rows, ["date", "positions", "weights", "risk_state", "exposure"])

    liquidity_checks = []
    spread_checks = []
    size_checks = []
    open_returns = []
    vwap_returns = []
    qqq_open = ohlcv_data.get("QQQ", {}).get("Open", {})
    for ticker in basket_tickers:
        vols = list(ohlcv_data.get(ticker, {}).get("Volume", {}).values())
        closes = ohlcv_data.get(ticker, {}).get("Close", {}).values()
        opens = ohlcv_data.get(ticker, {}).get("Open", {})
        highs = ohlcv_data.get(ticker, {}).get("High", {})
        lows = ohlcv_data.get(ticker, {}).get("Low", {})
        liquidity_checks.append(1.0 if vols and statistics.mean(vols[-60:]) >= 1_000_000 else 0.0)
        spreads = []
        for d in trading_dates[-60:]:
            high = highs.get(d)
            low = lows.get(d)
            close = ohlcv_data.get(ticker, {}).get("Close", {}).get(d)
            if high and low and close:
                spreads.append((high - low) / close)
        spread_checks.append(1.0 if spreads and statistics.mean(spreads) <= 0.04 else 0.0)
        size_checks.append(1.0 if basket_tickers and (1.0 / len(basket_tickers)) <= 0.25 else 0.0)
        dates = sorted(opens)
        for idx in range(len(dates) - 1):
            d0 = dates[idx]
            d1 = dates[idx + 1]
            c0 = ohlcv_data[ticker]["Close"].get(d0)
            o1 = opens.get(d1)
            h1 = highs.get(d1)
            l1 = lows.get(d1)
            c1 = ohlcv_data[ticker]["Close"].get(d1)
            if c0 and o1:
                open_returns.append(o1 / c0 - 1.0)
            if c0 and h1 and l1 and c1:
                vwap_proxy = (h1 + l1 + c1) / 3.0
                vwap_returns.append(vwap_proxy / c0 - 1.0)
    constraint_pass_rate = _mean(liquidity_checks + spread_checks + size_checks) or 0.0
    return {
        "strategy_name": variant["name"],
        "basket": basket_key,
        "n_trades": len(trades),
        "shadow_ready": len(exposure_log) >= 90,
        "constraint_pass_rate": constraint_pass_rate,
        "minimum_liquidity_pass_rate": _mean(liquidity_checks),
        "spread_pass_rate": _mean(spread_checks),
        "position_size_pass_rate": _mean(size_checks),
        "next_day_open_mean_return": _mean(open_returns),
        "next_day_vwap_mean_return": _mean(vwap_returns),
        "shadow_files": {
            "30d": str(SHADOW_30),
            "60d": str(SHADOW_60),
            "90d": str(SHADOW_90),
        },
        "exposure_tail": exposure_log[-5:],
    }


def _copy_outputs(src: Path, dst: Path) -> None:
    shutil.copyfile(src, dst)


def run_phase6() -> dict[str, Any]:
    artifacts = load_artifacts()
    truth_map = build_system_truth_map(artifacts)
    OUT_TRUTH_MAP.write_text(json.dumps(truth_map, indent=2) + "\n")
    _copy_outputs(OUT_TRUTH_MAP, GENERIC_TRUTH_MAP)

    lineage = build_strategy_lineage(truth_map)
    OUT_LINEAGE.write_text(lineage)
    _copy_outputs(OUT_LINEAGE, GENERIC_LINEAGE)

    hypothesis_rows = build_hypothesis_registry()
    _write_csv(OUT_HYPOTHESES, hypothesis_rows, ["hypothesis", "status", "date_created", "date_resolved", "evidence"])
    _copy_outputs(OUT_HYPOTHESES, GENERIC_HYPOTHESES)

    variant = _load_best_variant()
    all_tickers = list(dict.fromkeys(
        p5.ALL_UNIVERSE
        + p5.POWER_GRID_TICKERS
        + [ticker for tickers in REAL_THEME_GROUPS.values() for ticker in tickers]
        + [ticker for tickers in FAKE_THEME_GROUPS.values() for ticker in tickers]
        + p5.BENCHMARK_TICKERS
    ))
    price_data = p5.fetch_price_series(all_tickers, p5.START_DATE, p5.END_DATE)
    trading_dates = p5.get_trading_dates(price_data)
    nav_curve, trades, exposure_log = _simulate_variant_for_basket(
        variant,
        variant["basket"],
        [t for t in p5.BASKET_DEFINITIONS[variant["basket"]] if price_data.get(t)],
        price_data,
        trading_dates,
    )
    strategy_rows = _nav_to_daily_returns(nav_curve)[1:]
    benchmark_rows = _benchmark_return_rows(price_data, trading_dates, ticker="QQQ")[1:]

    regime_rows = _build_regime_performance(strategy_rows, benchmark_rows)
    _write_csv(OUT_REGIME, regime_rows, ["regime", "annual_return", "max_dd", "calmar", "sample_size"])
    regime_summary = {row["regime"]: row for row in regime_rows}

    strategy_returns = [float(row["return"]) for row in strategy_rows]
    qqq_returns = [float(row["return"]) for row in benchmark_rows[: len(strategy_returns)]]
    qqq_attribution = compute_regression_attribution(strategy_returns, qqq_returns)

    removal_rows, single_theme_rows, theme_return_map, _base_theme_rows = _build_theme_dependency_records(variant, price_data, trading_dates)
    _write_csv(OUT_THEME_DEP, removal_rows, ["removed_theme", "baseline_annual_return", "new_annual_return", "return_loss", "baseline_max_dd", "new_max_dd", "dd_change"])
    _write_csv(OUT_SINGLE_THEME, single_theme_rows, ["theme", "annual_return", "max_dd", "calmar", "mean_return"])

    fake_control = run_fake_theme_control(
        real_theme_names=list(REAL_THEME_GROUPS.keys()),
        fake_theme_names=list(FAKE_THEME_GROUPS.keys()),
        theme_return_map=theme_return_map,
    )
    fake_rows = []
    for basket_name in ["real_theme_basket", "fake_theme_basket"]:
        metrics = fake_control[basket_name]
        fake_rows.append({
            "basket": basket_name,
            "mean_return": metrics.get("mean_return"),
            "median_return": metrics.get("median_return"),
            "annual_return": metrics.get("annual_return"),
        })
    fake_rows.append({
        "basket": "gap",
        "mean_return": fake_control.get("mean_return_gap"),
        "median_return": None,
        "annual_return": None,
    })
    _write_csv(OUT_FAKE_THEME, fake_rows, ["basket", "mean_return", "median_return", "annual_return"])

    ohlcv_data = _fetch_ohlcv_series([t for t in all_tickers if t in price_data], p5.START_DATE, p5.END_DATE)
    live_audit = _build_live_deployability_audit(variant, price_data, ohlcv_data, trading_dates)
    live_audit["qqq_attribution"] = qqq_attribution
    live_audit["regime_summary"] = regime_summary
    OUT_LIVE.write_text(json.dumps(live_audit, indent=2) + "\n")

    verdict = build_phase6_final_verdict(
        truth_map=truth_map,
        regime_summary=regime_summary,
        qqq_attribution=qqq_attribution,
        theme_dependency=removal_rows,
        live_deployability=live_audit,
    )
    final_lines = [
        "# Phase 6 Final Verdict",
        "",
        f"- Final verdict: `{verdict['final_verdict']}`",
        f"- Base engine: `{variant['name']}` on `{variant['basket']}`",
        f"- QQQ beta: `{qqq_attribution.get('beta')}`",
        f"- QQQ r_squared: `{qqq_attribution.get('r_squared')}`",
        f"- Shadow ready: `{live_audit.get('shadow_ready')}`",
        f"- Constraint pass rate: `{live_audit.get('constraint_pass_rate')}`",
        "",
        "## Interpretation",
        "- This verdict is based on the surviving Phase 5 risk-controlled theme basket, not on failed score-rotation systems.",
        "- Theme dependency and bear-regime behavior are the key remaining uncertainty drivers.",
    ]
    OUT_FINAL.write_text("\n".join(final_lines) + "\n")

    payload = {
        "truth_map": truth_map,
        "regime_summary": regime_summary,
        "qqq_attribution": qqq_attribution,
        "theme_dependency": removal_rows,
        "single_theme": single_theme_rows,
        "fake_theme_control": fake_control,
        "live_deployability": live_audit,
        "final_verdict": verdict["final_verdict"],
        "best_variant": variant["name"],
    }
    return payload


def main() -> int:
    payload = run_phase6()
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
