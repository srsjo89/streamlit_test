"""온톨로지 객체·링크 인스턴스 생성과 액션 규칙 실행 (설계서 v1.1 §4, §5).

실행:
    python -m src.generate_sample_data --out data/raw
    python -m src.build_ontology --raw data/raw --out output
"""
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from . import config as C
from . import regime as R
from .compute_metrics import MetricsResult, compute_all, links_as_of, load_raw, normalize_raw


@dataclass
class Ontology:
    objects: dict[str, pd.DataFrame]
    links: dict[str, pd.DataFrame]
    alerts: pd.DataFrame
    metrics: MetricsResult = field(repr=False)


MPS_COLUMNS = [
    "snapshot_id", "merchant_id", "period_key", "t", "area_id", "category_id",
    "sales_amount", "tx_count", "avg_ticket", "unique_customer_est", "repeat_customer_rate", "active_days",
    "tenure_months", "lifecycle_stage", "is_same_store",
    "effective_price_tier", "price_tier_source",
    "competitor_count_100m", "competitor_count_300m", "new_competitors_90d", "closed_competitors_90d",
    "competition_pressure_idx", "complement_synergy_idx", "synergy_degree",
    "sales_r3m", "relative_sales_ratio", "sales_growth_yoy", "sales_excess_yoy", "avg_ticket_yoy_pct",
    "area_category_snapshot_id", "risk_level", "risk_reasons",
]

ACS_COLUMNS = [
    "snapshot_id", "area_id", "category_id", "period_key", "t",
    "active_store_count", "same_store_count", "store_density_per_sqkm", "density_pctl",
    "opens_12m", "closes_12m", "net_store_growth_12m", "closure_rate_12m",
    "same_store_sales_growth_yoy", "same_store_median_growth_yoy", "all_store_sales_growth_yoy", "dilution_gap",
    "area_cat_sales_growth_pct", "avg_ticket_growth_yoy", "floating_pop_index", "floating_pop_growth_yoy",
    "baseline_scope", "base_same_store_growth", "base_demand_growth", "base_closure_rate_12m",
    "base_avg_ticket_growth", "base_floating_pop_growth",
    "ss_excess", "demand_excess", "closure_excess", "ticket_excess",
    "market_regime", "regime_confidence", "nearest_regime", "regime_streak", "regime_rule_trace", "alert_tags",
]


# ---------------------------------------------------------------------------
# 객체
# ---------------------------------------------------------------------------

def _merchant_period_snapshots(m: MetricsResult) -> pd.DataFrame:
    p = m.panel
    p = p[p["alive_end"] | (p["active_days"] > 0)].copy()
    p["snapshot_id"] = p["merchant_id"] + "__" + p["period_key"]
    p["risk_level"] = np.where(p["lifecycle_stage"] == "MATURE", "normal", "not_evaluated")
    p["risk_reasons"] = [[] for _ in range(len(p))]
    return p[MPS_COLUMNS].reset_index(drop=True)


def _area_category_snapshots(m: MetricsResult) -> pd.DataFrame:
    a = m.area_cat.copy()
    a["alert_tags"] = [[] for _ in range(len(a))]
    return a[ACS_COLUMNS].reset_index(drop=True)


# ---------------------------------------------------------------------------
# 링크
# ---------------------------------------------------------------------------

def _temporal_master_link(merchants: pd.DataFrame, target_col: str, link_type: str, extra=None) -> pd.DataFrame:
    df = pd.DataFrame({
        "link_id": link_type[:3] + ":" + merchants["merchant_id"] + ":v1",
        "link_type": link_type,
        "source_id": merchants["merchant_id"],
        "target_id": merchants[target_col],
        "valid_from": merchants["opened_date"],
        "valid_to": merchants["closed_date"],
    })
    if extra is not None:
        for k, v in extra.items():
            df[k] = v
    return df


def build_links(raw: dict[str, pd.DataFrame], m: MetricsResult, mps: pd.DataFrame, acs: pd.DataFrame) -> dict[str, pd.DataFrame]:
    merchants = raw["raw_merchants"]
    brands = raw["raw_brands"]
    areas = raw["raw_trade_areas"]
    links: dict[str, pd.DataFrame] = {}
    links["LOCATED_IN"] = _temporal_master_link(merchants, "area_id", "LOCATED_IN")
    links["BELONGS_TO_CATEGORY"] = _temporal_master_link(merchants, "category_id", "BELONGS_TO_CATEGORY")
    fr = merchants.merge(brands[["brand_id", "is_franchise"]], on="brand_id", how="left")["is_franchise"]
    links["OPERATES_UNDER"] = _temporal_master_link(merchants, "brand_id", "OPERATES_UNDER",
                                                    {"is_franchise": fr.to_numpy()})
    b = brands[brands["category_id"].notna()]
    links["BRAND_CATEGORY"] = pd.DataFrame({"link_type": "BRAND_CATEGORY", "source_id": b["brand_id"],
                                            "target_id": b["category_id"]})

    ml = m.links
    links["COMPETES_WITH"] = ml[ml["link_type"] == "COMPETES_WITH"].drop(columns=["synergy_weight", "affinity_score"]).reset_index(drop=True)
    links["SYNERGIZES_WITH"] = ml[ml["link_type"] == "SYNERGIZES_WITH"][
        ["link_id", "link_type", "pair_key", "version", "source_id", "target_id", "valid_from", "valid_to",
         "distance_m", "synergy_weight", "affinity_score"]].reset_index(drop=True)

    aff = raw["raw_category_affinity"]
    comp = aff[aff["relation_type"] == "COMPLEMENTARY"]
    links["COMPLEMENTARY_TO"] = pd.DataFrame({"link_type": "COMPLEMENTARY_TO", "source_id": comp["source_category_id"],
                                              "target_id": comp["target_category_id"],
                                              "affinity_score": comp["affinity_score"]})

    links["HAS_PERIOD_SNAPSHOT"] = pd.DataFrame({"link_type": "HAS_PERIOD_SNAPSHOT", "source_id": mps["merchant_id"],
                                                 "target_id": mps["snapshot_id"], "period_key": mps["period_key"]})
    ims = mps[mps["area_category_snapshot_id"].isin(acs["snapshot_id"])]
    links["IN_MARKET_STATE"] = pd.DataFrame({"link_type": "IN_MARKET_STATE", "source_id": ims["snapshot_id"],
                                             "target_id": ims["area_category_snapshot_id"],
                                             "period_key": ims["period_key"]})
    links["HAS_MARKET_STATE"] = pd.DataFrame({"link_type": "HAS_MARKET_STATE", "source_id": acs["area_id"],
                                              "target_id": acs["snapshot_id"], "period_key": acs["period_key"],
                                              "market_regime": acs["market_regime"]})
    links["OBSERVES_CATEGORY"] = pd.DataFrame({"link_type": "OBSERVES_CATEGORY", "source_id": acs["snapshot_id"],
                                               "target_id": acs["category_id"], "period_key": acs["period_key"]})

    from .compute_metrics import haversine_m
    ii, jj = np.triu_indices(len(areas), k=1)
    d = haversine_m(areas["lat"].to_numpy()[ii], areas["lon"].to_numpy()[ii],
                    areas["lat"].to_numpy()[jj], areas["lon"].to_numpy()[jj])
    keep = d <= C.ADJACENT_AREA_MAX_M
    links["ADJACENT_AREA"] = pd.DataFrame({"link_type": "ADJACENT_AREA",
                                           "source_id": areas["area_id"].to_numpy()[ii][keep],
                                           "target_id": areas["area_id"].to_numpy()[jj][keep],
                                           "centroid_dist_m": d[keep].round(1)})
    return {k: v.reset_index(drop=True) for k, v in links.items()}


# ---------------------------------------------------------------------------
# §5 규칙
# ---------------------------------------------------------------------------

def _alert(rule_id: str, period_key: str, target_type: str, target_id: str, **details) -> dict:
    return {"rule_id": rule_id, "period_key": period_key, "target_type": target_type, "target_id": target_id,
            "details": json.dumps(details, ensure_ascii=False, default=str)}


def rule_flag_over_competition(acs: pd.DataFrame, mps: pd.DataFrame, ims: pd.DataFrame) -> list[dict]:
    """§5.1 과열경쟁 상권 경보 + 소속 점포 위험 등급 갱신."""
    alerts = []
    zone = (
        (acs["market_regime"] == R.OVER_COMPETITION)
        & (acs["regime_streak"] >= C.ALERT_MIN_STREAK)
        & (acs["regime_confidence"].fillna(0) >= C.ALERT_MIN_CONFIDENCE)
    )
    precursor = (acs["market_regime"] == R.TRANSITIONAL) & (acs["nearest_regime"] == R.OVER_COMPETITION)

    mps_idx = pd.Series(mps.index, index=mps["snapshot_id"])
    for i in acs.index[zone]:
        snap = acs.loc[i]
        acs.at[i, "alert_tags"] = [*acs.at[i, "alert_tags"], "OVER_COMPETITION_ZONE"]
        members = ims.loc[ims["target_id"] == snap["snapshot_id"], "source_id"]
        n_high = n_watch = 0
        for sid in members:
            j = mps_idx[sid]
            row = mps.loc[j]
            if row["lifecycle_stage"] != "MATURE":
                mps.at[j, "risk_level"] = "not_evaluated"
                continue
            low_level = pd.notna(row["relative_sales_ratio"]) and row["relative_sales_ratio"] < C.RISK_REL_SALES_TH
            down_trend = pd.notna(row["sales_excess_yoy"]) and row["sales_excess_yoy"] < 0
            reasons = []
            if low_level:
                reasons.append(f"relative_sales_ratio<{C.RISK_REL_SALES_TH}")
            if down_trend:
                reasons.append("sales_excess_yoy<0")
            if low_level and down_trend:
                mps.at[j, "risk_level"] = "high_risk"
                n_high += 1
            elif low_level or down_trend:
                mps.at[j, "risk_level"] = "watch"
                n_watch += 1
            if reasons:
                mps.at[j, "risk_reasons"] = ["Flag_OverCompetition_Zone", *reasons]
        alerts.append(_alert("Flag_OverCompetition_Zone", snap["period_key"], "AreaCategorySnapshot",
                             snap["snapshot_id"], regime_confidence=snap["regime_confidence"],
                             regime_streak=int(snap["regime_streak"]), ss_excess=round(snap["ss_excess"], 2),
                             high_risk_merchants=n_high, watch_merchants=n_watch))
    for i in acs.index[precursor]:
        acs.at[i, "alert_tags"] = [*acs.at[i, "alert_tags"], "OVER_COMPETITION_PRECURSOR"]
        snap = acs.loc[i]
        alerts.append(_alert("Flag_OverCompetition_Precursor", snap["period_key"], "AreaCategorySnapshot",
                             snap["snapshot_id"], ss_excess=round(snap["ss_excess"], 2)))
    return alerts


def rule_detect_cannibalization(comp_links: pd.DataFrame, mps: pd.DataFrame, acs: pd.DataFrame,
                                months: pd.DataFrame, brands: pd.DataFrame, merchants: pd.DataFrame) -> list[dict]:
    """§5.2 동일 브랜드 자기잠식 탐지. 쌍마다 처음 탐지된 기간에 한 번만 경보한다."""
    alerts = []
    cand = comp_links[comp_links["is_cannibal_candidate"].astype(bool)].drop_duplicates("pair_key")
    if cand.empty:
        return alerts
    t_of = dict(zip(months["month_start"].dt.to_period("M").astype(str), months["t"]))
    key_of_t = dict(zip(months["t"], months["period_key"]))
    end_of_t = dict(zip(months["t"], months["month_end"]))
    last_t = int(months["t"].max())
    mps_key = mps.set_index(["merchant_id", "t"])
    ss_growth = acs.set_index(["area_id", "category_id", "t"])["same_store_sales_growth_yoy"]
    brand_radius = brands.set_index("brand_id")["protection_radius_m"]
    m_brand = merchants.set_index("merchant_id")["brand_id"]

    for row in cand.itertuples():
        a_open, b_open = row.opened_date_i, row.opened_date_j
        if a_open <= b_open:
            incumbent, newcomer, new_open = row.source_id, row.target_id, b_open
        else:
            incumbent, newcomer, new_open = row.target_id, row.source_id, a_open
        open_key = new_open.to_period("M").strftime("%Y-%m")
        if open_key not in t_of:
            continue
        open_t = t_of[open_key]
        post_t = open_t + C.CANNIBAL_POST_MONTHS
        if post_t > last_t or (incumbent, post_t) not in mps_key.index or (incumbent, open_t) not in mps_key.index:
            continue
        # 탐지 시점: 사후 윈도우가 끝난 기간. 개업 후 LOOKBACK 개월 이내여야 한다.
        if (end_of_t[post_t] - new_open).days > C.CANNIBAL_LOOKBACK_MONTHS * 31:
            continue
        inc_open = mps_key.loc[(incumbent, open_t)]
        inc_post = mps_key.loc[(incumbent, post_t)]
        if inc_open["lifecycle_stage"] != "MATURE" or pd.isna(inc_post["sales_growth_yoy"]):
            continue
        area_g = ss_growth.get((inc_post["area_id"], inc_post["category_id"], post_t), np.nan)
        if pd.isna(area_g):
            continue
        excess = inc_post["sales_growth_yoy"] - area_g
        if excess <= C.CANNIBAL_EXCESS_TH:
            brand = m_brand[incumbent]
            radius = brand_radius.get(brand, np.nan)
            alerts.append(_alert(
                "Detect_SameBrand_Cannibalization", key_of_t[post_t], "Brand", brand,
                incumbent_merchant_id=incumbent, new_merchant_id=newcomer,
                new_opened_date=new_open.date(), distance_m=round(row.distance_m, 1),
                protection_radius_m=C.DEFAULT_PROTECTION_RADIUS_M if pd.isna(radius) else radius,
                incumbent_post_growth_yoy=round(inc_post["sales_growth_yoy"], 2),
                area_same_store_growth_yoy=round(area_g, 2), excess_decline_pp=round(excess, 2),
            ))
    return alerts


def rule_identify_anchor(acs: pd.DataFrame, mps: pd.DataFrame, syn_links: pd.DataFrame,
                         months: pd.DataFrame, affinity: pd.DataFrame) -> list[dict]:
    """§5.3 집적 시너지 앵커 후보 식별 (상관관계 기반 후보)."""
    alerts = []
    comp = affinity[affinity["relation_type"] == "COMPLEMENTARY"]
    comp_of: dict[str, set[str]] = {}
    for r in comp.itertuples():
        comp_of.setdefault(r.source_category_id, set()).add(r.target_category_id)
        comp_of.setdefault(r.target_category_id, set()).add(r.source_category_id)
    end_of_t = dict(zip(months["t"], months["month_end"]))
    density = acs.set_index(["area_id", "category_id", "t"])["density_pctl"]

    target = acs[(acs["market_regime"] == R.AGGLOMERATION)
                 & (acs["regime_confidence"].fillna(0) >= C.ALERT_MIN_CONFIDENCE)]
    for snap in target.itertuples():
        cats = {snap.category_id} | comp_of.get(snap.category_id, set())
        cand = mps[(mps["area_id"] == snap.area_id) & (mps["t"] == snap.t) & mps["category_id"].isin(cats)
                   & (mps["lifecycle_stage"] == "MATURE")]
        if cand.empty:
            continue
        cur = links_as_of(syn_links, end_of_t[snap.t])
        both = pd.concat([
            cur.rename(columns={"source_id": "merchant_id", "target_id": "other_id"}),
            cur.rename(columns={"target_id": "merchant_id", "source_id": "other_id"}),
        ])
        perf = mps[mps["t"] == snap.t][["merchant_id", "sales_excess_yoy"]].rename(
            columns={"merchant_id": "other_id", "sales_excess_yoy": "other_excess"})
        both = both[both["merchant_id"].isin(cand["merchant_id"])].merge(perf, on="other_id", how="left")
        both = both[both["other_excess"].notna()]
        uplift = both.groupby("merchant_id").apply(
            lambda g: np.average(g["other_excess"], weights=g["synergy_weight"]), include_groups=False
        ).rename("neighbor_uplift")
        c = cand[["merchant_id", "category_id", "synergy_degree"]].merge(uplift, on="merchant_id", how="left")
        c = c.dropna(subset=["neighbor_uplift"])
        if c.empty:
            continue
        top_deg = c["synergy_degree"] >= c["synergy_degree"].quantile(C.ANCHOR_TOP_PCTL)
        top_up = c["neighbor_uplift"] >= c["neighbor_uplift"].quantile(C.ANCHOR_TOP_PCTL)
        for a in c[top_deg & top_up].itertuples():
            recs = []
            for rc in sorted(comp_of.get(a.category_id, set())):
                pctl = density.get((snap.area_id, rc, snap.t), np.nan)
                if pd.isna(pctl) or pctl <= C.ANCHOR_RECOMMEND_MAX_PCTL:
                    recs.append(rc)
            alerts.append(_alert("Identify_Agglomeration_Anchor", snap.period_key, "Merchant", a.merchant_id,
                                 area_category_snapshot_id=snap.snapshot_id, category_id=a.category_id,
                                 synergy_degree=int(a.synergy_degree),
                                 neighbor_uplift=round(float(a.neighbor_uplift), 2),
                                 recommended_complementary_categories=recs,
                                 note="상관관계 기반 후보. 인과 검증은 v1.2"))
    return alerts


# ---------------------------------------------------------------------------
# 조립
# ---------------------------------------------------------------------------

def build_ontology(raw: dict[str, pd.DataFrame]) -> Ontology:
    raw = normalize_raw(raw)
    m = compute_all(raw)
    mps = _merchant_period_snapshots(m)
    acs = _area_category_snapshots(m)
    links = build_links(raw, m, mps, acs)

    alerts = []
    alerts += rule_flag_over_competition(acs, mps, links["IN_MARKET_STATE"])
    alerts += rule_detect_cannibalization(links["COMPETES_WITH"], mps, acs, m.months, raw["raw_brands"],
                                          raw["raw_merchants"])
    alerts += rule_identify_anchor(acs, mps, links["SYNERGIZES_WITH"], m.months, raw["raw_category_affinity"])
    alerts_df = pd.DataFrame(alerts, columns=["rule_id", "period_key", "target_type", "target_id", "details"])

    latest = mps.sort_values("t").groupby("merchant_id").tail(1).set_index("merchant_id")
    merchant = raw["raw_merchants"].copy()
    merchant["latest_snapshot_id"] = merchant["merchant_id"].map(latest["snapshot_id"])
    merchant["latest_risk_level"] = merchant["merchant_id"].map(latest["risk_level"])

    objects = {
        "TradeArea": raw["raw_trade_areas"],
        "Category": raw["raw_categories"],
        "Brand": raw["raw_brands"],
        "Merchant": merchant,
        "MerchantPeriodSnapshot": mps,
        "AreaCategorySnapshot": acs,
    }
    return Ontology(objects=objects, links=links, alerts=alerts_df, metrics=m)


def save_ontology(onto: Ontology, out_dir: Path) -> None:
    out_dir = Path(out_dir)
    (out_dir / "objects").mkdir(parents=True, exist_ok=True)
    (out_dir / "links").mkdir(parents=True, exist_ok=True)

    def _ser(df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        for col in df.columns:
            if df[col].dtype == object and df[col].map(lambda v: isinstance(v, list)).any():
                df[col] = df[col].map(lambda v: json.dumps(v, ensure_ascii=False) if isinstance(v, list) else v)
        return df

    for name, df in onto.objects.items():
        _ser(df).to_csv(out_dir / "objects" / f"{name}.csv", index=False)
    for name, df in onto.links.items():
        _ser(df).to_csv(out_dir / "links" / f"{name}.csv", index=False)
    onto.alerts.to_csv(out_dir / "alerts.csv", index=False)
    summary = {
        "objects": {k: len(v) for k, v in onto.objects.items()},
        "links": {k: len(v) for k, v in onto.links.items()},
        "alerts": onto.alerts["rule_id"].value_counts().to_dict(),
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2))


def main() -> None:
    ap = argparse.ArgumentParser(description="온톨로지 인스턴스 생성 및 규칙 실행")
    ap.add_argument("--raw", default="data/raw")
    ap.add_argument("--out", default="output")
    args = ap.parse_args()
    onto = build_ontology(load_raw(Path(args.raw)))
    save_ontology(onto, Path(args.out))
    print(json.dumps(json.loads((Path(args.out) / "summary.json").read_text()), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
