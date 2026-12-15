"""온톨로지 질의 예제 (설계서 v1.2 §5, §7).

실행:  python -m src.query_examples --out output
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from .compute_metrics import links_as_of


def load_output(out_dir: Path) -> dict[str, pd.DataFrame]:
    out_dir = Path(out_dir)
    data = {p.stem: pd.read_csv(p) for p in (out_dir / "objects").glob("*.csv")}
    data |= {p.stem: pd.read_csv(p) for p in (out_dir / "links").glob("*.csv")}
    data["alerts"] = pd.read_csv(out_dir / "alerts.csv")
    for name in ("COMPETES_WITH", "SYNERGIZES_WITH"):
        for c in ("valid_from", "valid_to"):
            data[name][c] = pd.to_datetime(data[name][c])
    return data


def regime_board(d: dict[str, pd.DataFrame], category_id: str = "CAFE") -> pd.DataFrame:
    """Q1. 최근 7개 기간의 상권별 국면 보드. 롤업은 category_id='MID:<중분류>'로 조회한다."""
    acs = d["AreaCategorySnapshot"]
    x = acs[acs["category_id"] == category_id]
    x = x[x["t"] >= x["t"].max() - 6]
    return x.pivot(index="area_id", columns="period_key", values="market_regime")


def competition_as_of(d: dict[str, pd.DataFrame], merchant_id: str, as_of: str) -> pd.DataFrame:
    """Q2. 특정 시점의 경쟁 구도 복원 (SCD2 as-of 조회)."""
    links = links_as_of(d["COMPETES_WITH"], pd.Timestamp(as_of))
    mine = links[(links["source_id"] == merchant_id) | (links["target_id"] == merchant_id)].copy()
    mine["competitor_id"] = mine["source_id"].where(mine["target_id"] == merchant_id, mine["target_id"])
    m = d["Merchant"].set_index("merchant_id")
    mine["competitor_name"] = mine["competitor_id"].map(m["merchant_name"])
    return mine[["competitor_id", "competitor_name", "distance_m", "competition_weight", "price_tier_gap",
                 "is_same_brand", "valid_from", "valid_to"]].sort_values("competition_weight", ascending=False)


def trace_over_competition(d: dict[str, pd.DataFrame], area_id: str, category_id: str, period_key: str) -> dict:
    """Q3. 과열 판정 원인 역추적: 판정 근거 + 압력 상위 점포 + 신규 진입."""
    acs = d["AreaCategorySnapshot"]
    snap = acs[(acs["area_id"] == area_id) & (acs["category_id"] == category_id) & (acs["period_key"] == period_key)].iloc[0]
    trace = json.loads(snap["regime_rule_trace"])
    over = trace.get("evaluations", {}).get("OVER_COMPETITION", {})
    ims = d["IN_MARKET_STATE"]
    members = ims.loc[ims["target_id"] == snap["snapshot_id"], "source_id"]
    mps = d["MerchantPeriodSnapshot"].set_index("snapshot_id").loc[members].reset_index()
    pressure = mps.sort_values("competition_pressure_idx", ascending=False)[
        ["merchant_id", "lifecycle_stage", "structural_pressure_idx", "competition_pressure_idx",
         "pressure_observed_share", "new_competitors_90d", "relative_sales_ratio", "sales_excess_yoy",
         "customer_excess_yoy", "cross_shop_rate_competitor", "risk_level"]].head(5)
    merchants = d["Merchant"]
    t_end = pd.Period(period_key, "M").end_time.normalize()
    entrants = merchants[(merchants["area_id"] == area_id) & (merchants["category_id"] == category_id)
                         & (pd.to_datetime(merchants["opened_date"]) > t_end - pd.DateOffset(months=12))
                         & (pd.to_datetime(merchants["opened_date"]) <= t_end)]
    return {
        "snapshot_id": snap["snapshot_id"],
        "market_regime": snap["market_regime"],
        "regime_confidence": snap["regime_confidence"],
        "regime_streak": int(snap["regime_streak"]),
        "core_conditions": [{k: c.get(k) for k in ("name", "value", "op", "threshold", "ok")}
                            for c in over.get("units", [])],
        "support_signals": [{k: c.get(k) for k in ("name", "value", "op", "threshold", "ok")}
                            for c in over.get("support", [])],
        "same_store_growth_vs_baseline": (round(float(snap["same_store_sales_growth_yoy"]), 2),
                                          round(float(snap["base_same_store_growth"]), 2)),
        "dilution_gap": round(float(snap["dilution_gap"]), 2),
        "customer_base_excess": snap["customer_base_excess"],
        "multi_homing_excess": snap["multi_homing_excess"],
        "top_pressure_merchants": pressure,
        "entrants_last_12m": len(entrants),
    }


def anchors(d: dict[str, pd.DataFrame], period_key: str | None = None) -> pd.DataFrame:
    """Q4. 집적 시너지 앵커 후보."""
    a = d["alerts"]
    a = a[a["rule_id"] == "Identify_Agglomeration_Anchor"]
    if period_key is None:
        period_key = a["period_key"].max()
    a = a[a["period_key"] == period_key]
    det = pd.DataFrame([json.loads(x) for x in a["details"]], index=a.index)
    return pd.concat([a[["period_key", "target_id"]].rename(columns={"target_id": "merchant_id"}), det], axis=1)


def risk_list(d: dict[str, pd.DataFrame], period_key: str | None = None) -> pd.DataFrame:
    """Q5. 기간별 고위험·주의 점포."""
    mps = d["MerchantPeriodSnapshot"]
    period_key = period_key or mps["period_key"].max()
    x = mps[(mps["period_key"] == period_key) & mps["risk_level"].isin(["high_risk", "watch"])]
    return x[["merchant_id", "area_id", "category_id", "risk_level", "relative_sales_ratio",
              "sales_excess_yoy", "risk_reasons"]].sort_values(["risk_level", "relative_sales_ratio"])


def shared_customers(d: dict[str, pd.DataFrame], merchant_id: str, period_key: str, top: int = 5) -> pd.DataFrame:
    """Q6. 특정 점포와 고객을 가장 많이 공유하는 점포 (SHARES_CUSTOMERS_WITH)."""
    s = d["SHARES_CUSTOMERS_WITH"]
    s = s[(s["period_key"] == period_key) & ((s["source_id"] == merchant_id) | (s["target_id"] == merchant_id))].copy()
    s["other_id"] = s["source_id"].where(s["target_id"] == merchant_id, s["target_id"])
    mine_is_i = s["source_id"] == merchant_id
    s["share_of_my_customers"] = s["overlap_ratio_i"].where(mine_is_i, s["overlap_ratio_j"])
    return s.sort_values("overlap_lift", ascending=False)[
        ["other_id", "category_pair_relation", "has_structural_link", "distance_m", "shared_customers_r3m",
         "share_of_my_customers", "overlap_lift", "same_day_lift", "nonsame_day_lift"]].head(top)


def discovered_relations(d: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Q7. 관측 데이터가 제안하는 업종 관계 갱신 후보 (§5.4)."""
    a = d["alerts"]
    a = a[a["rule_id"] == "Discover_Category_Relation"]
    det = pd.DataFrame([json.loads(x) for x in a["details"]], index=a.index)
    return pd.concat([a[["period_key", "target_id"]], det.drop(columns=["action"], errors="ignore")], axis=1)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="output")
    args = ap.parse_args()
    d = load_output(Path(args.out))
    pd.set_option("display.width", 200)
    pd.set_option("display.max_columns", 20)

    print("\n[Q1] 카페 국면 보드")
    print(regime_board(d).apply(lambda c: c.str.replace("_", " ").str[:14]))

    over = d["AreaCategorySnapshot"]
    zone = over[over["alert_tags"].str.contains("OVER_COMPETITION_ZONE")]
    if not zone.empty:
        z = zone.sort_values("t").iloc[-1]
        print(f"\n[Q3] 과열 원인 역추적: {z['snapshot_id']}")
        tr = trace_over_competition(d, z["area_id"], z["category_id"], z["period_key"])
        for k, v in tr.items():
            print(f"  {k}:")
            print(v if isinstance(v, pd.DataFrame) else f"    {v}")
        mid = tr["top_pressure_merchants"]["merchant_id"].iloc[0]
        print(f"\n[Q2] {mid} 의 경쟁 구도 as-of 2025-03-31 vs {z['period_key']} 말")
        print(competition_as_of(d, mid, "2025-03-31").head(5))
        print(competition_as_of(d, mid, str(pd.Period(z['period_key'], 'M').end_time.date())).head(5))

    print("\n[Q4] 앵커 후보 (최근 기간)")
    print(anchors(d))
    print("\n[Q5] 위험 점포 (최근 기간)")
    print(risk_list(d))
    mid_board = regime_board(d, "MID:디저트/베이커리")
    if not mid_board.empty:
        print("\n[Q1b] 중분류 롤업 국면 보드 (MID:디저트/베이커리)")
        print(mid_board.apply(lambda c: c.str.replace("_", " ").str[:14]))
    if "SHARES_CUSTOMERS_WITH" in d and not zone.empty:
        print(f"\n[Q6] {mid} 와 고객을 공유하는 점포 ({z['period_key']})")
        print(shared_customers(d, mid, z["period_key"]))
    print("\n[Q7] 업종 관계 갱신 후보")
    print(discovered_relations(d))
    print("\n[자기잠식 경보]")
    a = d["alerts"]
    for r in a[a["rule_id"] == "Detect_SameBrand_Cannibalization"].itertuples():
        print(f"  {r.period_key} {r.target_id}: {r.details}")


if __name__ == "__main__":
    main()
