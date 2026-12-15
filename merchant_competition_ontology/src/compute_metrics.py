"""중간 집계 지표 산출 (설계서 v1.2 §3).

산출물 (MetricsResult)
  - months        : 기간 규약 (§3.0)
  - panel         : MerchantPeriodSnapshot 원천. 생애주기·동일점포·가격대·노출도·매출/고객 성과 (§3.4, §3.5)
  - pairs         : 가맹점 쌍 구조 관계 플래그 (§3.1)
  - links         : COMPETES_WITH / SYNERGIZES_WITH 링크 (SCD Type 2, §4.3)
  - overlap       : 가맹점 쌍 관측 고객 지표 = SHARES_CUSTOMERS_WITH 원천 (§3.2)
  - cat_affinity  : 업종 간 관측 친화도 (§3.3)
  - area_cat      : 상권×업종 스냅샷 (소분류 + 중분류 롤업) + 기준선 + 국면 (§3.6, §3.7)
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from . import config as C
from . import regime as R
from .customer_overlap import (build_monthly_overlap, category_pair_relation, compute_category_affinity_observed,
                               compute_pair_overlap)

RAW_TABLES = [
    "raw_trade_areas",
    "raw_categories",
    "raw_category_affinity",
    "raw_brands",
    "raw_merchants",
    "raw_merchant_period_metrics",
    "raw_area_period_metrics",
]
OPTIONAL_TABLES = [
    "raw_category_code_map",
    "raw_area_category_customers",
    "raw_merchant_pair_customer_overlap",
]
OPTIONAL_METRIC_COLUMNS = ["new_customer_est", "cross_shop_rate_competitor", "cross_shop_rate_complement"]
CATEGORY_ATTRS = ["category_major", "category_mid", "category_minor", "substitute_group_id"]


# ---------------------------------------------------------------------------
# 입출력 / 공통
# ---------------------------------------------------------------------------

def load_raw(raw_dir: Path) -> dict[str, pd.DataFrame]:
    raw_dir = Path(raw_dir)
    raw = {name: pd.read_csv(raw_dir / f"{name}.csv") for name in RAW_TABLES}
    for name in OPTIONAL_TABLES:
        p = raw_dir / f"{name}.csv"
        if p.exists():
            raw[name] = pd.read_csv(p)
    return normalize_raw(raw)


def assign_categories(merchants: pd.DataFrame, code_map: pd.DataFrame | None) -> pd.DataFrame:
    """§2.3/§2.6 원천 업종코드 → 분석 업종. MANUAL 보정이 우선, 모호(ambiguous)·미등록 코드는 UNMAPPED."""
    m = merchants.copy()
    given = m["category_id"] if "category_id" in m else pd.Series(np.nan, index=m.index)
    assign = m["category_assignment"] if "category_assignment" in m else pd.Series(np.nan, index=m.index)
    manual = (assign == "MANUAL") & given.notna()
    if code_map is None or "source_category_code" not in m:
        m["category_id"] = given
        m["category_assignment"] = np.where(manual, "MANUAL", np.where(given.notna(), "MAPPED", "UNMAPPED"))
        return m
    ok = code_map[(code_map["mapping_confidence"] != "ambiguous") & code_map["category_id"].notna()]
    lookup = {(s, c): cat for s, c, cat in zip(ok["source_system"], ok["source_category_code"], ok["category_id"])}
    system = m["source_system"] if "source_system" in m else pd.Series("", index=m.index)
    mapped = pd.Series([lookup.get((s, c)) for s, c in zip(system, m["source_category_code"])], index=m.index)
    m["category_id"] = np.where(manual, given, mapped)
    m["category_id"] = m["category_id"].where(pd.notna(m["category_id"]), None)
    m["category_assignment"] = np.where(manual, "MANUAL", np.where(mapped.notna(), "MAPPED", "UNMAPPED"))
    return m


def normalize_raw(raw: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """타입 정리, 업종 매핑, 선택 컬럼 보강. 여러 번 호출해도 결과가 같다."""
    raw = {k: v.copy() for k, v in raw.items()}
    src = raw.get("raw_merchants_all", raw["raw_merchants"]).copy()
    src = src.drop(columns=[c for c in CATEGORY_ATTRS if c in src], errors="ignore")
    src["opened_date"] = pd.to_datetime(src["opened_date"])
    src["closed_date"] = pd.to_datetime(src["closed_date"])
    allm = assign_categories(src, raw.get("raw_category_code_map"))
    allm = allm.merge(raw["raw_categories"][["category_id", *CATEGORY_ATTRS]], on="category_id", how="left")
    raw["raw_merchants_all"] = allm
    raw["raw_merchants"] = allm[allm["category_assignment"] != "UNMAPPED"].reset_index(drop=True)

    b = raw["raw_brands"]
    b["is_franchise"] = b["is_franchise"].astype(str).str.lower().isin(["true", "1"])
    b["protection_radius_m"] = pd.to_numeric(b["protection_radius_m"], errors="coerce")
    if "score_source" not in raw["raw_category_affinity"]:
        raw["raw_category_affinity"]["score_source"] = "EXPERT"
    for key in ("raw_merchant_period_metrics", "raw_area_period_metrics", "raw_area_category_customers",
                "raw_merchant_pair_customer_overlap"):
        if key in raw and not raw[key].empty:
            raw[key]["period_key"] = raw[key]["period_key"].astype(str)
    met = raw["raw_merchant_period_metrics"]
    for c in OPTIONAL_METRIC_COLUMNS:
        if c not in met:
            met[c] = np.nan
    return raw


def haversine_m(lat1, lon1, lat2, lon2):
    r = 6_371_000.0
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dphi = p2 - p1
    dl = np.radians(lon2) - np.radians(lon1)
    a = np.sin(dphi / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return 2 * r * np.arcsin(np.sqrt(a))


def build_month_table(metrics: pd.DataFrame) -> pd.DataFrame:
    keys = sorted(metrics["period_key"].unique())
    p = pd.PeriodIndex(keys, freq="M")
    full = pd.period_range(p.min(), p.max(), freq="M")
    if len(full) != len(p):
        raise ValueError("period_key 가 연속된 월이 아닙니다: 빠진 월을 채워 주세요")
    return pd.DataFrame({
        "period_key": [str(x) for x in full],
        "t": np.arange(len(full)),
        "month_start": full.start_time,
        "month_end": full.end_time.normalize(),
        "ym": full.year * 12 + full.month,
    })


def alive_at(merchants: pd.DataFrame, d: pd.Timestamp) -> pd.Series:
    """기준일 d 시점 영업 여부 (개업일 ≤ d < 폐업일)."""
    return (merchants["opened_date"] <= d) & (merchants["closed_date"].isna() | (merchants["closed_date"] > d))


def _shift_sum(panel: pd.DataFrame, col: str, key: str = "merchant_id") -> pd.Series:
    g = panel.groupby(key, sort=False)[col]
    return panel[col] + g.shift(1) + g.shift(2)


def _shift_nanmean(panel: pd.DataFrame, col: str, key: str = "merchant_id") -> pd.Series:
    g = panel.groupby(key, sort=False)[col]
    v0, v1, v2 = panel[col], g.shift(1), g.shift(2)
    tot = v0.fillna(0) + v1.fillna(0) + v2.fillna(0)
    cnt = v0.notna().astype(int) + v1.notna().astype(int) + v2.notna().astype(int)
    return (tot / cnt.replace(0, np.nan)).where(cnt > 0)


# ---------------------------------------------------------------------------
# §3.5 가맹점 월 패널 (생애주기·R3M·동일점포·고객)
# ---------------------------------------------------------------------------

def build_merchant_panel(raw: dict[str, pd.DataFrame], months: pd.DataFrame) -> pd.DataFrame:
    merchants = raw["raw_merchants"].merge(
        raw["raw_trade_areas"][["area_id", "parent_region_id", "area_type"]], on="area_id", how="left"
    )
    grid = merchants[["merchant_id", "area_id", "parent_region_id", "area_type", "category_id", "category_mid",
                      "substitute_group_id", "brand_id", "opened_date", "closed_date"]].merge(months, how="cross")
    met = raw["raw_merchant_period_metrics"]
    panel = grid.merge(met, on=["merchant_id", "period_key"], how="left")
    for col in ("sales_amount", "tx_count", "unique_customer_est", "active_days", "new_customer_est"):
        panel[col] = panel[col].fillna(0)
    panel = panel.sort_values(["merchant_id", "t"]).reset_index(drop=True)

    opened_ym = panel["opened_date"].dt.year * 12 + panel["opened_date"].dt.month
    panel["tenure_months"] = (panel["ym"] - opened_ym).astype(int)
    panel["lifecycle_stage"] = np.where(panel["tenure_months"] >= C.RAMP_UP_MONTHS, "MATURE", "RAMP_UP")
    panel["alive_end"] = (panel["opened_date"] <= panel["month_end"]) & (
        panel["closed_date"].isna() | (panel["closed_date"] > panel["month_end"])
    )
    panel["ok_month"] = panel["active_days"] >= C.MIN_ACTIVE_DAYS

    g = panel.groupby("merchant_id", sort=False)
    for src, dst in (("sales_amount", "sales_r3m"), ("tx_count", "tx_r3m"),
                     ("unique_customer_est", "customers_sum3"), ("new_customer_est", "new_customers_sum3")):
        panel[dst] = _shift_sum(panel, src)
    for src, dst in (("sales_amount", "sales_r3m_avail"), ("tx_count", "tx_r3m_avail")):
        panel[dst] = g[src].transform(lambda s: s.rolling(3, min_periods=1).sum())
    okf = panel["ok_month"].astype(float)
    panel["ok_r3m"] = _shift_sum(panel.assign(_ok=okf), "_ok") == 3

    panel["customers_r3m"] = panel["customers_sum3"] / 3
    for src, dst in (("repeat_customer_rate", "repeat_customer_rate_r3m"),
                     ("cross_shop_rate_competitor", "cross_shop_rate_competitor"),
                     ("cross_shop_rate_complement", "cross_shop_rate_complement")):
        panel[dst] = _shift_nanmean(panel, src)

    g = panel.groupby("merchant_id", sort=False)
    panel["sales_r3m_prev"] = g["sales_r3m"].shift(12)
    panel["tx_r3m_prev"] = g["tx_r3m"].shift(12)
    panel["customers_r3m_prev"] = g["customers_r3m"].shift(12)
    panel["ok_r3m_prev"] = g["ok_r3m"].shift(12).fillna(False).astype(bool)
    panel["cross_shop_change_yoy"] = (panel["cross_shop_rate_competitor"]
                                      - g["cross_shop_rate_competitor"].shift(12)) * 100

    # 동일점포: 현재·전년 R3M 모두 정상영업 + 전년 윈도우 시작월(t-14)에 이미 MATURE
    panel["is_same_store"] = (
        panel["ok_r3m"] & panel["ok_r3m_prev"] & (panel["tenure_months"] - 14 >= C.RAMP_UP_MONTHS)
    )
    panel["avg_ticket"] = panel["sales_amount"] / panel["tx_count"].replace(0, np.nan)
    panel["avg_ticket_r3m"] = panel["sales_r3m"] / panel["tx_r3m"].replace(0, np.nan)
    prev_ticket = panel["sales_r3m_prev"] / panel["tx_r3m_prev"].replace(0, np.nan)
    both_ok = panel["ok_r3m"] & panel["ok_r3m_prev"]
    panel["avg_ticket_yoy_pct"] = np.where(both_ok, (panel["avg_ticket_r3m"] / prev_ticket - 1) * 100, np.nan)
    ss = panel["is_same_store"]
    panel["sales_growth_yoy"] = np.where(ss, (panel["sales_r3m"] / panel["sales_r3m_prev"] - 1) * 100, np.nan)
    panel["customer_growth_yoy"] = np.where(
        ss, (panel["customers_r3m"] / panel["customers_r3m_prev"].replace(0, np.nan) - 1) * 100, np.nan)
    cs3 = panel["customers_sum3"].replace(0, np.nan)
    panel["spend_per_customer"] = panel["sales_r3m"] / cs3
    panel["visits_per_customer"] = panel["tx_r3m"] / cs3
    panel["new_customer_share"] = panel["new_customers_sum3"] / cs3
    if panel["new_customer_est"].eq(0).all() and raw["raw_merchant_period_metrics"]["new_customer_est"].isna().all():
        panel["new_customer_share"] = np.nan
    return panel


# ---------------------------------------------------------------------------
# §3.4 실효 가격대
# ---------------------------------------------------------------------------

def assign_price_tiers(panel: pd.DataFrame, brands: pd.DataFrame) -> pd.DataFrame:
    p = panel.merge(brands[["brand_id", "price_tier", "is_franchise"]], on="brand_id", how="left")
    p["_ticket_avail"] = p["sales_r3m_avail"] / p["tx_r3m_avail"].replace(0, np.nan)
    enough = p["tx_r3m_avail"] >= C.MIN_TX_FOR_TIER
    p["_pct"] = np.nan
    p.loc[enough, "_pct"] = (
        p.loc[enough].groupby(["parent_region_id", "category_id", "t"])["_ticket_avail"].rank(pct=True)
    )
    lo, hi = C.PRICE_TIER_CUTS
    derived = np.select([p["_pct"] < lo, p["_pct"] > hi], ["budget", "premium"], default="mid")
    brand_tier = p["is_franchise"].fillna(False).astype(bool) & p["price_tier"].notna()
    p["effective_price_tier"] = np.where(brand_tier, p["price_tier"], np.where(enough, derived, "mid"))
    p["price_tier_source"] = np.where(brand_tier, "BRAND", np.where(enough, "DERIVED", "DEFAULT"))
    return p.drop(columns=["_ticket_avail", "_pct", "price_tier", "is_franchise"])


# ---------------------------------------------------------------------------
# §3.1 쌍 구조 관계
# ---------------------------------------------------------------------------

def compute_pair_relations(raw: dict[str, pd.DataFrame], first_month_start: pd.Timestamp | None = None) -> pd.DataFrame:
    """반경 R_MAX 이내이면서 영업기간이 겹치는 가맹점 쌍의 플래그 (UNMAPPED 점포 제외).

    현재는 전체 쌍을 벡터화해 계산한다. 대규모 데이터에서는 BallTree / H3 k-ring 으로 후보를 줄인다 (부록 B).
    """
    m = raw["raw_merchants"].merge(
        raw["raw_brands"][["brand_id", "is_franchise", "protection_radius_m"]], on="brand_id", how="left")
    m = m.sort_values("merchant_id").reset_index(drop=True)
    ii, jj = np.triu_indices(len(m), k=1)
    lat, lon = m["lat"].to_numpy(), m["lon"].to_numpy()
    dist = haversine_m(lat[ii], lon[ii], lat[jj], lon[jj])
    keep = dist <= C.R_MAX_M
    ii, jj, dist = ii[keep], jj[keep], dist[keep]

    a = m.iloc[ii].reset_index(drop=True).add_suffix("_i")
    b = m.iloc[jj].reset_index(drop=True).add_suffix("_j")
    pairs = pd.concat([a, b], axis=1)
    pairs["distance_m"] = dist

    far = pd.Timestamp.max.normalize()
    pairs["valid_from"] = pairs[["opened_date_i", "opened_date_j"]].max(axis=1)
    end = pd.concat([pairs["closed_date_i"].fillna(far), pairs["closed_date_j"].fillna(far)], axis=1).min(axis=1)
    pairs["valid_to"] = end.where(end != far)
    overlap = pairs["valid_to"].isna() | (pairs["valid_to"] > pairs["valid_from"])
    if first_month_start is not None:
        overlap &= pairs["valid_to"].isna() | (pairs["valid_to"] > first_month_start)
    pairs = pairs[overlap].reset_index(drop=True)

    pairs["category_pair_relation"] = category_pair_relation(
        pairs["category_id_i"], pairs["category_id_j"], raw["raw_categories"], raw["raw_category_affinity"])
    pairs["is_exact_category"] = pairs["category_id_i"] == pairs["category_id_j"]
    pairs["is_same_substitute_group"] = (
        (pairs["substitute_group_id_i"] == pairs["substitute_group_id_j"]) & ~pairs["is_exact_category"]
    )
    aff = raw["raw_category_affinity"]
    comp = aff[aff["relation_type"] == "COMPLEMENTARY"][["source_category_id", "target_category_id", "affinity_score"]]
    comp_sym = pd.concat([
        comp,
        comp.rename(columns={"source_category_id": "target_category_id", "target_category_id": "source_category_id"}),
    ]).groupby(["source_category_id", "target_category_id"], as_index=False)["affinity_score"].max()
    pairs = pairs.merge(comp_sym, left_on=["category_id_i", "category_id_j"],
                        right_on=["source_category_id", "target_category_id"], how="left")
    pairs = pairs.drop(columns=["source_category_id", "target_category_id"])
    pairs["is_complementary"] = pairs["affinity_score"].notna()

    pairs["is_same_brand"] = (pairs["brand_id_i"] == pairs["brand_id_j"]) & (pairs["brand_id_i"] != "INDEPENDENT")
    pairs["is_franchise_pair"] = (pairs["is_franchise_i"].fillna(False).astype(bool)
                                  & pairs["is_franchise_j"].fillna(False).astype(bool))
    pairs["protection_radius_m"] = np.where(
        pairs["is_same_brand"], pairs["protection_radius_m_i"].fillna(C.DEFAULT_PROTECTION_RADIUS_M), np.nan)
    pairs["within_protection_radius"] = pairs["is_same_brand"] & (pairs["distance_m"] <= pairs["protection_radius_m"])
    pairs["is_competitor"] = pairs["is_exact_category"] | pairs["is_same_substitute_group"]
    pairs["is_cannibal_candidate"] = pairs["is_same_brand"] & pairs["is_franchise_pair"] & pairs["within_protection_radius"]
    pairs["substitution_coef"] = np.select(
        [pairs["is_exact_category"], pairs["is_same_substitute_group"]],
        [C.SUBSTITUTION_COEF["exact"], C.SUBSTITUTION_COEF["group"]], default=0.0)
    pairs["decay"] = np.exp(-pairs["distance_m"] / C.DECAY_SCALE_M)
    pairs = pairs[pairs["is_competitor"] | pairs["is_complementary"]].reset_index(drop=True)
    pairs["pair_key"] = pairs["merchant_id_i"] + "|" + pairs["merchant_id_j"]

    cols = ["pair_key", "merchant_id_i", "merchant_id_j", "distance_m", "valid_from", "valid_to",
            "category_id_i", "category_id_j", "category_pair_relation",
            "is_exact_category", "is_same_substitute_group", "is_complementary", "affinity_score",
            "is_same_brand", "is_franchise_pair", "protection_radius_m", "within_protection_radius",
            "is_competitor", "is_cannibal_candidate", "substitution_coef", "decay",
            "opened_date_i", "opened_date_j", "closed_date_i", "closed_date_j"]
    return pairs[cols]


# ---------------------------------------------------------------------------
# §4.3 구조 링크 (SCD Type 2)
# ---------------------------------------------------------------------------

def build_merchant_links(pairs: pd.DataFrame, panel: pd.DataFrame, months: pd.DataFrame) -> pd.DataFrame:
    """COMPETES_WITH(가격대 변동 시 버전 분리) / SYNERGIZES_WITH 링크."""
    tier_code = panel[["merchant_id", "t", "effective_price_tier"]].copy()
    tier_code["code"] = tier_code["effective_price_tier"].map(C.PRICE_TIER_ORDER)

    comp = pairs[pairs["is_competitor"]].reset_index(drop=True).copy()
    x = comp[["pair_key", "merchant_id_i", "merchant_id_j", "valid_from", "valid_to",
              "substitution_coef", "decay"]].merge(months[["t", "month_start", "month_end"]], how="cross")
    x = x[(x["valid_from"] <= x["month_end"]) & (x["valid_to"].isna() | (x["valid_to"] > x["month_start"]))]
    for side in ("i", "j"):
        x = x.merge(tier_code.rename(columns={"merchant_id": f"merchant_id_{side}", "code": f"code_{side}"})[
            [f"merchant_id_{side}", "t", f"code_{side}"]], on=[f"merchant_id_{side}", "t"], how="left")
    x["price_tier_gap"] = (x["code_i"] - x["code_j"]).abs().astype(int)
    x["competition_weight"] = (x["decay"] * x["substitution_coef"]
                               * x["price_tier_gap"].map(C.PRICE_OVERLAP_COEF)).round(6)
    x = x.sort_values(["pair_key", "t"])
    x["run"] = (x["competition_weight"] != x.groupby("pair_key")["competition_weight"].shift(1)).cumsum()
    runs = x.groupby(["pair_key", "run"], as_index=False).agg(
        run_start=("month_start", "first"), price_tier_gap=("price_tier_gap", "first"),
        competition_weight=("competition_weight", "first"),
        pair_from=("valid_from", "first"), pair_to=("valid_to", "first"),
    ).sort_values(["pair_key", "run_start"])
    runs["version"] = runs.groupby("pair_key").cumcount() + 1
    runs["valid_from"] = pd.to_datetime(np.where(runs["version"] == 1, runs["pair_from"], runs["run_start"]))
    nxt = runs.groupby("pair_key")["valid_from"].shift(-1)
    runs["valid_to"] = nxt.where(nxt.notna(), runs["pair_to"])
    comp_links = runs.drop(columns=["run", "run_start", "pair_from", "pair_to"]).merge(
        comp.drop(columns=["valid_from", "valid_to"]), on="pair_key", how="left")
    comp_links = comp_links.assign(link_type="COMPETES_WITH", synergy_weight=np.nan)

    syn = pairs[pairs["is_complementary"]].reset_index(drop=True).copy()
    syn = syn.assign(link_type="SYNERGIZES_WITH", version=1,
                     synergy_weight=(syn["decay"] * syn["affinity_score"]).round(6),
                     competition_weight=np.nan, price_tier_gap=np.nan)

    cols = ["link_type", "pair_key", "version", "merchant_id_i", "merchant_id_j", "valid_from", "valid_to",
            "distance_m", "category_id_i", "category_id_j", "category_pair_relation",
            "competition_weight", "synergy_weight", "price_tier_gap",
            "is_exact_category", "is_same_substitute_group", "is_same_brand", "within_protection_radius",
            "is_cannibal_candidate", "affinity_score",
            "opened_date_i", "opened_date_j", "closed_date_i", "closed_date_j"]
    links = pd.concat([comp_links[cols], syn[cols]], ignore_index=True)
    links["valid_to"] = pd.to_datetime(links["valid_to"])
    links.insert(0, "link_id", links["link_type"].str[:3] + ":" + links["pair_key"] + ":v" + links["version"].astype(str))
    return links.rename(columns={"merchant_id_i": "source_id", "merchant_id_j": "target_id"})


def links_as_of(links: pd.DataFrame, d: pd.Timestamp) -> pd.DataFrame:
    """시점 조회: valid_from <= d AND (valid_to IS NULL OR valid_to > d)."""
    d = pd.Timestamp(d)
    return links[(links["valid_from"] <= d) & (links["valid_to"].isna() | (links["valid_to"] > d))]


def _both_directions(df: pd.DataFrame, a: str = "source_id", b: str = "target_id") -> pd.DataFrame:
    x = df.rename(columns={a: "merchant_id", b: "other_id"})
    y = df.rename(columns={b: "merchant_id", a: "other_id"})
    return pd.concat([x, y], ignore_index=True)


# ---------------------------------------------------------------------------
# §3.5 노출도 (구조 + 관측 보정)
# ---------------------------------------------------------------------------

def compute_exposure(panel: pd.DataFrame, pairs: pd.DataFrame, links: pd.DataFrame, overlap: pd.DataFrame,
                     months: pd.DataFrame) -> pd.DataFrame:
    ok = panel[["merchant_id", "t", "ok_month"]]
    comp_pairs = pairs[pairs["is_competitor"] & (pairs["distance_m"] <= C.EXPOSURE_RADIUS_M)]
    comp_dir = pd.concat([
        comp_pairs.rename(columns={"merchant_id_i": "merchant_id", "merchant_id_j": "other_id",
                                   "opened_date_j": "other_opened", "closed_date_j": "other_closed"}),
        comp_pairs.rename(columns={"merchant_id_j": "merchant_id", "merchant_id_i": "other_id",
                                   "opened_date_i": "other_opened", "closed_date_i": "other_closed"}),
    ], ignore_index=True)[["merchant_id", "other_id", "other_opened", "other_closed"]]
    ov_cols = ["pair_key", "t", "overlap_factor", "coshop_factor"]
    ov = overlap[ov_cols] if not overlap.empty else pd.DataFrame(columns=ov_cols)

    out = []
    for row in months.itertuples():
        d = row.month_end
        cur = _both_directions(links_as_of(links, d))
        ok_t = ok[ok["t"] == row.t][["merchant_id", "ok_month"]].rename(columns={"merchant_id": "other_id"})
        cur = cur.merge(ok_t, on="other_id", how="left")
        cur = cur[cur["ok_month"].fillna(False).astype(bool)]
        cur = cur.merge(ov[ov["t"] == row.t].drop(columns="t"), on="pair_key", how="left")
        cur["observed"] = cur["overlap_factor"].notna()
        is_comp = cur["link_type"] == "COMPETES_WITH"
        cw = cur["competition_weight"].fillna(0)
        sw = cur["synergy_weight"].fillna(0)
        agg = cur.assign(
            c100=is_comp & (cur["distance_m"] <= 100),
            c300=is_comp & (cur["distance_m"] <= 300),
            cw=cw, sw=sw,
            cw_obs=cw * cur["overlap_factor"].fillna(1.0),
            sw_obs=sw * cur["coshop_factor"].fillna(1.0),
            cw_seen=np.where(cur["observed"], cw, 0.0),
            syn=cur["link_type"] == "SYNERGIZES_WITH",
        ).groupby("merchant_id").agg(
            competitor_count_100m=("c100", "sum"), competitor_count_300m=("c300", "sum"),
            structural_pressure_idx=("cw", "sum"), structural_synergy_idx=("sw", "sum"),
            competition_pressure_idx=("cw_obs", "sum"), complement_synergy_idx=("sw_obs", "sum"),
            _cw_seen=("cw_seen", "sum"), synergy_degree=("syn", "sum"),
        )
        agg["pressure_observed_share"] = agg["_cw_seen"] / agg["structural_pressure_idx"].replace(0, np.nan)
        agg = agg.drop(columns="_cw_seen")
        if not overlap.empty:
            o = overlap[(overlap["t"] == row.t) & (overlap["same_day_lift"] >= C.COSHOP_LIFT_TH)]
            co = _both_directions(o[["merchant_id_i", "merchant_id_j"]], "merchant_id_i", "merchant_id_j")
            agg = agg.join(co.groupby("merchant_id").size().rename("coshop_degree"), how="outer")
        lo = d - pd.Timedelta(days=C.EXPOSURE_WINDOW_DAYS)
        newc = comp_dir[(comp_dir["other_opened"] > lo) & (comp_dir["other_opened"] <= d)]
        clsd = comp_dir[(comp_dir["other_closed"] > lo) & (comp_dir["other_closed"] <= d)]
        agg = agg.join(newc.groupby("merchant_id").size().rename("new_competitors_90d"), how="outer")
        agg = agg.join(clsd.groupby("merchant_id").size().rename("closed_competitors_90d"), how="outer")
        agg["t"] = row.t
        out.append(agg.reset_index())
    exp = pd.concat(out, ignore_index=True)
    merged = panel.merge(exp, on=["merchant_id", "t"], how="left")
    count_cols = ["competitor_count_100m", "competitor_count_300m", "structural_pressure_idx",
                  "structural_synergy_idx", "competition_pressure_idx", "complement_synergy_idx",
                  "synergy_degree", "new_competitors_90d", "closed_competitors_90d"]
    if "coshop_degree" not in merged:
        merged["coshop_degree"] = np.nan
    elif not overlap.empty:
        count_cols.append("coshop_degree")
    alive = merged["alive_end"]
    for c in count_cols:
        merged[c] = np.where(alive, merged[c].fillna(0), np.nan)
    merged["pressure_observed_share"] = np.where(alive, merged["pressure_observed_share"], np.nan)

    # 점포 교차 이용률: 원천 값이 없으면 경쟁 쌍의 중복 구매 비중 최댓값으로 근사 (하한)
    merged["cross_shop_source"] = np.where(merged["cross_shop_rate_competitor"].notna(), "RAW", None)
    if not overlap.empty:
        o = overlap[overlap["category_pair_relation"].isin(["EXACT", "SUBSTITUTE_GROUP"])
                    & (overlap["distance_m"] <= C.EXPOSURE_RADIUS_M)]
        approx = pd.concat([
            o[["merchant_id_i", "t", "overlap_ratio_i"]].set_axis(["merchant_id", "t", "r"], axis=1),
            o[["merchant_id_j", "t", "overlap_ratio_j"]].set_axis(["merchant_id", "t", "r"], axis=1),
        ]).groupby(["merchant_id", "t"])["r"].max().rename("_approx")
        merged = merged.merge(approx, on=["merchant_id", "t"], how="left")
        fill = merged["cross_shop_rate_competitor"].isna() & merged["_approx"].notna()
        merged.loc[fill, "cross_shop_rate_competitor"] = merged.loc[fill, "_approx"]
        merged.loc[fill, "cross_shop_source"] = "PAIR_MAX_APPROX"
        merged = merged.drop(columns="_approx")
    return merged


# ---------------------------------------------------------------------------
# §3.6, §3.7 상권×업종 스냅샷, 기준선, 국면
# ---------------------------------------------------------------------------

def _area_category_base(merchants: pd.DataFrame, panel: pd.DataFrame, months: pd.DataFrame) -> pd.DataFrame:
    rows = []
    month_end = dict(zip(months["t"], months["month_end"]))
    for t, d in month_end.items():
        part = merchants[alive_at(merchants, d)].groupby(["area_id", "category_id"]).size().rename(
            "active_store_count").to_frame()
        if t - 12 in month_end:
            d0 = month_end[t - 12]
            opens = merchants[(merchants["opened_date"] > d0) & (merchants["opened_date"] <= d)]
            closes = merchants[(merchants["closed_date"] > d0) & (merchants["closed_date"] <= d)]
            part = part.join(opens.groupby(["area_id", "category_id"]).size().rename("opens_12m"), how="outer")
            part = part.join(closes.groupby(["area_id", "category_id"]).size().rename("closes_12m"), how="outer")
            part = part.join(merchants[alive_at(merchants, d0)].groupby(["area_id", "category_id"]).size()
                             .rename("base_store_count"), how="outer")
        part["t"] = t
        rows.append(part.reset_index())
    counts = pd.concat(rows, ignore_index=True)
    for c in ("active_store_count", "opens_12m", "closes_12m", "base_store_count"):
        if c not in counts:
            counts[c] = np.nan
    has_prior = counts["t"] >= 12
    for c in ("opens_12m", "closes_12m", "base_store_count"):
        counts[c] = np.where(has_prior, counts[c].fillna(0), np.nan)
    counts["active_store_count"] = counts["active_store_count"].fillna(0)

    p = panel.copy()
    ss = p["is_same_store"]
    p["ss_cur"] = np.where(ss, p["sales_r3m"], 0.0)
    p["ss_prev"] = np.where(ss, p["sales_r3m_prev"], 0.0)
    p["ss_tx_cur"] = np.where(ss, p["tx_r3m"], 0.0)
    p["ss_tx_prev"] = np.where(ss, p["tx_r3m_prev"], 0.0)
    p["ss_cust_cur"] = np.where(ss, p["customers_r3m"], 0.0)
    p["ss_cust_prev"] = np.where(ss, p["customers_r3m_prev"], 0.0)
    p["ss_growth_i"] = np.where(ss, p["sales_growth_yoy"], np.nan)
    sums = p.groupby(["area_id", "category_id", "t"]).agg(
        same_store_count=("is_same_store", "sum"),
        ss_cur=("ss_cur", "sum"), ss_prev=("ss_prev", "sum"),
        ss_tx_cur=("ss_tx_cur", "sum"), ss_tx_prev=("ss_tx_prev", "sum"),
        ss_cust_cur=("ss_cust_cur", "sum"), ss_cust_prev=("ss_cust_prev", "sum"),
        same_store_median_growth_yoy=("ss_growth_i", "median"),
        demand_cur=("sales_r3m", "sum"),
        demand_prev=("sales_r3m_prev", lambda s: s.sum(min_count=1)),
        sum_customers_r3m=("customers_r3m", lambda s: s.sum(min_count=1)),
    ).reset_index()
    df = counts.merge(sums, on=["area_id", "category_id", "t"], how="left")
    df.loc[df["t"] < 2, "demand_cur"] = np.nan
    return df.merge(months[["t", "period_key"]], on="t", how="left")


def _area_env(raw: dict[str, pd.DataFrame], months: pd.DataFrame) -> pd.DataFrame:
    env = raw["raw_area_period_metrics"].merge(months[["period_key", "t"]], on="period_key", how="inner")
    env = env.sort_values(["area_id", "t"])
    if "card_payment_share_est" not in env:
        env["card_payment_share_est"] = np.nan
    g = env.groupby("area_id")
    env["pop_r3m"] = g["floating_pop_index"].transform(lambda s: s.rolling(3).mean())
    env["share_r3m"] = g["card_payment_share_est"].transform(lambda s: s.rolling(3).mean())
    g = env.groupby("area_id")
    env["floating_pop_growth_yoy"] = (env["pop_r3m"] / g["pop_r3m"].shift(12) - 1) * 100
    env["share_prev"] = g["share_r3m"].shift(12)
    return env[["area_id", "t", "floating_pop_index", "floating_pop_growth_yoy", "share_r3m", "share_prev"]]


def _area_customers(raw: dict[str, pd.DataFrame], months: pd.DataFrame) -> pd.DataFrame | None:
    """§2.9 상권×업종 중복 제거 고객 → R3M 평균과 YoY."""
    acc = raw.get("raw_area_category_customers")
    if acc is None or acc.empty:
        return None
    acc = acc.merge(months[["period_key", "t"]], on="period_key", how="inner")
    keys = acc[["area_id", "category_id"]].drop_duplicates()
    grid = keys.merge(months[["t"]], how="cross").merge(acc, on=["area_id", "category_id", "t"], how="left")
    grid["_key"] = grid["area_id"] + "|" + grid["category_id"]
    grid = grid.sort_values(["_key", "t"]).reset_index(drop=True)
    for src, dst in (("unique_customers_dedup", "U_r3m"), ("multi_store_customers", "multi_r3m"),
                     ("new_customers_dedup", "new_r3m")):
        grid[dst] = _shift_sum(grid, src, key="_key") / 3
    g = grid.groupby("_key", sort=False)
    grid["U_prev"] = g["U_r3m"].shift(12)
    grid["multi_homing_rate"] = grid["multi_r3m"] / grid["U_r3m"].replace(0, np.nan)
    grid["multi_homing_change"] = (grid["multi_homing_rate"] - g["multi_homing_rate"].shift(12)) * 100
    grid["customer_base_growth_yoy"] = (grid["U_r3m"] / grid["U_prev"].replace(0, np.nan) - 1) * 100
    grid["external_inflow_share"] = grid["new_r3m"] / grid["U_r3m"].replace(0, np.nan)
    return grid[["area_id", "category_id", "t", "unique_customers_dedup", "U_r3m", "U_prev",
                 "multi_homing_rate", "multi_homing_change", "customer_base_growth_yoy", "external_inflow_share"]]


def _baseline(df: pd.DataFrame, group_cols: list[str]) -> pd.DataFrame:
    """group 합계에서 자기 상권을 뺀 leave-one-out 기준선."""
    sum_cols = ["ss_cur_adj", "ss_prev_adj", "demand_cur_adj", "demand_prev_adj", "closes_12m",
                "base_store_count", "ss_cur", "ss_tx_cur", "ss_prev", "ss_tx_prev", "pop_g", "pop_n",
                "ss_cust_cur", "ss_cust_prev", "U_cur_b", "U_prev_b", "mh_g", "mh_n", "eligible"]
    tot = df.groupby(group_cols)[sum_cols].transform("sum")
    o = tot - df[sum_cols].fillna(0)
    nz = lambda s: s.replace(0, np.nan)  # noqa: E731
    res = pd.DataFrame(index=df.index)
    res["n_other_areas"] = o["eligible"]
    res["base_same_store_growth"] = (o["ss_cur_adj"] / nz(o["ss_prev_adj"]) - 1) * 100
    res["base_demand_growth"] = (o["demand_cur_adj"] / nz(o["demand_prev_adj"]) - 1) * 100
    res["base_closure_rate_12m"] = o["closes_12m"] / nz(o["base_store_count"]) * 100
    res["base_avg_ticket_growth"] = ((o["ss_cur"] / nz(o["ss_tx_cur"])) / (o["ss_prev"] / nz(o["ss_tx_prev"])) - 1) * 100
    res["base_floating_pop_growth"] = o["pop_g"] / nz(o["pop_n"])
    res["base_same_store_customer_growth"] = (o["ss_cust_cur"] / nz(o["ss_cust_prev"]) - 1) * 100
    res["base_customer_base_growth"] = (o["U_cur_b"] / nz(o["U_prev_b"]) - 1) * 100
    res["base_multi_homing_change"] = o["mh_g"] / nz(o["mh_n"])
    return res


def _density_pctl(df: pd.DataFrame) -> pd.Series:
    alive = df["active_store_count"] > 0
    reg = df[alive].groupby(["parent_region_id", "category_id", "t"])["store_density_per_sqkm"]
    reg_rank = reg.rank(pct=True)
    reg_n = reg.transform("size")
    nat = df[alive].groupby(["area_type", "category_id", "t"])["store_density_per_sqkm"].rank(pct=True)
    pctl = pd.Series(np.nan, index=df.index)
    pctl.loc[alive] = np.where((reg_n - 1) >= C.MIN_BASELINE_AREAS, reg_rank, nat)
    return pctl


def compute_area_category(raw: dict[str, pd.DataFrame], panel: pd.DataFrame, months: pd.DataFrame,
                          level: str = "minor") -> pd.DataFrame:
    """level='minor' 는 소분류, 'mid' 는 중분류 롤업 (category_id = 'MID:<중분류>', 고객 지표 미사용)."""
    areas = raw["raw_trade_areas"]
    merchants = raw["raw_merchants"].copy()
    panel = panel.copy()
    if level == "mid":
        merchants["category_id"] = "MID:" + merchants["category_mid"]
        panel["category_id"] = "MID:" + panel["category_mid"]
    df = _area_category_base(merchants, panel, months)
    df = df.merge(areas[["area_id", "parent_region_id", "area_type", "area_sqkm"]], on="area_id", how="left")
    df = df.merge(_area_env(raw, months), on=["area_id", "t"], how="left")
    cust = _area_customers(raw, months) if level == "minor" else None
    if cust is not None:
        df = df.merge(cust, on=["area_id", "category_id", "t"], how="left")
    else:
        for c in ("unique_customers_dedup", "U_r3m", "U_prev", "multi_homing_rate", "multi_homing_change",
                  "customer_base_growth_yoy", "external_inflow_share"):
            df[c] = np.nan

    sc = df["share_r3m"].fillna(1.0)
    sp = df["share_prev"].fillna(1.0)
    df["ss_cur_adj"] = df["ss_cur"] / sc
    df["ss_prev_adj"] = df["ss_prev"] / sp
    df["demand_cur_adj"] = df["demand_cur"] / sc
    df["demand_prev_adj"] = df["demand_prev"] / sp
    df["pop_g"] = df["floating_pop_growth_yoy"].fillna(0)
    df["pop_n"] = df["floating_pop_growth_yoy"].notna().astype(int)
    cust_pair = df["U_r3m"].notna() & df["U_prev"].notna()
    df["U_cur_b"] = np.where(cust_pair, df["U_r3m"], 0.0)
    df["U_prev_b"] = np.where(cust_pair, df["U_prev"], 0.0)
    df["mh_g"] = df["multi_homing_change"].fillna(0)
    df["mh_n"] = df["multi_homing_change"].notna().astype(int)
    df["eligible"] = (df["ss_prev"] > 0).astype(int)

    nz = lambda s: s.replace(0, np.nan)  # noqa: E731
    df["store_density_per_sqkm"] = df["active_store_count"] / df["area_sqkm"]
    df["net_store_growth_12m"] = (df["opens_12m"] - df["closes_12m"]) / nz(df["base_store_count"])
    df["closure_rate_12m"] = df["closes_12m"] / nz(df["base_store_count"]) * 100
    df["same_store_sales_growth_yoy"] = (df["ss_cur_adj"] / nz(df["ss_prev_adj"]) - 1) * 100
    df["area_cat_sales_growth_pct"] = (df["demand_cur_adj"] / nz(df["demand_prev_adj"]) - 1) * 100
    # 객단가는 점포 구성(mix) 변화에 민감하므로 동일점포 집합 기준으로 계산한다 (§0.2)
    df["avg_ticket_growth_yoy"] = ((df["ss_cur"] / nz(df["ss_tx_cur"])) / (df["ss_prev"] / nz(df["ss_tx_prev"])) - 1) * 100
    df["same_store_customer_growth_yoy"] = (df["ss_cust_cur"] / nz(df["ss_cust_prev"]) - 1) * 100

    df = df.sort_values(["area_id", "category_id", "t"])
    gk = df.groupby(["area_id", "category_id"])
    prev_cnt = gk["active_store_count"].shift(12)
    df["all_store_sales_growth_yoy"] = ((df["demand_cur_adj"] / nz(df["active_store_count"]))
                                        / (df["demand_prev_adj"] / nz(prev_cnt)) - 1) * 100
    df["dilution_gap"] = df["all_store_sales_growth_yoy"] - df["same_store_sales_growth_yoy"]
    df["customers_per_store_growth_yoy"] = ((df["U_r3m"] / nz(df["active_store_count"]))
                                            / (df["U_prev"] / nz(prev_cnt)) - 1) * 100
    df["multi_homing_index"] = df["sum_customers_r3m"] / nz(df["U_r3m"])

    reg = _baseline(df, ["parent_region_id", "category_id", "t"])
    nat = _baseline(df, ["area_type", "category_id", "t"])
    use_reg = reg["n_other_areas"] >= C.MIN_BASELINE_AREAS
    use_nat = ~use_reg & (nat["n_other_areas"] >= C.MIN_BASELINE_AREAS)
    for c in [c for c in reg.columns if c.startswith("base_")]:
        df[c] = np.where(use_reg, reg[c], np.where(use_nat, nat[c], np.nan))
    df["baseline_scope"] = np.where(use_reg, "REGION", np.where(use_nat, "NATIONAL_AREA_TYPE", None))

    df["ss_excess"] = df["same_store_sales_growth_yoy"] - df["base_same_store_growth"]
    df["demand_excess"] = df["area_cat_sales_growth_pct"] - df["base_demand_growth"]
    df["closure_excess"] = df["closure_rate_12m"] - df["base_closure_rate_12m"]
    df["ticket_excess"] = df["avg_ticket_growth_yoy"] - df["base_avg_ticket_growth"]
    df["customer_base_excess"] = df["customer_base_growth_yoy"] - df["base_customer_base_growth"]
    df["multi_homing_excess"] = df["multi_homing_change"] - df["base_multi_homing_change"]
    df["customer_data_available"] = df["customer_base_excess"].notna() & df["multi_homing_excess"].notna()
    df["density_pctl"] = _density_pctl(df)

    df = df[df["active_store_count"] > 0].copy()
    df["history_months"] = df["t"] + 1
    df = R.classify_frame(df)
    df = R.add_regime_streak(df)
    df["category_level"] = level
    df["snapshot_id"] = df["area_id"] + "__" + df["category_id"] + "__" + df["period_key"]
    drop = ["ss_cur_adj", "ss_prev_adj", "demand_cur_adj", "demand_prev_adj", "pop_g", "pop_n", "eligible",
            "share_r3m", "share_prev", "U_cur_b", "U_prev_b", "mh_g", "mh_n", "U_prev"]
    return df.drop(columns=drop).rename(columns={"U_r3m": "unique_customers_r3m"}).reset_index(drop=True)


def combine_with_rollups(minor: pd.DataFrame, mid: pd.DataFrame, categories: pd.DataFrame) -> pd.DataFrame:
    """§3.7.3 표본 부족으로 판정 불가한 소분류가 있는 (상권, 중분류, 기간)에만 롤업 스냅샷을 둔다."""
    cat_attrs = categories.set_index("category_id")[["category_mid", "category_major"]]
    minor = minor.join(cat_attrs, on="category_id")
    reasons = minor["insufficient_reasons"].fillna("").str.split(",")
    # 표본(점포 수·동일점포 수) 부족일 때만 롤업한다. 이력·기준선 부족은 롤업해도 해결되지 않는다.
    sample_short = reasons.apply(lambda rs: any(r in rs for r in C.ROLLUP_SAMPLE_REASONS)
                                 and "history_months" not in rs)
    # 소분류가 하나뿐인 중분류는 롤업해도 같은 결과이므로 제외한다.
    multi_minor = categories.groupby("category_mid")["category_id"].nunique()
    sample_short &= minor["category_mid"].map(multi_minor).fillna(0) > 1
    need = minor.loc[sample_short, ["area_id", "category_mid", "t"]].drop_duplicates()
    need["category_id"] = "MID:" + need["category_mid"]
    mid = mid.merge(need[["area_id", "category_id", "t"]], on=["area_id", "category_id", "t"], how="inner")
    mid["category_mid"] = mid["category_id"].str[4:]
    major = categories.drop_duplicates("category_mid").set_index("category_mid")["category_major"]
    mid["category_major"] = mid["category_mid"].map(major)
    mid["regime_confidence"] = mid["regime_confidence"] * C.ROLLUP_CONFIDENCE_FACTOR
    return pd.concat([minor, mid], ignore_index=True)


# ---------------------------------------------------------------------------
# §3.5 가맹점 성과 (상권 중앙값·기준선 대비)
# ---------------------------------------------------------------------------

def add_merchant_performance(panel: pd.DataFrame, area_cat: pd.DataFrame) -> pd.DataFrame:
    p = panel.copy()
    mature_ok = (p["lifecycle_stage"] == "MATURE") & p["ok_r3m"]
    peers = p[mature_ok].groupby(["area_id", "category_id", "t"]).agg(
        _sales_med=("sales_r3m", "median"), _cust_med=("customers_r3m", "median"))
    p = p.merge(peers, on=["area_id", "category_id", "t"], how="left")
    p["relative_sales_ratio"] = np.where(mature_ok, p["sales_r3m"] / p["_sales_med"], np.nan)
    p["relative_customer_ratio"] = np.where(mature_ok, p["customers_r3m"] / p["_cust_med"].replace(0, np.nan), np.nan)
    minor = area_cat[area_cat["category_level"] == "minor"]
    base = minor[["area_id", "category_id", "t", "base_same_store_growth", "base_same_store_customer_growth",
                  "snapshot_id"]].rename(columns={"snapshot_id": "area_category_snapshot_id"})
    p = p.merge(base, on=["area_id", "category_id", "t"], how="left")
    p["sales_excess_yoy"] = p["sales_growth_yoy"] - p["base_same_store_growth"]
    p["customer_excess_yoy"] = p["customer_growth_yoy"] - p["base_same_store_customer_growth"]
    roll = area_cat[area_cat["category_level"] == "mid"][["area_id", "category_mid", "t", "snapshot_id"]].rename(
        columns={"snapshot_id": "rollup_snapshot_id"})
    p = p.merge(roll, on=["area_id", "category_mid", "t"], how="left")
    return p.drop(columns=["_sales_med", "_cust_med", "base_same_store_growth", "base_same_store_customer_growth"])


# ---------------------------------------------------------------------------
# 전체 실행
# ---------------------------------------------------------------------------

@dataclass
class MetricsResult:
    months: pd.DataFrame
    panel: pd.DataFrame
    pairs: pd.DataFrame
    links: pd.DataFrame
    overlap: pd.DataFrame
    cat_affinity: pd.DataFrame
    area_cat: pd.DataFrame


def compute_all(raw: dict[str, pd.DataFrame]) -> MetricsResult:
    raw = normalize_raw(raw)
    months = build_month_table(raw["raw_merchant_period_metrics"])
    panel = build_merchant_panel(raw, months)
    panel = assign_price_tiers(panel, raw["raw_brands"])
    pairs = compute_pair_relations(raw, months["month_start"].iloc[0])
    links = build_merchant_links(pairs, panel, months)
    monthly = build_monthly_overlap(raw, panel, months)
    overlap = compute_pair_overlap(raw, monthly, months, set(pairs["pair_key"]))
    cat_affinity = compute_category_affinity_observed(raw, monthly, months)
    panel = compute_exposure(panel, pairs, links, overlap, months)
    minor = compute_area_category(raw, panel, months, level="minor")
    mid = compute_area_category(raw, panel, months, level="mid")
    area_cat = combine_with_rollups(minor, mid, raw["raw_categories"])
    panel = add_merchant_performance(panel, area_cat)
    return MetricsResult(months=months, panel=panel, pairs=pairs, links=links, overlap=overlap,
                         cat_affinity=cat_affinity, area_cat=area_cat)
