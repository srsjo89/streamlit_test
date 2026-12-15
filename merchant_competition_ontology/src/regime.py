"""상권 × 업종 국면 판정 결정 트리 (설계서 v1.1 §3.6).

판정 순서: G0 INSUFFICIENT_DATA → G1 OVER_COMPETITION → G2 EMERGING_UNDER_SUPPLIED
→ G3 AGGLOMERATION_SYNERGY → G4 SATURATED_STAGNANT → G5 TRANSITIONAL.
처음 만족하는 국면 하나만 채택하므로 모든 입력은 정확히 하나의 국면을 가진다.
"""
from __future__ import annotations

import json
import math
from typing import Any, Mapping

import pandas as pd

from . import config as C

INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
OVER_COMPETITION = "OVER_COMPETITION"
EMERGING = "EMERGING_UNDER_SUPPLIED"
AGGLOMERATION = "AGGLOMERATION_SYNERGY"
SATURATED = "SATURATED_STAGNANT"
TRANSITIONAL = "TRANSITIONAL"

DECISION_ORDER = [OVER_COMPETITION, EMERGING, AGGLOMERATION, SATURATED]
ALL_REGIMES = [INSUFFICIENT_DATA, *DECISION_ORDER, TRANSITIONAL]

REQUIRED_INPUTS = [
    "net_store_growth_12m",
    "density_pctl",
    "ss_excess",
    "demand_excess",
    "closure_excess",
    "ticket_excess",
    "floating_pop_growth_yoy",
]


def _num(x: Any) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return math.nan
    return v


def _cond(name: str, value: Any, op: str, threshold: float, scale_key: str) -> dict:
    """단일 조건 평가. NaN 값은 항상 불충족으로 본다."""
    v = _num(value)
    if math.isnan(v):
        ok = False
    elif op == ">":
        ok = v > threshold
    elif op == ">=":
        ok = v >= threshold
    elif op == "<":
        ok = v < threshold
    elif op == "<=":
        ok = v <= threshold
    else:  # pragma: no cover - 설계 외 연산자
        raise ValueError(op)
    if scale_key is None or math.isnan(v):
        margin = None  # 이산 지표(점포 순증감)는 margin 산출에서 제외
    else:
        margin = abs(v - threshold) / C.MARGIN_SCALE[scale_key]
    return {
        "name": name,
        "value": None if math.isnan(v) else round(v, 4),
        "op": op,
        "threshold": threshold,
        "ok": bool(ok),
        "margin": None if margin is None else round(margin, 4),
    }


def _margins(conds: list[dict]) -> list[float]:
    return [c["margin"] for c in conds if c["margin"] is not None]


def _any_group(name: str, conds: list[dict]) -> dict:
    """OR 조건 묶음. margin은 충족된 대안 중 최대값."""
    ok_conds = [c for c in conds if c["ok"]]
    if not ok_conds:
        margin = 0.0
    elif any(c["margin"] is None for c in ok_conds):
        margin = None  # 이산 대안으로 충족되면 묶음 전체를 margin 산출에서 제외
    else:
        margin = max(c["margin"] for c in ok_conds)
    return {
        "name": name,
        "op": "ANY",
        "ok": bool(ok_conds),
        "margin": margin,
        "alternatives": conds,
    }


def evaluate_conditions(m: Mapping[str, Any]) -> dict[str, dict]:
    """G1~G4 각 국면의 조건을 모두 평가한다 (판정 순서와 무관).

    반환: {regime: {"match": bool, "units": [조건...], "support": [...], "margin": float}}
    `units`는 nearest_regime 산출 시 충족 비율을 세는 단위다.
    """
    net = m.get("net_store_growth_12m")
    pctl = m.get("density_pctl")
    ss = m.get("ss_excess")
    demand = m.get("demand_excess")
    closure = m.get("closure_excess")
    ticket = m.get("ticket_excess")
    pop = m.get("floating_pop_growth_yoy")

    out: dict[str, dict] = {}

    # G1 OVER_COMPETITION: 핵심 조건 + 보조 신호 2개 이상
    core = [
        _any_group(
            "entry_or_high_density",
            [
                _cond("net_store_growth_12m", net, ">", 0.0, None),
                _cond("density_pctl", pctl, ">=", C.DENSITY_HIGH_PCTL, "pctl"),
            ],
        ),
        _cond("ss_excess", ss, "<=", C.SS_DECLINE_TH, "pct"),
    ]
    support = [
        _cond("demand_excess", demand, "<=", 0.0, "pct"),
        _cond("ticket_excess", ticket, "<", 0.0, "pct"),
        _cond("closure_excess", closure, ">=", C.CLOSURE_EXCESS_TH, "pct"),
    ]
    ok_support = sorted(_margins([c for c in support if c["ok"]]), reverse=True)
    core_ok = all(c["ok"] for c in core)
    g1_match = core_ok and len(ok_support) >= C.OVER_MIN_SUPPORT_SIGNALS
    g1_margin = 0.0
    if g1_match:
        # 핵심 조건 margin과, 충족된 보조 신호 중 상위 N개의 margin 중 최솟값
        g1_margin = min(_margins(core) + ok_support[: C.OVER_MIN_SUPPORT_SIGNALS])
    out[OVER_COMPETITION] = {
        "match": g1_match,
        "units": core,
        "support": support,
        "support_ok_count": len(ok_support),
        "margin": g1_margin,
    }

    # G2 EMERGING_UNDER_SUPPLIED
    g2 = [
        _cond("density_pctl", pctl, "<=", C.DENSITY_LOW_PCTL, "pctl"),
        _cond("demand_excess", demand, ">=", C.DEMAND_EMERGING_TH, "pct"),
        _cond("ss_excess", ss, ">=", C.SS_EMERGING_TH, "pct"),
    ]
    # G3 AGGLOMERATION_SYNERGY
    g3 = [
        _cond("net_store_growth_12m", net, ">", 0.0, None),
        _cond("ss_excess", ss, ">=", 0.0, "pct"),
        _cond("demand_excess", demand, ">", 0.0, "pct"),
        _cond("closure_excess", closure, "<=", 0.0, "pct"),
    ]
    # G4 SATURATED_STAGNANT
    g4 = [
        _cond("net_store_growth_12m", net, "<=", 0.0, None),
        _cond("ss_excess", ss, ">", C.SS_DECLINE_TH, "pct"),
        _cond("ss_excess", ss, "<", 0.0, "pct"),
        _any_group(
            "pop_or_demand_shrink",
            [
                _cond("floating_pop_growth_yoy", pop, "<=", 0.0, "pct"),
                _cond("demand_excess", demand, "<=", 0.0, "pct"),
            ],
        ),
    ]
    for regime, units in ((EMERGING, g2), (AGGLOMERATION, g3), (SATURATED, g4)):
        match = all(u["ok"] for u in units)
        out[regime] = {
            "match": match,
            "units": units,
            "margin": min(_margins(units)) if match else 0.0,
        }
    return out


def insufficiency_reasons(m: Mapping[str, Any], history_months: int) -> list[str]:
    """G0 판정 사유 목록 (빈 목록이면 데이터 충분)."""
    reasons = []
    active = _num(m.get("active_store_count"))
    same = _num(m.get("same_store_count"))
    if math.isnan(active) or active < C.MIN_STORES:
        reasons.append(f"active_store_count<{C.MIN_STORES}")
    if math.isnan(same) or same < C.MIN_SAME_STORES:
        reasons.append(f"same_store_count<{C.MIN_SAME_STORES}")
    if history_months < C.MIN_HISTORY_MONTHS:
        reasons.append(f"history_months<{C.MIN_HISTORY_MONTHS}")
    if math.isnan(_num(m.get("base_same_store_growth"))):
        reasons.append("baseline_unavailable")
    return reasons


def classify(m: Mapping[str, Any], history_months: int) -> dict:
    """하나의 AreaCategorySnapshot 입력 지표를 받아 국면을 판정한다."""
    reasons = insufficiency_reasons(m, history_months)
    if reasons:
        trace = {"decision": "G0", "insufficient": reasons}
        return {
            "market_regime": INSUFFICIENT_DATA,
            "regime_confidence": None,
            "nearest_regime": None,
            "regime_rule_trace": json.dumps(trace, ensure_ascii=False),
        }

    evals = evaluate_conditions(m)
    same = _num(m.get("same_store_count"))
    data_factor = min(1.0, same / C.CONFIDENCE_FULL_SAME_STORES)

    chosen = next((r for r in DECISION_ORDER if evals[r]["match"]), TRANSITIONAL)
    if chosen == TRANSITIONAL:
        fractions = {
            r: sum(u["ok"] for u in evals[r]["units"]) / len(evals[r]["units"])
            for r in DECISION_ORDER
        }
        best = max(fractions.values())
        nearest = next(r for r in DECISION_ORDER if fractions[r] == best)
        confidence = None
    else:
        fractions = None
        nearest = None
        confidence = round(data_factor * min(1.0, max(0.0, evals[chosen]["margin"])), 4)

    trace = {
        "decision": chosen,
        "data_factor": round(data_factor, 4),
        "evaluations": {
            r: {k: v for k, v in e.items() if k != "match"} | {"match": e["match"]}
            for r, e in evals.items()
        },
    }
    if fractions is not None:
        trace["nearest_fractions"] = {k: round(v, 4) for k, v in fractions.items()}
    return {
        "market_regime": chosen,
        "regime_confidence": confidence,
        "nearest_regime": nearest,
        "regime_rule_trace": json.dumps(trace, ensure_ascii=False),
    }


def classify_frame(df: pd.DataFrame) -> pd.DataFrame:
    """스냅샷 DataFrame 전체를 판정한다. `history_months` 컬럼이 필요하다."""
    results = [classify(row, int(row["history_months"])) for row in df.to_dict("records")]
    res = pd.DataFrame(results, index=df.index)
    out = df.copy()
    for col in res.columns:
        out[col] = res[col]
    return out


def add_regime_streak(df: pd.DataFrame, group_cols=("area_id", "category_id")) -> pd.DataFrame:
    """같은 국면이 연속된 기간 수(현재 포함)를 계산한다. 기간이 빠지면 연속이 끊긴다."""
    out = df.sort_values([*group_cols, "t"]).copy()
    g = out.groupby(list(group_cols), sort=False)
    changed = (
        (out["market_regime"] != g["market_regime"].shift(1))
        | (out["t"] - g["t"].shift(1) != 1)
    )
    run_id = changed.cumsum()
    out["regime_streak"] = out.groupby(run_id).cumcount() + 1
    return out
