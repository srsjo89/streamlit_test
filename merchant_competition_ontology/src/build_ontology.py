"""온톨로지 객체·링크 인스턴스 생성과 액션 규칙 실행 (설계서 v1.2 §4, §5).

실행:
    python -m src.generate_sample_data --out data/raw
    python -m src.build_ontology --raw data/raw --out output
"""
from __future__ import annotations

import argparse
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from . import config as C
from . import regime as R
from .compute_metrics import MetricsResult, compute_all, haversine_m, links_as_of, load_raw, normalize_raw


@dataclass
class Ontology:
    objects: dict[str, pd.DataFrame]
    links: dict[str, pd.DataFrame]
    alerts: pd.DataFrame
    quality: dict
    metrics: MetricsResult = field(repr=False)


MPS_COLUMNS = [
    "snapshot_id", "merchant_id", "period_key", "t", "area_id",
    "category_id", "category_mid", "substitute_group_id",
    "sales_amount", "tx_count", "avg_ticket", "active_days", "sales_r3m",
    "tenure_months", "lifecycle_stage", "is_same_store",
    "effective_price_tier", "price_tier_source",
    "competitor_count_100m", "competitor_count_300m", "new_competitors_90d", "closed_competitors_90d",
    "structural_pressure_idx", "structural_synergy_idx", "synergy_degree",
    "competition_pressure_idx", "complement_synergy_idx", "coshop_degree", "pressure_observed_share",
    "relative_sales_ratio", "sales_growth_yoy", "sales_excess_yoy", "avg_ticket_yoy_pct",
    "unique_customer_est", "customers_r3m", "customer_growth_yoy", "customer_excess_yoy",
    "relative_customer_ratio", "spend_per_customer", "visits_per_customer", "new_customer_share",
    "repeat_customer_rate", "cross_shop_rate_competitor", "cross_shop_change_yoy", "cross_shop_rate_complement",
    "cross_shop_source",
    "area_category_snapshot_id", "rollup_snapshot_id", "risk_level", "risk_reasons",
]

ACS_COLUMNS = [
    "snapshot_id", "area_id", "category_level", "category_id", "category_mid", "category_major", "period_key", "t",
    "active_store_count", "same_store_count", "store_density_per_sqkm", "density_pctl",
    "opens_12m", "closes_12m", "net_store_growth_12m", "closure_rate_12m",
    "same_store_sales_growth_yoy", "same_store_median_growth_yoy", "all_store_sales_growth_yoy", "dilution_gap",
    "area_cat_sales_growth_pct", "avg_ticket_growth_yoy", "floating_pop_index", "floating_pop_growth_yoy",
    "unique_customers_dedup", "unique_customers_r3m", "customer_base_growth_yoy", "customers_per_store_growth_yoy",
    "same_store_customer_growth_yoy", "multi_homing_rate", "multi_homing_index", "multi_homing_change",
    "external_inflow_share", "customer_data_available",
    "baseline_scope", "base_same_store_growth", "base_demand_growth", "base_closure_rate_12m",
    "base_avg_ticket_growth", "base_floating_pop_growth", "base_same_store_customer_growth",
    "base_customer_base_growth", "base_multi_homing_change",
    "ss_excess", "demand_excess", "closure_excess", "ticket_excess", "customer_base_excess", "multi_homing_excess",
    "market_regime", "regime_confidence", "nearest_regime", "regime_streak", "insufficient_reasons",
    "regime_rule_trace", "alert_tags",
]

SHARES_COLUMNS = [
    "period_key", "shared_customers_r3m", "shared_same_day_r3m", "overlap_ratio_i", "overlap_ratio_j", "jaccard",
    "overlap_lift", "same_day_ratio", "same_day_lift", "nonsame_day_lift", "overlap_change_yoy",
    "overlap_months_observed", "overlap_factor", "coshop_factor", "distance_m",
    "category_id_i", "category_id_j", "category_pair_relation", "has_structural_link",
]


# ---------------------------------------------------------------------------
# 객체
# ---------------------------------------------------------------------------

def _merchant_period_snapshots(m: MetricsResult) -> pd.DataFrame:
    p = m.panel
    p = p[p["alive_end"] | (p["active_days"] > 0)].copy()
    p["snapshot_id"] = p["merchant_id"] + "__" + p["period_key"]
    p["repeat_customer_rate"] = p["repeat_customer_rate_r3m"]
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
    for k, v in (extra or {}).items():
        df[k] = v
    return df


def build_links(raw: dict[str, pd.DataFrame], m: MetricsResult, mps: pd.DataFrame, acs: pd.DataFrame) -> dict[str, pd.DataFrame]:
    allm = raw["raw_merchants_all"]
    mapped = raw["raw_merchants"]
    brands = raw["raw_brands"]
    areas = raw["raw_trade_areas"]
    cats = raw["raw_categories"]
    links: dict[str, pd.DataFrame] = {}
    links["LOCATED_IN"] = _temporal_master_link(allm, "area_id", "LOCATED_IN")
    links["BELONGS_TO_CATEGORY"] = _temporal_master_link(mapped, "category_id", "BELONGS_TO_CATEGORY", {
        "source_category_code": mapped.get("source_category_code"),
        "category_assignment": mapped["category_assignment"],
    })
    fr = allm.merge(brands[["brand_id", "is_franchise"]], on="brand_id", how="left")["is_franchise"]
    links["OPERATES_UNDER"] = _temporal_master_link(allm, "brand_id", "OPERATES_UNDER", {"is_franchise": fr.to_numpy()})
    b = brands[brands["category_id"].notna()]
    links["BRAND_CATEGORY"] = pd.DataFrame({"link_type": "BRAND_CATEGORY", "source_id": b["brand_id"],
                                            "target_id": b["category_id"]})

    ml = m.links
    links["COMPETES_WITH"] = ml[ml["link_type"] == "COMPETES_WITH"].drop(
        columns=["synergy_weight", "affinity_score"]).reset_index(drop=True)
    links["SYNERGIZES_WITH"] = ml[ml["link_type"] == "SYNERGIZES_WITH"][
        ["link_id", "link_type", "pair_key", "version", "source_id", "target_id", "valid_from", "valid_to",
         "distance_m", "category_id_i", "category_id_j", "category_pair_relation", "synergy_weight",
         "affinity_score"]].reset_index(drop=True)

    ov = m.overlap
    links["SHARES_CUSTOMERS_WITH"] = pd.concat([
        pd.DataFrame({"link_id": "SHA:" + ov["pair_key"] + ":" + ov["period_key"], "link_type": "SHARES_CUSTOMERS_WITH",
                      "pair_key": ov["pair_key"], "source_id": ov["merchant_id_i"], "target_id": ov["merchant_id_j"]}),
        ov[SHARES_COLUMNS],
    ], axis=1)

    aff = raw["raw_category_affinity"]
    comp = aff[aff["relation_type"] == "COMPLEMENTARY"].copy()
    ca = m.cat_affinity
    observed = {}
    if not ca.empty:
        latest = ca[ca["t"] == ca["t"].max()]
        for (a, bb), g in latest.groupby(["category_a", "category_b"]):
            observed[frozenset((a, bb))] = float(np.average(g["affinity_score_observed"], weights=g["n_pairs"]))
    links["COMPLEMENTARY_TO"] = pd.DataFrame({
        "link_type": "COMPLEMENTARY_TO", "source_id": comp["source_category_id"], "target_id": comp["target_category_id"],
        "affinity_score": comp["affinity_score"], "score_source": comp["score_source"],
        "affinity_score_observed": [observed.get(frozenset((s, t))) for s, t in
                                    zip(comp["source_category_id"], comp["target_category_id"])],
    })

    links["HAS_PERIOD_SNAPSHOT"] = pd.DataFrame({"link_type": "HAS_PERIOD_SNAPSHOT", "source_id": mps["merchant_id"],
                                                 "target_id": mps["snapshot_id"], "period_key": mps["period_key"]})
    known = set(acs["snapshot_id"])
    parts = []
    for col, level in (("area_category_snapshot_id", "minor"), ("rollup_snapshot_id", "mid")):
        x = mps[mps[col].isin(known)]
        parts.append(pd.DataFrame({"link_type": "IN_MARKET_STATE", "source_id": x["snapshot_id"],
                                   "target_id": x[col], "period_key": x["period_key"], "category_level": level}))
    links["IN_MARKET_STATE"] = pd.concat(parts, ignore_index=True)
    links["HAS_MARKET_STATE"] = pd.DataFrame({"link_type": "HAS_MARKET_STATE", "source_id": acs["area_id"],
                                              "target_id": acs["snapshot_id"], "period_key": acs["period_key"],
                                              "market_regime": acs["market_regime"]})
    minor = acs[acs["category_level"] == "minor"]
    mid = acs[acs["category_level"] == "mid"].merge(cats[["category_mid", "category_id"]].rename(
        columns={"category_id": "member_category_id"}), on="category_mid", how="left")
    links["OBSERVES_CATEGORY"] = pd.concat([
        pd.DataFrame({"link_type": "OBSERVES_CATEGORY", "source_id": minor["snapshot_id"],
                      "target_id": minor["category_id"], "period_key": minor["period_key"]}),
        pd.DataFrame({"link_type": "OBSERVES_CATEGORY", "source_id": mid["snapshot_id"],
                      "target_id": mid["member_category_id"], "period_key": mid["period_key"]}),
    ], ignore_index=True)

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

def _clean(v):
    if isinstance(v, float) and math.isnan(v):
        return None
    if isinstance(v, (np.floating,)):
        return None if np.isnan(v) else float(v)
    if isinstance(v, np.integer):
        return int(v)
    return v


def _alert(rule_id: str, period_key: str, target_type: str, target_id: str, severity: str = "warning",
           **details) -> dict:
    details = {k: _clean(v) for k, v in details.items()}
    return {"rule_id": rule_id, "period_key": period_key, "severity": severity, "target_type": target_type,
            "target_id": target_id, "details": json.dumps(details, ensure_ascii=False, default=str)}


def _r(x, nd=2):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), nd)


def rule_flag_over_competition(acs: pd.DataFrame, mps: pd.DataFrame, ims: pd.DataFrame) -> list[dict]:
    """§5.1 과열경쟁 상권 경보 + 소속 점포 위험 등급 갱신 (소분류 우선, 판정 불가 소분류만 롤업 적용)."""
    alerts = []
    zone = ((acs["market_regime"] == R.OVER_COMPETITION) & (acs["regime_streak"] >= C.ALERT_MIN_STREAK)
            & (acs["regime_confidence"].fillna(0) >= C.ALERT_MIN_CONFIDENCE))
    precursor = (acs["market_regime"] == R.TRANSITIONAL) & (acs["nearest_regime"] == R.OVER_COMPETITION)
    regime_of = acs.set_index("snapshot_id")["market_regime"]
    mps_idx = pd.Series(mps.index, index=mps["snapshot_id"])

    for i in acs.index[zone]:
        snap = acs.loc[i]
        acs.at[i, "alert_tags"] = [*acs.at[i, "alert_tags"], "OVER_COMPETITION_ZONE"]
        members = ims.loc[ims["target_id"] == snap["snapshot_id"], "source_id"]
        n_high = n_watch = 0
        for sid in members:
            j = mps_idx[sid]
            row = mps.loc[j]
            if snap["category_level"] == "mid" and regime_of.get(row["area_category_snapshot_id"]) != R.INSUFFICIENT_DATA:
                continue  # 소분류 판정이 가능한 점포는 롤업 경보를 적용하지 않는다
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
            # 고객 증거는 근거로만 추가 (등급을 직접 올리지 않음)
            if pd.notna(row["customer_excess_yoy"]) and row["customer_excess_yoy"] < 0:
                reasons.append("customer_excess_yoy<0")
            if pd.notna(row["cross_shop_change_yoy"]) and row["cross_shop_change_yoy"] >= C.CROSS_SHOP_RISE_TH:
                reasons.append(f"cross_shop_change_yoy>={C.CROSS_SHOP_RISE_TH}")
            if low_level and down_trend:
                mps.at[j, "risk_level"] = "high_risk"
                n_high += 1
            elif low_level or down_trend:
                mps.at[j, "risk_level"] = "watch"
                n_watch += 1
            if low_level or down_trend:
                mps.at[j, "risk_reasons"] = ["Flag_OverCompetition_Zone", *reasons]
        alerts.append(_alert("Flag_OverCompetition_Zone", snap["period_key"], "AreaCategorySnapshot",
                             snap["snapshot_id"], category_level=snap["category_level"],
                             regime_confidence=snap["regime_confidence"], regime_streak=int(snap["regime_streak"]),
                             ss_excess=_r(snap["ss_excess"]), customer_base_excess=_r(snap["customer_base_excess"]),
                             multi_homing_excess=_r(snap["multi_homing_excess"]),
                             high_risk_merchants=n_high, watch_merchants=n_watch))
    for i in acs.index[precursor]:
        acs.at[i, "alert_tags"] = [*acs.at[i, "alert_tags"], "OVER_COMPETITION_PRECURSOR"]
        snap = acs.loc[i]
        alerts.append(_alert("Flag_OverCompetition_Precursor", snap["period_key"], "AreaCategorySnapshot",
                             snap["snapshot_id"], severity="info", ss_excess=_r(snap["ss_excess"])))
    return alerts


def classify_cannibal_evidence(migration_ratio: float | None, customer_excess: float | None) -> str:
    """§5.2 고객 이동 증거 수준."""
    if migration_ratio is None or (isinstance(migration_ratio, float) and math.isnan(migration_ratio)):
        return "SALES_ONLY"
    cust_drop = customer_excess is not None and not math.isnan(customer_excess) and customer_excess <= C.CANNIBAL_EXCESS_TH
    if migration_ratio >= C.CANNIBAL_MIGRATION_TH and cust_drop:
        return "STRONG"
    if migration_ratio < C.CANNIBAL_MIGRATION_LOW:
        return "WEAK"
    return "MODERATE"


def rule_detect_cannibalization(comp_links: pd.DataFrame, mps: pd.DataFrame, acs: pd.DataFrame, overlap: pd.DataFrame,
                                months: pd.DataFrame, brands: pd.DataFrame, merchants: pd.DataFrame) -> list[dict]:
    """§5.2 동일 브랜드 자기잠식 탐지 + 고객 이동 증거. 쌍마다 처음 탐지된 기간에 한 번만 경보한다."""
    alerts = []
    cand = comp_links[comp_links["is_cannibal_candidate"].astype(bool)].drop_duplicates("pair_key")
    if cand.empty:
        return alerts
    t_of = dict(zip(months["period_key"], months["t"]))
    key_of_t = dict(zip(months["t"], months["period_key"]))
    end_of_t = dict(zip(months["t"], months["month_end"]))
    last_t = int(months["t"].max())
    mps_key = mps.set_index(["merchant_id", "t"])
    minor = acs[acs["category_level"] == "minor"].set_index(["area_id", "category_id", "t"])
    ov = overlap.set_index(["pair_key", "t"]) if not overlap.empty else None
    brand_radius = brands.set_index("brand_id")["protection_radius_m"]
    m_brand = merchants.set_index("merchant_id")["brand_id"]

    for row in cand.itertuples():
        if row.opened_date_i <= row.opened_date_j:
            incumbent, newcomer, new_open = row.source_id, row.target_id, row.opened_date_j
        else:
            incumbent, newcomer, new_open = row.target_id, row.source_id, row.opened_date_i
        open_t = t_of.get(new_open.to_period("M").strftime("%Y-%m"))
        if open_t is None:
            continue
        post_t = open_t + C.CANNIBAL_POST_MONTHS
        if post_t > last_t or (incumbent, post_t) not in mps_key.index or (incumbent, open_t) not in mps_key.index:
            continue
        if (end_of_t[post_t] - new_open).days > C.CANNIBAL_LOOKBACK_MONTHS * 31:
            continue
        inc_open, inc_post = mps_key.loc[(incumbent, open_t)], mps_key.loc[(incumbent, post_t)]
        if inc_open["lifecycle_stage"] != "MATURE" or pd.isna(inc_post["sales_growth_yoy"]):
            continue
        key = (inc_post["area_id"], inc_post["category_id"], post_t)
        if key not in minor.index:
            continue
        area = minor.loc[key]
        excess = inc_post["sales_growth_yoy"] - area["same_store_sales_growth_yoy"]
        if pd.isna(excess) or excess > C.CANNIBAL_EXCESS_TH:
            continue
        # 고객 이동 증거
        migration = math.nan
        if ov is not None and (row.pair_key, post_t) in ov.index and (incumbent, post_t - 12) in mps_key.index:
            shared = ov.loc[(row.pair_key, post_t), "shared_customers_r3m"]
            prev_cust = mps_key.loc[(incumbent, post_t - 12), "customers_r3m"]
            if pd.notna(shared) and pd.notna(prev_cust) and prev_cust > 0:
                migration = float(shared / prev_cust)
        cust_excess = inc_post["customer_growth_yoy"] - area["same_store_customer_growth_yoy"]
        evidence = classify_cannibal_evidence(migration, float(cust_excess) if pd.notna(cust_excess) else math.nan)
        brand = m_brand[incumbent]
        radius = brand_radius.get(brand, np.nan)
        alerts.append(_alert(
            "Detect_SameBrand_Cannibalization", key_of_t[post_t], "Brand", brand,
            severity="info" if evidence == "WEAK" else "warning",
            incumbent_merchant_id=incumbent, new_merchant_id=newcomer, new_opened_date=new_open.date(),
            distance_m=_r(row.distance_m, 1),
            protection_radius_m=C.DEFAULT_PROTECTION_RADIUS_M if pd.isna(radius) else radius,
            incumbent_post_growth_yoy=_r(inc_post["sales_growth_yoy"]),
            area_same_store_growth_yoy=_r(area["same_store_sales_growth_yoy"]), excess_decline_pp=_r(excess),
            migration_ratio=_r(migration, 3), customer_excess_pp=_r(cust_excess), evidence_level=evidence,
        ))
    return alerts


def rule_identify_anchor(acs: pd.DataFrame, mps: pd.DataFrame, syn_links: pd.DataFrame, overlap: pd.DataFrame,
                         cat_affinity: pd.DataFrame, months: pd.DataFrame, affinity: pd.DataFrame,
                         areas: pd.DataFrame) -> list[dict]:
    """§5.3 집적 시너지 앵커 후보 (상관관계 기반 후보)."""
    alerts = []
    comp_of: dict[str, set[str]] = {}
    for r in affinity[affinity["relation_type"] == "COMPLEMENTARY"].itertuples():
        comp_of.setdefault(r.source_category_id, set()).add(r.target_category_id)
        comp_of.setdefault(r.target_category_id, set()).add(r.source_category_id)
    end_of_t = dict(zip(months["t"], months["month_end"]))
    density = acs[acs["category_level"] == "minor"].set_index(["area_id", "category_id", "t"])["density_pctl"]
    region_of = areas.set_index("area_id")["parent_region_id"]
    has_overlap = not overlap.empty

    target = acs[(acs["market_regime"] == R.AGGLOMERATION) & (acs["category_level"] == "minor")
                 & (acs["regime_confidence"].fillna(0) >= C.ALERT_MIN_CONFIDENCE)]
    for snap in target.itertuples():
        cats = {snap.category_id} | comp_of.get(snap.category_id, set())
        cand = mps[(mps["area_id"] == snap.area_id) & (mps["t"] == snap.t) & mps["category_id"].isin(cats)
                   & (mps["lifecycle_stage"] == "MATURE")]
        if cand.empty:
            continue
        cur = links_as_of(syn_links, end_of_t[snap.t])
        if has_overlap:
            fac = overlap[overlap["t"] == snap.t][["pair_key", "coshop_factor"]]
            cur = cur.merge(fac, on="pair_key", how="left")
        else:
            cur = cur.assign(coshop_factor=np.nan)
        cur = cur.assign(w=cur["synergy_weight"] * cur["coshop_factor"].fillna(1.0))
        both = pd.concat([
            cur.rename(columns={"source_id": "merchant_id", "target_id": "other_id"}),
            cur.rename(columns={"target_id": "merchant_id", "source_id": "other_id"}),
        ])
        perf = mps[mps["t"] == snap.t][["merchant_id", "sales_excess_yoy"]].rename(
            columns={"merchant_id": "other_id", "sales_excess_yoy": "other_excess"})
        both = both[both["merchant_id"].isin(cand["merchant_id"])].merge(perf, on="other_id", how="left")
        both = both[both["other_excess"].notna() & (both["w"] > 0)]
        if both.empty:
            continue
        both["wx"] = both["w"] * both["other_excess"]
        sums = both.groupby("merchant_id")[["wx", "w"]].sum()
        uplift = (sums["wx"] / sums["w"]).rename("neighbor_uplift")
        c = cand[["merchant_id", "category_id", "synergy_degree", "coshop_degree", "cross_shop_rate_complement"]]
        c = c.merge(uplift, on="merchant_id", how="inner")
        if c.empty:
            continue
        use_obs = has_overlap and c["coshop_degree"].notna().any()
        c["degree"] = c["coshop_degree"] if use_obs else c["synergy_degree"]
        top = (c["degree"] >= c["degree"].quantile(C.ANCHOR_TOP_PCTL)) & (
            c["neighbor_uplift"] >= c["neighbor_uplift"].quantile(C.ANCHOR_TOP_PCTL))
        observed_comp = set()
        if not cat_affinity.empty:
            ca = cat_affinity[(cat_affinity["t"] == snap.t) & (cat_affinity["parent_region_id"] == region_of[snap.area_id])
                              & (cat_affinity["suggested_relation"] == "COMPLEMENTARY")]
            observed_comp = {(a, b) for a, b in zip(ca["category_a"], ca["category_b"])}
        for a in c[top].itertuples():
            partners = set(comp_of.get(a.category_id, set()))
            partners |= {y if x == a.category_id else x for x, y in observed_comp if a.category_id in (x, y)}
            recs = []
            for rc in sorted(partners):
                pctl = density.get((snap.area_id, rc, snap.t), np.nan)
                if pd.isna(pctl) or pctl <= C.ANCHOR_RECOMMEND_MAX_PCTL:
                    recs.append(rc)
            alerts.append(_alert("Identify_Agglomeration_Anchor", snap.period_key, "Merchant", a.merchant_id,
                                 severity="info", area_category_snapshot_id=snap.snapshot_id,
                                 category_id=a.category_id, degree_basis="coshop" if use_obs else "structural",
                                 degree=int(a.degree), neighbor_uplift=_r(a.neighbor_uplift),
                                 anchor_inflow=_r(a.cross_shop_rate_complement, 3),
                                 recommended_complementary_categories=recs,
                                 note="상관관계 기반 후보. 인과 검증은 이월 항목"))
    return alerts


def rule_discover_category_relation(cat_affinity: pd.DataFrame, shares: pd.DataFrame,
                                    merchant_region: pd.Series) -> list[dict]:
    """§5.4 관측 친화도와 마스터 관계가 연속해서 어긋나는 업종 조합을 갱신 후보로 보고한다.

    unlinked_signal_pairs: 구조 링크(경쟁/시너지)가 없는데 제안 관계의 신호를 보이는 점포 쌍 수
    (SUBSTITUTE → nonsame_day_lift ≥ ALTERNATION_LIFT_TH, COMPLEMENTARY → same_day_lift ≥ COSHOP_LIFT_TH).
    """
    alerts = []
    if cat_affinity.empty:
        return alerts
    ca = cat_affinity.sort_values(["parent_region_id", "category_a", "category_b", "t"]).copy()
    ca["mismatch"] = ((ca["suggested_relation"] != "NONE") & (ca["suggested_relation"] != ca["master_relation"])
                      & (ca["n_pairs"] >= C.MIN_PAIRS_FOR_RELATION))
    g = ca.groupby(["parent_region_id", "category_a", "category_b"], sort=False)
    brk = (~ca["mismatch"]) | (ca["suggested_relation"] != g["suggested_relation"].shift(1)) | (ca["t"] - g["t"].shift(1) != 1)
    ca["streak"] = ca.groupby(brk.cumsum()).cumcount() + 1
    ca.loc[~ca["mismatch"], "streak"] = 0
    hits = ca[ca["streak"] == C.RELATION_STABLE_MONTHS]

    s = shares[~shares["has_structural_link"].astype(bool)].copy() if not shares.empty else pd.DataFrame()
    if not s.empty:
        s["parent_region_id"] = s["source_id"].map(merchant_region)
        lo = np.where(s["category_id_i"] < s["category_id_j"], s["category_id_i"], s["category_id_j"])
        hi = np.where(s["category_id_i"] < s["category_id_j"], s["category_id_j"], s["category_id_i"])
        s["category_a"], s["category_b"] = lo, hi
        s = s.set_index(["parent_region_id", "category_a", "category_b", "period_key"]).sort_index()
    for r in hits.itertuples():
        n_signal = 0
        key = (r.parent_region_id, r.category_a, r.category_b, r.period_key)
        if not s.empty and key in s.index:
            x = s.loc[key]
            if r.suggested_relation == "SUBSTITUTE":
                n_signal = int((x["nonsame_day_lift"] >= C.ALTERNATION_LIFT_TH).sum())
            else:
                n_signal = int((x["same_day_lift"] >= C.COSHOP_LIFT_TH).sum())
        master = r.master_relation if isinstance(r.master_relation, str) else "NONE"
        alerts.append(_alert("Discover_Category_Relation", r.period_key, "CategoryPair",
                             f"{r.category_a}|{r.category_b}", severity="info",
                             parent_region_id=r.parent_region_id, suggested_relation=r.suggested_relation,
                             master_relation=master, coshop_lift=_r(r.coshop_lift_cat),
                             alternation_lift=_r(r.alternation_lift_cat),
                             affinity_score_observed=_r(r.affinity_score_observed, 3), n_pairs=int(r.n_pairs),
                             stable_months=int(r.streak), unlinked_signal_pairs=n_signal,
                             action="업종 관계 마스터 갱신 후보 (자동 반영하지 않음)"))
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
    alerts += rule_detect_cannibalization(links["COMPETES_WITH"], mps, acs, m.overlap, m.months, raw["raw_brands"],
                                          raw["raw_merchants"])
    alerts += rule_identify_anchor(acs, mps, links["SYNERGIZES_WITH"], m.overlap, m.cat_affinity, m.months,
                                   raw["raw_category_affinity"], raw["raw_trade_areas"])
    region = raw["raw_merchants"].merge(raw["raw_trade_areas"][["area_id", "parent_region_id"]], on="area_id")
    alerts += rule_discover_category_relation(m.cat_affinity, links["SHARES_CUSTOMERS_WITH"],
                                              region.set_index("merchant_id")["parent_region_id"])
    alerts_df = pd.DataFrame(alerts, columns=["rule_id", "period_key", "severity", "target_type", "target_id", "details"])

    latest = mps.sort_values("t").groupby("merchant_id").tail(1).set_index("merchant_id")
    merchant = raw["raw_merchants_all"].copy()
    merchant["latest_snapshot_id"] = merchant["merchant_id"].map(latest["snapshot_id"])
    merchant["latest_risk_level"] = merchant["merchant_id"].map(latest["risk_level"])

    allm = raw["raw_merchants_all"]
    quality = {
        "merchants_total": int(len(allm)),
        "category_assignment": allm["category_assignment"].value_counts().to_dict(),
        "unmapped_source_codes": allm.loc[allm["category_assignment"] == "UNMAPPED", "source_category_code"]
        .value_counts().to_dict() if "source_category_code" in allm else {},
        "customer_data_available": bool(not m.overlap.empty),
        "overlap_pairs_observed": int(m.overlap["pair_key"].nunique()) if not m.overlap.empty else 0,
    }
    objects = {
        "TradeArea": raw["raw_trade_areas"],
        "Category": raw["raw_categories"],
        "Brand": raw["raw_brands"],
        "Merchant": merchant,
        "MerchantPeriodSnapshot": mps,
        "AreaCategorySnapshot": acs,
    }
    return Ontology(objects=objects, links=links, alerts=alerts_df, quality=quality, metrics=m)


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
    onto.metrics.cat_affinity.to_csv(out_dir / "category_affinity_observed.csv", index=False)
    summary = {
        "objects": {k: len(v) for k, v in onto.objects.items()},
        "links": {k: len(v) for k, v in onto.links.items()},
        "alerts": onto.alerts["rule_id"].value_counts().to_dict(),
        "quality": onto.quality,
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str))


def main() -> None:
    ap = argparse.ArgumentParser(description="온톨로지 인스턴스 생성 및 규칙 실행")
    ap.add_argument("--raw", default="data/raw")
    ap.add_argument("--out", default="output")
    args = ap.parse_args()
    onto = build_ontology(load_raw(Path(args.raw)))
    save_ontology(onto, Path(args.out))
    print((Path(args.out) / "summary.json").read_text())


if __name__ == "__main__":
    main()
