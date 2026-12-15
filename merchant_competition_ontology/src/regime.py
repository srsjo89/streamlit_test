"""상권 × 업종 국면 판정 결정 트리 (설계서 v1.2 §3.7).

판정 순서: G0 INSUFFICIENT_DATA → G1 OVER_COMPETITION → G2 EMERGING_UNDER_SUPPLIED
→ G3 AGGLOMERATION_SYNERGY → G4 SATURATED_STAGNANT → G5 TRANSITIONAL.
처음 만족하는 국면 하나만 채택하므로 모든 입력은 정확히 하나의 국면을 가진다.

v1.2: 고객 지표(customer_base_excess, multi_homing_excess)를 관측했으면
  - G1 보조 신호를 5개로 늘리고 3개 이상을 요구한다 (미관측 시 a~c 중 2개)
  - G3 에 '고유 고객 기반 성장' 조건을 추가한다 (미관측 시 생략)
  - G4 의 OR 묶음에 '고유 고객 기반 정체' 대안을 추가한다
  - 미관측이면 신뢰도에 NO_CUSTOMER_CONFIDENCE_FACTOR 를 곱한다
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


def _num(x: Any) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return math.nan


def _cond(name: str, value: Any, op: str, threshold: float, scale_key: str | None) -> dict:
    """단일 조건 평가. NaN 값은 항상 불충족. scale_key=None 이면 margin 산출에서 제외(이산 지표)."""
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
    else:  # pragma: no cover
        raise ValueError(op)
    if scale_key is None or math.isnan(v):
        margin = None if scale_key is None else 0.0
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
    """OR 조건 묶음. margin 은 충족된 대안 중 최대값 (이산 대안으로 충족되면 제외)."""
    ok_conds = [c for c in conds if c["ok"]]
    if not ok_conds:
        margin = 0.0
    elif any(c["margin"] is None for c in ok_conds):
        margin = None
    else:
        margin = max(c["margin"] for c in ok_conds)
    return {"name": name, "op": "ANY", "ok": bool(ok_conds), "margin": margin, "alternatives": conds}


def customer_data_available(m: Mapping[str, Any]) -> bool:
    flag = m.get("customer_data_available")
    if flag is not None and not (isinstance(flag, float) and math.isnan(flag)) and not bool(flag):
        return False
    return not (math.isnan(_num(m.get("customer_base_excess"))) or math.isnan(_num(m.get("multi_homing_excess"))))


def evaluate_conditions(m: Mapping[str, Any]) -> dict[str, dict]:
    """G1~G4 각 국면의 조건을 모두 평가한다 (판정 순서와 무관)."""
    net = m.get("net_store_growth_12m")
    pctl = m.get("density_pctl")
    ss = m.get("ss_excess")
    demand = m.get("demand_excess")
    closure = m.get("closure_excess")
    ticket = m.get("ticket_excess")
    pop = m.get("floating_pop_growth_yoy")
    cust_ok = customer_data_available(m)
    cust = m.get("customer_base_excess")
    mh = m.get("multi_homing_excess")

    out: dict[str, dict] = {}

    # G1 OVER_COMPETITION
    core = [
        _any_group("entry_or_high_density", [
            _cond("net_store_growth_12m", net, ">", 0.0, None),
            _cond("density_pctl", pctl, ">=", C.DENSITY_HIGH_PCTL, "pctl"),
        ]),
        _cond("ss_excess", ss, "<=", C.SS_DECLINE_TH, "pct"),
    ]
    support = [
        _cond("demand_excess", demand, "<=", 0.0, "pct"),
        _cond("ticket_excess", ticket, "<", 0.0, "pct"),
        _cond("closure_excess", closure, ">=", C.CLOSURE_EXCESS_TH, "pct"),
    ]
    if cust_ok:
        support += [
            _cond("customer_base_excess", cust, "<=", 0.0, "pct"),
            _cond("multi_homing_excess", mh, ">=", C.MULTI_HOMING_RISE_TH, "pct"),
        ]
    need = C.OVER_MIN_SUPPORT_WITH_CUSTOMER if cust_ok else C.OVER_MIN_SUPPORT_SIGNALS
    ok_support = sorted(_margins([c for c in support if c["ok"]]), reverse=True)
    g1_match = all(c["ok"] for c in core) and len(ok_support) >= need
    g1_margin = min(_margins(core) + ok_support[:need]) if g1_match else 0.0
    out[OVER_COMPETITION] = {"match": g1_match, "units": core, "support": support,
                             "support_required": need, "support_ok_count": len(ok_support), "margin": g1_margin}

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
    if cust_ok:
        g3.append(_cond("customer_base_excess", cust, ">", 0.0, "pct"))
    # G4 SATURATED_STAGNANT
    g4_alts = [
        _cond("floating_pop_growth_yoy", pop, "<=", 0.0, "pct"),
        _cond("demand_excess", demand, "<=", 0.0, "pct"),
    ]
    if cust_ok:
        g4_alts.append(_cond("customer_base_excess", cust, "<=", 0.0, "pct"))
    g4 = [
        _cond("net_store_growth_12m", net, "<=", 0.0, None),
        _cond("ss_excess", ss, ">", C.SS_DECLINE_TH, "pct"),
        _cond("ss_excess", ss, "<", 0.0, "pct"),
        _any_group("pop_demand_or_customer_shrink", g4_alts),
    ]
    for regime, units in ((EMERGING, g2), (AGGLOMERATION, g3), (SATURATED, g4)):
        match = all(u["ok"] for u in units)
        out[regime] = {"match": match, "units": units, "margin": min(_margins(units)) if match else 0.0}
    return out


def insufficiency_reasons(m: Mapping[str, Any], history_months: int) -> list[str]:
    reasons = []
    active = _num(m.get("active_store_count"))
    same = _num(m.get("same_store_count"))
    if math.isnan(active) or active < C.MIN_STORES:
        reasons.append("active_store_count")
    if math.isnan(same) or same < C.MIN_SAME_STORES:
        reasons.append("same_store_count")
    if history_months < C.MIN_HISTORY_MONTHS:
        reasons.append("history_months")
    if math.isnan(_num(m.get("base_same_store_growth"))):
        reasons.append("baseline_unavailable")
    return reasons


def classify(m: Mapping[str, Any], history_months: int) -> dict:
    """하나의 AreaCategorySnapshot 입력 지표를 받아 국면을 판정한다."""
    reasons = insufficiency_reasons(m, history_months)
    if reasons:
        return {
            "market_regime": INSUFFICIENT_DATA,
            "regime_confidence": None,
            "nearest_regime": None,
            "insufficient_reasons": ",".join(reasons),
            "regime_rule_trace": json.dumps({"decision": "G0", "insufficient": reasons}, ensure_ascii=False),
        }

    evals = evaluate_conditions(m)
    cust_ok = customer_data_available(m)
    data_factor = min(1.0, _num(m.get("same_store_count")) / C.CONFIDENCE_FULL_SAME_STORES)
    customer_factor = 1.0 if cust_ok else C.NO_CUSTOMER_CONFIDENCE_FACTOR

    chosen = next((r for r in DECISION_ORDER if evals[r]["match"]), TRANSITIONAL)
    fractions = None
    if chosen == TRANSITIONAL:
        fractions = {r: sum(u["ok"] for u in evals[r]["units"]) / len(evals[r]["units"]) for r in DECISION_ORDER}
        best = max(fractions.values())
        nearest = next(r for r in DECISION_ORDER if fractions[r] == best)
        confidence = None
    else:
        nearest = None
        margin = min(1.0, max(0.0, evals[chosen]["margin"]))
        confidence = round(data_factor * margin * customer_factor, 4)

    trace = {
        "decision": chosen,
        "data_factor": round(data_factor, 4),
        "customer_data_available": cust_ok,
        "customer_factor": customer_factor,
        "evaluations": evals,
    }
    if fractions is not None:
        trace["nearest_fractions"] = {k: round(v, 4) for k, v in fractions.items()}
    return {
        "market_regime": chosen,
        "regime_confidence": confidence,
        "nearest_regime": nearest,
        "insufficient_reasons": "",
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
    """같은 국면이 연속된 기간 수(현재 포함). 기간이 빠지면 연속이 끊긴다."""
    out = df.sort_values([*group_cols, "t"]).copy()
    g = out.groupby(list(group_cols), sort=False)
    changed = (out["market_regime"] != g["market_regime"].shift(1)) | (out["t"] - g["t"].shift(1) != 1)
    out["regime_streak"] = out.groupby(changed.cumsum()).cumcount() + 1
    return out
