"""상황판(dashboard/index.html)이 읽는 dashboard/data.json 을 만든다.

실행: python -m scripts.export_dashboard_data            (합성 데이터 생성부터 다시 수행, 표 파일 포함)
      python -m scripts.export_dashboard_data --no-tables (data.json 만)
      python -m scripts.export_dashboard_data --seed 7
결과 JSON 은 열 지향(columnar) 배열로 압축한다. 점포는 정수 인덱스로 참조한다.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from src import config as C
from src.build_ontology import build_ontology
from src.compute_metrics import alive_at
from src.generate_sample_data import generate_default
from scripts.export_dashboard_tables import export_tables


def _v(x, nd=2):
    if x is None:
        return None
    if isinstance(x, (bool, np.bool_)):
        return bool(x)
    if x is pd.NA:
        return None
    if isinstance(x, (int, np.integer)):
        return int(x)
    if isinstance(x, (float, np.floating)):
        return None if math.isnan(x) else round(float(x), nd)
    if isinstance(x, pd.Timestamp):
        return None if pd.isna(x) else x.strftime("%Y-%m-%d")
    if x is pd.NaT:
        return None
    return x


def columnar(df: pd.DataFrame, cols: list[str], nd: dict | None = None) -> dict:
    nd = nd or {}
    return {c: [_v(x, nd.get(c, 2)) for x in df[c].tolist()] for c in cols}


COND_DEFS: dict[str, list] = {}  # regime → 조건 정의(이름·연산자·임계값). 값만 행마다 싣는다


def _compact_trace(trace_json: str) -> dict | None:
    """판정 트레이스를 값·충족 여부만 남겨 줄인다. 조건 정의는 COND_DEFS 로 한 번만 내보낸다."""
    tr = json.loads(trace_json)
    if "evaluations" not in tr:
        return {"g0": tr.get("insufficient", [])}

    def r1(v):
        return None if v is None else round(v, 1)

    def pack(regime, key, units):
        defs = COND_DEFS.setdefault(f"{regime}.{key}", [])
        vals = []
        for i, u in enumerate(units):
            if u.get("op") == "ANY":
                alts = u["alternatives"]
                d = [u["name"], "ANY", None, [[x["name"], x["op"], x["threshold"]] for x in alts]]
                vals.append([None, int(u["ok"]), [[r1(x["value"]), int(x["ok"])] for x in alts]])
            else:
                d = [u["name"], u["op"], u["threshold"]]
                vals.append([r1(u["value"]), int(u["ok"])])
            if i >= len(defs):
                defs.append(d)
            elif d[1] == "ANY" and len(d[3]) > len(defs[i][3]):
                defs[i] = d
        return vals

    ev = tr["evaluations"]
    out = {"m": [int(ev[r]["match"]) for r in ("OVER_COMPETITION", "EMERGING_UNDER_SUPPLIED",
                                                "AGGLOMERATION_SYNERGY", "SATURATED_STAGNANT")],
           "u": {r: pack(r, "u", v["units"]) for r, v in ev.items()},
           "s": pack("OVER_COMPETITION", "s", ev["OVER_COMPETITION"]["support"]),
           "need": ev["OVER_COMPETITION"]["support_required"],
           "df": tr["data_factor"], "cf": tr["customer_factor"]}
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default="dashboard/data.json")
    ap.add_argument("--no-tables", action="store_true", help="데이터 뷰어용 표 파일(dashboard/tables/)을 만들지 않는다")
    args = ap.parse_args()

    raw_in = generate_default(seed=args.seed)
    raw_rows = {k: len(v) for k, v in raw_in.items()}
    onto = build_ontology(raw_in)
    m = onto.metrics
    O, L = onto.objects, onto.links
    months = m.months
    T = len(months)
    raw = raw_in

    merchants = O["Merchant"].reset_index(drop=True)
    midx = {mid: i for i, mid in enumerate(merchants["merchant_id"])}

    # ---- 객체 --------------------------------------------------------------
    areas = O["TradeArea"]
    cats = O["Category"]
    brands = O["Brand"]
    acs = O["AreaCategorySnapshot"].copy()
    acs["trace"] = [_compact_trace(x) for x in acs["regime_rule_trace"]]
    acs_cols = ["snapshot_id", "area_id", "category_level", "category_id", "category_mid", "t",
                "active_store_count", "same_store_count", "density_pctl", "net_store_growth_12m", "opens_12m",
                "closes_12m", "closure_rate_12m", "same_store_sales_growth_yoy", "all_store_sales_growth_yoy",
                "dilution_gap", "area_cat_sales_growth_pct", "avg_ticket_growth_yoy", "floating_pop_growth_yoy",
                "unique_customers_r3m", "customer_base_growth_yoy", "same_store_customer_growth_yoy",
                "multi_homing_rate", "multi_homing_change", "customer_data_available", "baseline_scope",
                "base_same_store_growth", "base_demand_growth", "base_closure_rate_12m", "base_avg_ticket_growth",
                "base_customer_base_growth", "base_multi_homing_change",
                "ss_excess", "demand_excess", "closure_excess", "ticket_excess", "customer_base_excess",
                "multi_homing_excess", "market_regime", "regime_confidence", "nearest_regime", "regime_streak",
                "insufficient_reasons", "trace"]
    nd = {c: 1 for c in acs_cols}
    nd.update({"density_pctl": 2, "net_store_growth_12m": 3, "regime_confidence": 2, "unique_customers_r3m": 0})
    acs_out = columnar(acs, acs_cols, nd)

    mps = O["MerchantPeriodSnapshot"].copy()
    mps["m"] = mps["merchant_id"].map(midx)
    # 상황판이 쓰는 열만, 문자열은 코드로 (lc: 0=RAMP_UP 1=MATURE, rk: RISK_CODES 인덱스)
    mps_cols = ["m", "t", "sales_r3m", "customers_r3m", "lc", "ss", "relative_sales_ratio", "sales_excess_yoy",
                "customer_excess_yoy", "structural_pressure_idx", "competition_pressure_idx", "coshop_degree",
                "cross_shop_rate_competitor", "rk", "risk_reasons"]
    risk_codes = ["not_evaluated", "normal", "watch", "high_risk"]
    mps["sales_r3m"] = (mps["sales_r3m"] / 1e4).round(0)  # 만원
    mps["lc"] = (mps["lifecycle_stage"] == "MATURE").astype(int)
    mps["ss"] = mps["is_same_store"].astype(int)
    mps["rk"] = mps["risk_level"].map(risk_codes.index)
    mps["risk_reasons"] = mps["risk_reasons"].map(lambda v: ",".join(v) if v else None)
    for c in ("sales_excess_yoy", "customer_excess_yoy", "structural_pressure_idx", "competition_pressure_idx"):
        mps[c] = mps[c].round(1)
    mps_out = columnar(mps, mps_cols, {"sales_r3m": 0, "customers_r3m": 0})

    # ---- 링크 --------------------------------------------------------------
    def pair_links(df, extra):
        d = df.copy()
        d["i"] = d["source_id"].map(midx)
        d["j"] = d["target_id"].map(midx)
        d["from"] = d["valid_from"].map(lambda x: _v(pd.Timestamp(x)))
        d["to"] = d["valid_to"].map(lambda x: None if pd.isna(x) else _v(pd.Timestamp(x)))
        return columnar(d, ["i", "j", "from", "to", "distance_m", *extra], {"distance_m": 0})

    cw = L["COMPETES_WITH"].assign(cannibal=lambda d: d["is_cannibal_candidate"].astype(int),
                                   same_brand=lambda d: d["is_same_brand"].astype(int),
                                   competition_weight=lambda d: d["competition_weight"].round(2))
    comp = pair_links(cw, ["competition_weight", "cannibal", "same_brand"])
    syn = pair_links(L["SYNERGIZES_WITH"].assign(synergy_weight=lambda d: d["synergy_weight"].round(2)),
                     ["synergy_weight"])
    sh = L["SHARES_CUSTOMERS_WITH"].merge(months[["period_key", "t"]], on="period_key")
    # 용량 절감: 신호가 뚜렷한 쌍만, 판정 구간(t >= 11)의 분기 말 월(t % 3 == 2)과 마지막 달만 싣는다.
    # 상황판은 기준월 이전의 가장 가까운 수록 월을 쓴다.
    keep_t = (sh["t"].mod(3).eq(2) & sh["t"].ge(11)) | sh["t"].eq(T - 1)
    sh = sh[keep_t & ((sh["overlap_lift"] >= 2.0) | (sh["same_day_lift"] >= C.COSHOP_LIFT_TH))].copy()
    sh["i"] = sh["source_id"].map(midx)
    sh["j"] = sh["target_id"].map(midx)
    pairs_sh = sh.drop_duplicates("pair_key")[["pair_key", "i", "j", "category_pair_relation", "has_structural_link"]]
    pidx = {k: n for n, k in enumerate(pairs_sh["pair_key"])}
    sh["p"] = sh["pair_key"].map(pidx)
    for c in ("overlap_lift", "same_day_lift"):
        sh[c] = (sh[c] * 100).round().astype("Int64")
    pairs_sh = pairs_sh.assign(struct=pairs_sh["has_structural_link"].astype(int))
    shares = {"pairs": columnar(pairs_sh, ["i", "j", "category_pair_relation", "struct"]),
              "rows": columnar(sh, ["p", "t", "shared_customers_r3m", "overlap_lift", "same_day_lift"],
                             {"shared_customers_r3m": 0})}

    sub = raw_in["raw_category_affinity"]
    master_rel = [{"a": r.source_category_id, "b": r.target_category_id, "rel": r.relation_type,
                   "score": _v(r.affinity_score), "src": getattr(r, "score_source", "EXPERT")}
                  for r in sub.itertuples()]
    ca = m.cat_affinity
    cat_aff = columnar(ca, ["parent_region_id", "category_a", "category_b", "t", "n_pairs", "coshop_lift_cat",
                            "alternation_lift_cat", "suggested_relation", "master_relation"])

    # ---- 경보 --------------------------------------------------------------
    al = onto.alerts.merge(months[["period_key", "t"]], on="period_key")
    alerts = [{"id": f"AL-{k + 1:04d}", "rule": r.rule_id, "t": int(r.t), "sev": r.severity,
               "ttype": r.target_type, "target": r.target_id, "d": json.loads(r.details)}
              for k, r in enumerate(al.sort_values(["t", "rule_id"]).itertuples())]

    # ---- 월별 파이프라인 계보 카운트 ---------------------------------------
    rm = raw["raw_merchant_period_metrics"].merge(months[["period_key", "t"]], on="period_key")
    ov = raw["raw_merchant_pair_customer_overlap"].merge(months[["period_key", "t"]], on="period_key")
    acc = raw["raw_area_category_customers"].merge(months[["period_key", "t"]], on="period_key")
    ap_ = raw["raw_area_period_metrics"].merge(months[["period_key", "t"]], on="period_key")
    allm = raw["raw_merchants_all"] if "raw_merchants_all" in raw else onto.objects["Merchant"]
    flow = []
    for t, me in zip(months["t"], months["month_end"]):
        alive_all = alive_at(merchants, me)
        cnt = lambda df: int((df["t"] == t).sum())
        comp_t = L["COMPETES_WITH"]
        act = lambda d: int(((d["valid_from"] <= me) & (d["valid_to"].isna() | (d["valid_to"] > me))).sum())
        a_t = acs[acs["t"] == t]
        flow.append({
            "t": int(t), "period": months.loc[months["t"] == t, "period_key"].iloc[0],
            "raw": {"merchants": int(alive_all.sum()),
                    "unmapped": int((alive_all & (merchants["category_assignment"] == "UNMAPPED")).sum()),
                    "metrics": cnt(rm), "area_metrics": cnt(ap_), "area_cat_customers": cnt(acc),
                    "pair_overlap": cnt(ov), "pair_suppressed": int(((ov["t"] == t) & ov["is_suppressed"]).sum())},
            "mid": {"panel": cnt(mps), "pairs": act(comp_t) + act(L["SYNERGIZES_WITH"]),
                    "overlap": cnt(m.overlap), "cat_aff": cnt(ca), "baseline": int(a_t["baseline_scope"].notna().sum()),
                    "same_store": int(mps.loc[mps["t"] == t, "is_same_store"].sum())},
            "obj": {"mps": cnt(mps), "acs": len(a_t), "acs_judged": int((a_t["market_regime"] != "INSUFFICIENT_DATA").sum()),
                    "competes": act(comp_t), "synergizes": act(L["SYNERGIZES_WITH"]),
                    "shares": int((L["SHARES_CUSTOMERS_WITH"]["period_key"] == months.loc[months["t"] == t, "period_key"].iloc[0]).sum())},
            "regimes": a_t["market_regime"].value_counts().to_dict(),
            "alerts": int((al["t"] == t).sum()),
        })

    data = {
        "meta": {"seed": args.seed, "cond_defs": COND_DEFS, "risk_codes": risk_codes, "periods": months["period_key"].tolist(), "raw_rows": raw_rows,
                 "quality": onto.quality,
                 "config": {k: getattr(C, k) for k in dir(C) if k.isupper() and isinstance(getattr(C, k), (int, float))}},
        "areas": columnar(areas, ["area_id", "area_name", "area_type", "parent_region_id", "lat", "lon", "area_sqkm"],
                          {"lat": 5, "lon": 5}),
        "categories": columnar(cats, ["category_id", "category_major", "category_mid", "category_minor",
                                      "substitute_group_id"]),
        "brands": columnar(brands, ["brand_id", "brand_name", "category_id", "price_tier", "is_franchise",
                                    "protection_radius_m"]),
        "merchants": columnar(merchants.assign(opened=merchants["opened_date"].map(_v),
                                               closed=merchants["closed_date"].map(_v)),
                              ["merchant_id", "merchant_name", "area_id", "category_id", "category_assignment",
                               "source_category_code", "source_category_name", "brand_id", "lat", "lon",
                               "opened", "closed"], {"lat": 6, "lon": 6}),
        "acs": acs_out, "mps": mps_out,
        "links": {"competes": comp, "synergizes": syn, "shares": shares, "master": master_rel},
        "cat_affinity": cat_aff, "alerts": alerts, "flow": flow,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    print(f"wrote {out} ({out.stat().st_size / 1e6:.2f} MB)")
    if not args.no_tables:
        tdir = out.parent / "tables"
        man = export_tables(raw_in, onto, tdir)
        size = sum(f.stat().st_size for f in tdir.rglob("*.json"))
        print(f"wrote {tdir}/ ({len(man)} tables, {size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
