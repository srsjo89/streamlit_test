"""가맹점 쌍 관측 고객 지표와 업종 간 관측 친화도 (설계서 v1.2 §3.2, §3.3).

정의 (월 단위, 점포 i·j, 상권 전체 고유 고객 U, 공유 고객 s, 같은 날 공유 고객 s_d):
  expected_shared   = u_i × u_j / U
  p_day             = 상권·월 단위로 합산한 같은 날 공유 비중 Σs_d / Σs (공유 고객의 방문이 같은 날 겹칠 '보통' 확률)
  expected_same_day = expected_shared × p_day
  overlap_lift      = s / expected_shared
  same_day_lift     = s_d / expected_same_day
  nonsame_day_lift  = (s − s_d) / (expected_shared − expected_same_day)
R3M 값은 관측된 달의 월별 지표 평균이다 (고유 고객은 월을 더할 수 없으므로).
마스킹된 셀은 0이 아니라 결측으로 다루며, 관측된 달이 없으면 보정 계수는 1.0 이다.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import config as C

RELATION_ORDER = ["EXACT", "SUBSTITUTE_GROUP", "COMPLEMENTARY", "OTHER"]

OVERLAP_COLUMNS = [
    "pair_key", "merchant_id_i", "merchant_id_j", "t", "period_key",
    "shared_customers_r3m", "shared_same_day_r3m", "overlap_ratio_i", "overlap_ratio_j", "jaccard",
    "overlap_lift", "same_day_ratio", "same_day_lift", "nonsame_day_lift", "overlap_change_yoy",
    "overlap_months_observed", "overlap_factor", "coshop_factor",
    "distance_m", "area_id_i", "parent_region_id", "category_id_i", "category_id_j",
    "category_pair_relation", "has_structural_link",
]


def _ordered(a: pd.Series, b: pd.Series) -> tuple[np.ndarray, np.ndarray]:
    """두 문자열 열을 (작은 값, 큰 값) 순으로 정렬 (벡터화)."""
    av, bv = a.astype(str).to_numpy(), b.astype(str).to_numpy()
    swap = av > bv
    return np.where(swap, bv, av), np.where(swap, av, bv)


def category_pair_relation(cat_i: pd.Series, cat_j: pd.Series, categories: pd.DataFrame,
                           affinity: pd.DataFrame) -> pd.Series:
    """EXACT / SUBSTITUTE_GROUP / COMPLEMENTARY / OTHER (앞의 것 우선)."""
    sg = categories.set_index("category_id")["substitute_group_id"]
    comp = affinity[affinity["relation_type"] == "COMPLEMENTARY"]
    comp_keys = {frozenset((a, b)) for a, b in zip(comp["source_category_id"], comp["target_category_id"])}
    exact = cat_i.to_numpy() == cat_j.to_numpy()
    same_sg = cat_i.map(sg).to_numpy() == cat_j.map(sg).to_numpy()
    is_comp = np.array([frozenset((a, b)) in comp_keys for a, b in zip(cat_i, cat_j)], dtype=bool)
    return pd.Series(
        np.select([exact, same_sg, is_comp], ["EXACT", "SUBSTITUTE_GROUP", "COMPLEMENTARY"], default="OTHER"),
        index=cat_i.index,
    )


def _r3m_mean(grid: pd.DataFrame, col: str) -> pd.Series:
    """pair_key·t 순으로 정렬된 완전 격자에서 관측된 달만의 3개월 평균."""
    g = grid.groupby("pair_key", sort=False)[col]
    v = grid[col]
    total = v.fillna(0) + g.shift(1).fillna(0) + g.shift(2).fillna(0)
    cnt = v.notna().astype(int) + g.shift(1).notna().astype(int) + g.shift(2).notna().astype(int)
    return (total / cnt.replace(0, np.nan)).where(cnt > 0)


def build_monthly_overlap(raw: dict[str, pd.DataFrame], panel: pd.DataFrame, months: pd.DataFrame) -> pd.DataFrame:
    """월별 쌍 지표 (마스킹·무효 행은 지표가 NaN)."""
    ov = raw.get("raw_merchant_pair_customer_overlap")
    if ov is None or ov.empty:
        return pd.DataFrame()
    m = raw["raw_merchants"].merge(
        raw["raw_trade_areas"][["area_id", "parent_region_id"]], on="area_id", how="left"
    )[["merchant_id", "area_id", "parent_region_id", "category_id", "lat", "lon"]]
    ov = ov.copy()
    ov["merchant_id_i"], ov["merchant_id_j"] = _ordered(ov["merchant_id_a"], ov["merchant_id_b"])
    ov["period_key"] = ov["period_key"].astype(str)
    known = set(m["merchant_id"])
    ov = ov[ov["merchant_id_i"].isin(known) & ov["merchant_id_j"].isin(known)]  # UNMAPPED 점포 제외
    ov = ov.merge(months[["period_key", "t"]], on="period_key", how="inner")

    u = panel[["merchant_id", "t", "unique_customer_est"]]
    ov = ov.merge(u.rename(columns={"merchant_id": "merchant_id_i", "unique_customer_est": "u_i"}),
                  on=["merchant_id_i", "t"], how="left")
    ov = ov.merge(u.rename(columns={"merchant_id": "merchant_id_j", "unique_customer_est": "u_j"}),
                  on=["merchant_id_j", "t"], how="left")
    ov = ov.merge(m.add_suffix("_i"), on="merchant_id_i", how="left")
    ov = ov.merge(m[["merchant_id", "category_id", "lat", "lon"]].add_suffix("_j"), on="merchant_id_j", how="left")
    env = raw["raw_area_period_metrics"]
    if "area_unique_customers" in env:
        ov = ov.merge(env[["area_id", "period_key", "area_unique_customers"]].rename(
            columns={"area_id": "area_id_i", "area_unique_customers": "U"}), on=["area_id_i", "period_key"], how="left")
    else:
        ov["U"] = np.nan

    s = pd.to_numeric(ov["shared_customers"], errors="coerce")
    sd = pd.to_numeric(ov["shared_customers_same_day"], errors="coerce")
    if "is_suppressed" in ov:
        sup = ov["is_suppressed"].astype(str).str.lower().isin(["true", "1"])
        s, sd = s.mask(sup), sd.mask(sup)
    valid = s.notna() & (ov["u_i"] > 0) & (ov["u_j"] > 0) & (ov["U"] > 0)
    ov["s"], ov["sd"] = s.where(valid), sd.where(valid)
    ov["exp_shared"] = (ov["u_i"] * ov["u_j"] / ov["U"]).where(valid)
    pooled = ov[valid].groupby(["area_id_i", "t"])[["sd", "s"]].sum()
    p_day = (pooled["sd"] / pooled["s"].replace(0, np.nan)).rename("p_day")
    ov = ov.merge(p_day, left_on=["area_id_i", "t"], right_index=True, how="left")
    ov["exp_same"] = ov["exp_shared"] * ov["p_day"]

    ov["m_ratio_i"] = ov["s"] / ov["u_i"]
    ov["m_ratio_j"] = ov["s"] / ov["u_j"]
    ov["m_jaccard"] = ov["s"] / (ov["u_i"] + ov["u_j"] - ov["s"])
    ov["m_lift"] = ov["s"] / ov["exp_shared"]
    ov["m_same_ratio"] = ov["sd"] / ov["s"].replace(0, np.nan)
    ov["m_same_lift"] = ov["sd"] / ov["exp_same"].replace(0, np.nan)
    ov["m_nonsame_lift"] = (ov["s"] - ov["sd"]) / (ov["exp_shared"] - ov["exp_same"]).replace(0, np.nan)
    ov["pair_key"] = ov["merchant_id_i"] + "|" + ov["merchant_id_j"]
    from .compute_metrics import haversine_m
    ov["distance_m"] = haversine_m(ov["lat_i"], ov["lon_i"], ov["lat_j"], ov["lon_j"])
    return ov


def compute_pair_overlap(raw: dict[str, pd.DataFrame], monthly: pd.DataFrame, months: pd.DataFrame,
                         structural_keys: set[str]) -> pd.DataFrame:
    if monthly.empty:
        return pd.DataFrame(columns=OVERLAP_COLUMNS)
    static = monthly.drop_duplicates("pair_key").set_index("pair_key")[
        ["merchant_id_i", "merchant_id_j", "distance_m", "area_id_i", "parent_region_id_i",
         "category_id_i", "category_id_j"]]
    keys = static.index
    grid = pd.MultiIndex.from_product([keys, months["t"]], names=["pair_key", "t"]).to_frame(index=False)
    cols = ["s", "sd", "m_ratio_i", "m_ratio_j", "m_jaccard", "m_lift", "m_same_ratio", "m_same_lift",
            "m_nonsame_lift"]
    grid = grid.merge(monthly[["pair_key", "t", *cols]], on=["pair_key", "t"], how="left")
    grid = grid.sort_values(["pair_key", "t"]).reset_index(drop=True)

    out = grid[["pair_key", "t"]].copy()
    names = {"s": "shared_customers_r3m", "sd": "shared_same_day_r3m", "m_ratio_i": "overlap_ratio_i",
             "m_ratio_j": "overlap_ratio_j", "m_jaccard": "jaccard", "m_lift": "overlap_lift",
             "m_same_ratio": "same_day_ratio", "m_same_lift": "same_day_lift", "m_nonsame_lift": "nonsame_day_lift"}
    for src, dst in names.items():
        out[dst] = _r3m_mean(grid, src)
    g = grid.groupby("pair_key", sort=False)["s"]
    out["overlap_months_observed"] = (grid["s"].notna().astype(int) + g.shift(1).notna().astype(int)
                                      + g.shift(2).notna().astype(int))
    out["overlap_change_yoy"] = (out["jaccard"] - out.groupby("pair_key")["jaccard"].shift(12)) * 100
    out = out[out["overlap_months_observed"] > 0].copy()

    out["overlap_factor"] = (out["nonsame_day_lift"] / C.OVERLAP_LIFT_REF).clip(
        C.OVERLAP_FACTOR_MIN, C.OVERLAP_FACTOR_MAX).fillna(1.0)
    out["coshop_factor"] = (out["same_day_lift"] / C.COSHOP_LIFT_REF).clip(
        C.OVERLAP_FACTOR_MIN, C.OVERLAP_FACTOR_MAX).fillna(1.0)
    out = out.join(static, on="pair_key").rename(columns={"parent_region_id_i": "parent_region_id"})
    out = out.merge(months[["t", "period_key"]], on="t", how="left")
    out["category_pair_relation"] = category_pair_relation(
        out["category_id_i"], out["category_id_j"], raw["raw_categories"], raw["raw_category_affinity"])
    out["has_structural_link"] = out["pair_key"].isin(structural_keys)
    return out[OVERLAP_COLUMNS].reset_index(drop=True)


def compute_category_affinity_observed(raw: dict[str, pd.DataFrame], monthly: pd.DataFrame,
                                       months: pd.DataFrame) -> pd.DataFrame:
    """권역 × 업종 조합 × 기간의 관측 친화도와 관계 제안 (서로 다른 업종 쌍만)."""
    cols = ["parent_region_id", "category_a", "category_b", "t", "period_key", "n_pairs",
            "coshop_lift_cat", "alternation_lift_cat", "affinity_score_observed", "suggested_relation",
            "master_relation"]
    if monthly.empty:
        return pd.DataFrame(columns=cols)
    x = monthly[monthly["s"].notna() & monthly["exp_same"].notna()
                & (monthly["category_id_i"] != monthly["category_id_j"])].copy()
    x["category_a"], x["category_b"] = _ordered(x["category_id_i"], x["category_id_j"])
    x["s_non"] = x["s"] - x["sd"]
    x["exp_non"] = x["exp_shared"] - x["exp_same"]
    keep = ["parent_region_id_i", "category_a", "category_b", "pair_key", "s", "sd", "s_non",
            "exp_same", "exp_non"]
    # 각 월의 행이 t, t+1, t+2 윈도우에 기여하도록 복제해 R3M 합산
    parts = [x[keep].assign(t=x["t"] + k) for k in range(3)]
    w = pd.concat(parts, ignore_index=True)
    w = w[w["t"] <= months["t"].max()]
    agg = w.groupby(["parent_region_id_i", "category_a", "category_b", "t"]).agg(
        n_pairs=("pair_key", "nunique"), sd=("sd", "sum"), s_non=("s_non", "sum"),
        exp_same=("exp_same", "sum"), exp_non=("exp_non", "sum"),
    ).reset_index().rename(columns={"parent_region_id_i": "parent_region_id"})
    agg["coshop_lift_cat"] = agg["sd"] / agg["exp_same"].replace(0, np.nan)
    agg["alternation_lift_cat"] = agg["s_non"] / agg["exp_non"].replace(0, np.nan)
    agg["affinity_score_observed"] = 1 - np.exp(-np.maximum(agg["coshop_lift_cat"] - 1, 0))
    co = agg["coshop_lift_cat"] >= C.COSHOP_LIFT_TH
    alt = agg["alternation_lift_cat"] >= C.ALTERNATION_LIFT_TH
    agg["suggested_relation"] = np.select([co & ~alt, alt & ~co], ["COMPLEMENTARY", "SUBSTITUTE"], default="NONE")

    aff = raw["raw_category_affinity"]
    master = {}
    for r in aff.itertuples():
        master[frozenset((r.source_category_id, r.target_category_id))] = r.relation_type
    agg["master_relation"] = [master.get(frozenset((a, b))) for a, b in zip(agg["category_a"], agg["category_b"])]
    agg = agg.merge(months[["t", "period_key"]], on="t", how="left")
    return agg[cols]
