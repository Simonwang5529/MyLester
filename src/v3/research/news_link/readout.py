"""预注册判决读数(docs/research/news_link_propagation_preregistration.md)。

实现 §2.3 主检验(Fama-MacBeth + Newey-West)、§2.4 三值判决、§4 负控制。
所有阈值以预注册文档为唯一权威,此处常量只是誊写;读数前固定的实现常量:
MIN_ROWS_PER_SESSION=30(6 个回归子的横截面稳定下限,10×regressors 惯例)。
"""
from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

import numpy as np

# —— 预注册誊写常量(§1/§2.2/§2.4) ——
PRICE_MIN = 3.0
DV60_MIN = 1_000_000.0
QUIET_CLUSTERS_MAX = 4
QUIET_SENT_MAX = 0.35
POWER_MIN_ROWS = 5000
POWER_MIN_SESSIONS = 100
SPREAD_FLOOR = {"resid_5d": 0.0020, "resid_20d": 0.0040}
NW_LAG = {"resid_5d": 5, "resid_20d": 20}
T_MIN = 2.0
# —— 读数前固定的实现常量 ——
MIN_ROWS_PER_SESSION = 30


def qualify_universe(row: dict[str, Any]) -> bool:
    return (
        (row.get("price") or 0) >= PRICE_MIN
        and (row.get("dv60") or 0) >= DV60_MIN
        and row.get("mom_12_1") is not None
        and row.get("r0") is not None
    )


def is_quiet(row: dict[str, Any]) -> bool:
    sent = row.get("own_sentiment")
    return (row.get("cluster_count") or 0) <= QUIET_CLUSTERS_MAX and (
        sent is None or abs(sent) < QUIET_SENT_MAX
    )


def qualify_main(row: dict[str, Any], y_key: str) -> bool:
    return (
        qualify_universe(row)
        and row.get(y_key) is not None
        and (row.get("inbound_edges") or 0) >= 1
        and (row.get("inbound_weight_sum") or 0) > 0
        and is_quiet(row)
    )


def features_main(row: dict[str, Any]) -> list[float]:
    """§2.3 设计矩阵(截距在回归函数里加)。own_sentiment None→0(无打分文章=安静)。"""
    return [
        row["inbound_signal"] / row["inbound_weight_sum"],
        row["r0"],
        float(row.get("own_sentiment") or 0.0),
        math.log1p(float(row.get("own_article_mass") or 0.0)),
        row["mom_12_1"],
        math.log(row["dv60"]),
    ]


def newey_west_se(series: np.ndarray, lag: int) -> float:
    """FM 系数时序均值的 NW(HAC)标准误。"""
    x = np.asarray(series, dtype=float)
    n = len(x)
    e = x - x.mean()
    gamma0 = float(e @ e) / n
    var = gamma0
    for k in range(1, min(lag, n - 1) + 1):
        gk = float(e[k:] @ e[:-k]) / n
        var += 2.0 * (1.0 - k / (lag + 1)) * gk
    return math.sqrt(max(var, 0.0) / n)


def fm_regression(
    rows: list[dict[str, Any]], *, y_key: str, feature_fn, coef_index: int
) -> dict[str, Any]:
    """按时段截面 OLS→目标系数时序→FM 均值 + NW t。"""
    by_session: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_session[r["session"]].append(r)
    betas: list[float] = []
    sessions: list[str] = []
    used_rows = 0
    for session in sorted(by_session):
        srows = by_session[session]
        if len(srows) < MIN_ROWS_PER_SESSION:
            continue
        X = np.array([[1.0, *feature_fn(r)] for r in srows])
        y = np.array([float(r[y_key]) for r in srows])
        coef, *_ = np.linalg.lstsq(X, y, rcond=None)
        betas.append(float(coef[1 + coef_index]))
        sessions.append(session)
        used_rows += len(srows)
    if not betas:
        return {"beta": None, "t": None, "n_sessions": 0, "n_rows": 0,
                "sessions": [], "betas": []}
    arr = np.array(betas)
    se = newey_west_se(arr, NW_LAG[y_key])
    return {
        "beta": float(arr.mean()),
        "t": float(arr.mean() / se) if se > 0 else None,
        "n_sessions": len(betas),
        "n_rows": used_rows,
        "sessions": sessions,
        "betas": betas,
    }


def nonoverlap_confirm(result: dict[str, Any], *, y_key: str) -> float | None:
    """非重叠确认(§2.3):每 horizon 个时段抽 1 个,FM 均值的符号。"""
    step = NW_LAG[y_key]
    sub = result["betas"][::step]
    return float(np.mean(sub)) if sub else None


def quintile_spread(
    rows: list[dict[str, Any]], *, y_key: str, signal_fn
) -> float | None:
    """按时段五分位,Q5−Q1 的 y 均值差,跨时段平均。"""
    by_session: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_session[r["session"]].append(r)
    spreads = []
    for srows in by_session.values():
        if len(srows) < MIN_ROWS_PER_SESSION:
            continue
        pairs = sorted((signal_fn(r), float(r[y_key])) for r in srows)
        k = len(pairs) // 5
        if k == 0:
            continue
        q1 = np.mean([y for _, y in pairs[:k]])
        q5 = np.mean([y for _, y in pairs[-k:]])
        spreads.append(q5 - q1)
    return float(np.mean(spreads)) if spreads else None


def placebo_permutation(
    rows: list[dict[str, Any]], *, y_key: str, seeds: tuple[int, ...] = (1, 2, 3)
) -> list[float]:
    """Amendment 1 管线完整性闸:时段内置换主臂信号后重算 FM t。

    置换 (inbound_signal, inbound_weight_sum) 对,其余控制不动;
    统计机器无 bug 时每个 seed 的 |t| 都应 <2。"""
    by_session: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_session[r["session"]].append(r)
    ts: list[float] = []
    for seed in seeds:
        rng = np.random.default_rng(seed)
        permuted: list[dict[str, Any]] = []
        for srows in by_session.values():
            pairs = [(r["inbound_signal"], r["inbound_weight_sum"]) for r in srows]
            idx = rng.permutation(len(pairs))
            for r, j in zip(srows, idx):
                permuted.append(
                    {**r, "inbound_signal": pairs[j][0],
                     "inbound_weight_sum": pairs[j][1]}
                )
        fm = fm_regression(permuted, y_key=y_key, feature_fn=features_main,
                           coef_index=0)
        if fm["t"] is not None:
            ts.append(fm["t"])
    return ts


def verdict_main(
    fm: dict[str, Any], spread: float | None, nonoverlap_mean: float | None, *, y_key: str
) -> str:
    """§2.4 三值判决,对称功效闸。"""
    if fm["n_rows"] < POWER_MIN_ROWS or fm["n_sessions"] < POWER_MIN_SESSIONS:
        return "INSUFFICIENT_POWER"
    beta, t = fm["beta"], fm["t"]
    if beta is None or t is None:
        return "INSUFFICIENT_POWER"
    if beta > 0 and t >= T_MIN:
        if nonoverlap_mean is not None and nonoverlap_mean <= 0:
            return "INCONCLUSIVE_NONOVERLAP_DISAGREES"
        if spread is not None and spread >= SPREAD_FLOOR[y_key]:
            return "EFFECTIVE"
        return "INEFFECTIVE"  # 统计显著但经济量不足,null 按§2.4成立
    return "INEFFECTIVE"
