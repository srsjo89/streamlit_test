"""중간 집계 지표 산출 (설계서 v1.1 §3).

산출물
  - month_table              : 기간 규약 (§3.0)
  - panel (MerchantPeriodSnapshot 원천) : 생애주기·동일점포·가격대·노출도·성과 (§3.2, §3.3, §3.5)
  - pairs                    : 가맹점 쌍 관계 플래그·정적 가중 요소 (§3.1)
  - links                    : COMPETES_WITH / SYNERGIZES_WITH 링크 (SCD Type 2, §4.3)
  - area_cat                 : 상권×업종 스냅샷 + 기준선 + 국면 판정 (§3.4, §3.6)
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from . import config as C
from . import regime as R

RAW_TABLES = [
    "raw_trade_areas",
    "raw_categories",
    "raw_category_affinity",
    "raw_brands",
    "raw_merchants",
    "raw_merchant_period_metrics",
    "raw_area_period_metrics",
]


# ---------------------------------------------------------------------------
# 입출력 / 공통
# ---------------------------------------------------------------------------

def load_raw(raw_dir: Path) -> dict[str, pd.DataFrame]:
    raw = {name: pd.read_csv(Path(raw_dir) / f"{name}.csv") for name in RAW_TABLES}
    return normalize_raw(raw)


def normalize_raw(raw: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    raw = {k: v.copy() for k, v in raw.items()}
    m = raw["raw_merchants"]
    m["opened_date"] = pd.to_datetime(m["opened_date"])
    m["closed_date"] = pd.to_datetime(m["closed_date"])
    b = raw["raw_brands"]
    b["is_franchise"] = b["is_franchise"].astype(str).str.lower().isin(["true", "1"])
    b["protection_radius_m"] = pd.to_numeric(b["protection_radius_m"], errors="coerce")
    for key in ("raw_merchant_period_metrics", "raw_area_period_metrics"):
        raw[key]["period_key"] = raw[key]["period_key"].astype(str)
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


# ---------------------------------------------------------------------------
# §3.3 가맹점 월 패널 (생애주기·R3M·동일점포)
# ---------------------------------------------------------------------------

def build_merchant_panel(raw: dict[str, pd.DataFrame], months: pd.DataFrame) -> pd.DataFrame:
    merchants = raw["raw_merchants"].merge(
        raw["raw_trade_areas"][["area_id", "parent_region_id", "area_type"]], on="area_id", how="left"
    )
    grid = merchants[["merchant_id", "area_id", "parent_region_id", "area_type", "category_id", "brand_id",
                      "opened_date", "closed_date"]].merge(months, how="cross")
    met = raw["raw_merchant_period_metrics"]
    panel = grid.merge(met, on=["merchant_id", "period_key"], how="left")
    for col in ("sales_amount", "tx_count", "unique_customer_est", "active_days"):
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
    for src, dst in (("sales_amount", "sales_r3m"), ("tx_count", "tx_r3m")):
        panel[dst] = panel[src] + g[src].shift(1) + g[src].shift(2)
        panel[dst + "_avail"] = g[src].transform(lambda s: s.rolling(3, min_periods=1).sum())
    okf = panel["ok_month"].astype(float)
    panel["ok_r3m"] = (okf + okf.groupby(panel["merchant_id"]).shift(1)
                       + okf.groupby(panel["merchant_id"]).shift(2)) == 3

    g = panel.groupby("merchant_id", sort=False)
    panel["sales_r3m_prev"] = g["sales_r3m"].shift(12)
    panel["tx_r3m_prev"] = g["tx_r3m"].shift(12)
    panel["ok_r3m_prev"] = g["ok_r3m"].shift(12).fillna(False).astype(bool)

    # 동일점포: 현재·전년 R3M 모두 정상영업 + 전년 윈도우 시작월(t-14)에 이미 MATURE
    panel["is_same_store"] = (
        panel["ok_r3m"] & panel["ok_r3m_prev"] & (panel["tenure_months"] - 14 >= C.RAMP_UP_MONTHS)
    )
    panel["avg_ticket"] = np.where(panel["tx_count"] > 0, panel["sales_amount"] / panel["tx_count"].replace(0, np.nan), np.nan)
    panel["avg_ticket_r3m"] = panel["sales_r3m"] / panel["tx_r3m"].replace(0, np.nan)
    prev_ticket = panel["sales_r3m_prev"] / panel["tx_r3m_prev"].replace(0, np.nan)
    both_ok = panel["ok_r3m"] & panel["ok_r3m_prev"]
    panel["avg_ticket_yoy_pct"] = np.where(both_ok, (panel["avg_ticket_r3m"] / prev_ticket - 1) * 100, np.nan)
    panel["sales_growth_yoy"] = np.where(
        panel["is_same_store"], (panel["sales_r3m"] / panel["sales_r3m_prev"] - 1) * 100, np.nan
    )
    return panel


# ---------------------------------------------------------------------------
# §3.2 실효 가격대
# ---------------------------------------------------------------------------

def assign_price_tiers(panel: pd.DataFrame, brands: pd.DataFrame) -> pd.DataFrame:
    p = panel.merge(brands[["brand_id", "price_tier", "is_franchise"]], on="brand_id", how="left")
    ticket_avail = p["sales_r3m_avail"] / p["tx_r3m_avail"].replace(0, np.nan)
    p["_ticket_avail"] = ticket_avail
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
# §3.1 쌍 관계
# ---------------------------------------------------------------------------

def compute_pair_relations(raw: dict[str, pd.DataFrame], first_month_start: pd.Timestamp | None = None) -> pd.DataFrame:
    """반경 R_MAX 이내이면서 영업기간이 겹치는 가맹점 쌍의 플래그.

    현재는 전체 쌍을 벡터화해 계산한다 (수천 점포 규모까지 충분).
    대규모 데이터에서는 BallTree / H3 k-ring 으로 후보를 줄여야 한다 (부록 B, v1.2).
    """
    m = raw["raw_merchants"].merge(
        raw["raw_categories"][["category_id", "substitute_group_id"]], on="category_id", how="left"
    ).merge(raw["raw_brands"][["brand_id", "is_franchise", "protection_radius_m"]], on="brand_id", how="left")
    m = m.sort_values("merchant_id").reset_index(drop=True)
    n = len(m)
    ii, jj = np.triu_indices(n, k=1)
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

    pairs["is_exact_category"] = pairs["category_id_i"] == pairs["category_id_j"]
    pairs["is_same_substitute_group"] = (
        (pairs["substitute_group_id_i"] == pairs["substitute_group_id_j"]) & ~pairs["is_exact_category"]
    )
    aff = raw["raw_category_affinity"]
    comp = aff[aff["relation_type"] == "COMPLEMENTARY"]
    comp_sym = pd.concat([
        comp[["source_category_id", "target_category_id", "affinity_score"]],
        comp.rename(columns={"source_category_id": "target_category_id",
                             "target_category_id": "source_category_id"})[
            ["source_category_id", "target_category_id", "affinity_score"]],
    ]).groupby(["source_category_id", "target_category_id"], as_index=False)["affinity_score"].max()
    pairs = pairs.merge(comp_sym, left_on=["category_id_i", "category_id_j"],
                        right_on=["source_category_id", "target_category_id"], how="left")
    pairs = pairs.drop(columns=["source_category_id", "target_category_id"])
    pairs["is_complementary"] = pairs["affinity_score"].notna()

    pairs["is_same_brand"] = (pairs["brand_id_i"] == pairs["brand_id_j"]) & (pairs["brand_id_i"] != "INDEPENDENT")
    pairs["is_franchise_pair"] = pairs["is_franchise_i"].fillna(False).astype(bool) & pairs["is_franchise_j"].fillna(False).astype(bool)
    pairs["protection_radius_m"] = np.where(
        pairs["is_same_brand"], pairs["protection_radius_m_i"].fillna(C.DEFAULT_PROTECTION_RADIUS_M), np.nan
    )
    pairs["within_protection_radius"] = pairs["is_same_brand"] & (pairs["distance_m"] <= pairs["protection_radius_m"])
    pairs["is_competitor"] = pairs["is_exact_category"] | pairs["is_same_substitute_group"]
    pairs["is_cannibal_candidate"] = pairs["is_same_brand"] & pairs["is_franchise_pair"] & pairs["within_protection_radius"]
    pairs["substitution_coef"] = np.select(
        [pairs["is_exact_category"], pairs["is_same_substitute_group"]],
        [C.SUBSTITUTION_COEF["exact"], C.SUBSTITUTION_COEF["group"]], default=0.0,
    )
    pairs["decay"] = np.exp(-pairs["distance_m"] / C.DECAY_SCALE_M)
    pairs = pairs[pairs["is_competitor"] | pairs["is_complementary"]].reset_index(drop=True)

    cols = ["merchant_id_i", "merchant_id_j", "distance_m", "valid_from", "valid_to",
            "is_exact_category", "is_same_substitute_group", "is_complementary", "affinity_score",
            "is_same_brand", "is_franchise_pair", "protection_radius_m", "within_protection_radius",
            "is_competitor", "is_cannibal_candidate", "substitution_coef", "decay",
            "opened_date_i", "opened_date_j", "closed_date_i", "closed_date_j"]
    return pairs[cols]


# ---------------------------------------------------------------------------
# §4.3 링크 (SCD Type 2)
# ---------------------------------------------------------------------------

def build_merchant_links(pairs: pd.DataFrame, panel: pd.DataFrame, months: pd.DataFrame) -> pd.DataFrame:
    """COMPETES_WITH(가격대 변동 시 버전 분리) / SYNERGIZES_WITH 링크."""
    tier_code = panel[["merchant_id", "t", "effective_price_tier"]].copy()
    tier_code["code"] = tier_code["effective_price_tier"].map(C.PRICE_TIER_ORDER)

    comp = pairs[pairs["is_competitor"]].reset_index(drop=True).copy()
    comp["pair_key"] = comp["merchant_id_i"] + "|" + comp["merchant_id_j"]
    x = comp[["pair_key", "merchant_id_i", "merchant_id_j", "valid_from", "valid_to",
              "substitution_coef", "decay"]].merge(months[["t", "month_start", "month_end"]], how="cross")
    active = (x["valid_from"] <= x["month_end"]) & (x["valid_to"].isna() | (x["valid_to"] > x["month_start"]))
    x = x[active]
    x = x.merge(tier_code.rename(columns={"merchant_id": "merchant_id_i", "code": "code_i"})[["merchant_id_i", "t", "code_i"]],
                on=["merchant_id_i", "t"], how="left")
    x = x.merge(tier_code.rename(columns={"merchant_id": "merchant_id_j", "code": "code_j"})[["merchant_id_j", "t", "code_j"]],
                on=["merchant_id_j", "t"], how="left")
    x["price_tier_gap"] = (x["code_i"] - x["code_j"]).abs().astype(int)
    x["price_overlap_coef"] = x["price_tier_gap"].map(C.PRICE_OVERLAP_COEF)
    x["competition_weight"] = (x["decay"] * x["substitution_coef"] * x["price_overlap_coef"]).round(6)
    x = x.sort_values(["pair_key", "t"])
    x["run"] = (x["competition_weight"] != x.groupby("pair_key")["competition_weight"].shift(1)).cumsum()
    runs = x.groupby(["pair_key", "run"], as_index=False).agg(
        run_start=("month_start", "first"),
        price_tier_gap=("price_tier_gap", "first"),
        competition_weight=("competition_weight", "first"),
        pair_from=("valid_from", "first"),
        pair_to=("valid_to", "first"),
    ).sort_values(["pair_key", "run_start"])
    runs["version"] = runs.groupby("pair_key").cumcount() + 1
    runs["valid_from_v"] = np.where(runs["version"] == 1, runs["pair_from"], runs["run_start"])
    runs["valid_from_v"] = pd.to_datetime(runs["valid_from_v"])
    nxt = runs.groupby("pair_key")["valid_from_v"].shift(-1)
    runs["valid_to_v"] = nxt.where(nxt.notna(), runs["pair_to"])
    comp_links = runs.merge(comp.drop(columns=["valid_from", "valid_to"]), on="pair_key", how="left")
    comp_links = comp_links.assign(
        link_type="COMPETES_WITH",
        valid_from=comp_links["valid_from_v"],
        valid_to=comp_links["valid_to_v"],
        synergy_weight=np.nan,
    )

    syn = pairs[pairs["is_complementary"]].reset_index(drop=True).copy()
    syn["pair_key"] = syn["merchant_id_i"] + "|" + syn["merchant_id_j"]
    syn = syn.assign(
        link_type="SYNERGIZES_WITH",
        version=1,
        synergy_weight=(syn["decay"] * syn["affinity_score"]).round(6),
        competition_weight=np.nan,
        price_tier_gap=np.nan,
    )

    cols = ["link_type", "pair_key", "version", "merchant_id_i", "merchant_id_j", "valid_from", "valid_to",
            "distance_m", "competition_weight", "synergy_weight", "price_tier_gap",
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


def _both_directions(df: pd.DataFrame) -> pd.DataFrame:
    a = df.rename(columns={"source_id": "merchant_id", "target_id": "other_id"})
    b = df.rename(columns={"target_id": "merchant_id", "source_id": "other_id"})
    return pd.concat([a, b], ignore_index=True)


# ---------------------------------------------------------------------------
# §3.5 노출도
# ---------------------------------------------------------------------------

def compute_exposure(panel: pd.DataFrame, pairs: pd.DataFrame, links: pd.DataFrame,
                     months: pd.DataFrame) -> pd.DataFrame:
    ok = panel[["merchant_id", "t", "ok_month"]]
    out = []
    comp_pairs = pairs[pairs["is_competitor"] & (pairs["distance_m"] <= C.EXPOSURE_RADIUS_M)]
    comp_dir = pd.concat([
        comp_pairs.rename(columns={"merchant_id_i": "merchant_id", "merchant_id_j": "other_id",
                                   "opened_date_j": "other_opened", "closed_date_j": "other_closed"}),
        comp_pairs.rename(columns={"merchant_id_j": "merchant_id", "merchant_id_i": "other_id",
                                   "opened_date_i": "other_opened", "closed_date_i": "other_closed"}),
    ], ignore_index=True)[["merchant_id", "other_id", "other_opened", "other_closed"]]

    for row in months.itertuples():
        d = row.month_end
        cur = _both_directions(links_as_of(links, d))
        # 상대 점포가 해당 월 정상영업(휴업 아님)인 링크만 집계
        ok_t = ok[ok["t"] == row.t][["merchant_id", "ok_month"]].rename(columns={"merchant_id": "other_id"})
        cur = cur.merge(ok_t, on="other_id", how="left")
        cur = cur[cur["ok_month"].fillna(False).astype(bool)]
        is_comp = cur["link_type"] == "COMPETES_WITH"
        agg = cur.assign(
            c100=is_comp & (cur["distance_m"] <= 100),
            c300=is_comp & (cur["distance_m"] <= 300),
            cw=cur["competition_weight"].fillna(0),
            sw=cur["synergy_weight"].fillna(0),
            syn=cur["link_type"] == "SYNERGIZES_WITH",
        ).groupby("merchant_id").agg(
            competitor_count_100m=("c100", "sum"),
            competitor_count_300m=("c300", "sum"),
            competition_pressure_idx=("cw", "sum"),
            complement_synergy_idx=("sw", "sum"),
            synergy_degree=("syn", "sum"),
        )
        lo = d - pd.Timedelta(days=C.EXPOSURE_WINDOW_DAYS)
        newc = comp_dir[(comp_dir["other_opened"] > lo) & (comp_dir["other_opened"] <= d)]
        clsd = comp_dir[(comp_dir["other_closed"] > lo) & (comp_dir["other_closed"] <= d)]
        agg = agg.join(newc.groupby("merchant_id").size().rename("new_competitors_90d"), how="outer")
        agg = agg.join(clsd.groupby("merchant_id").size().rename("closed_competitors_90d"), how="outer")
        agg["t"] = row.t
        out.append(agg.reset_index())
    exp = pd.concat(out, ignore_index=True)
    merged = panel.merge(exp, on=["merchant_id", "t"], how="left")
    cols = ["competitor_count_100m", "competitor_count_300m", "competition_pressure_idx",
            "complement_synergy_idx", "synergy_degree", "new_competitors_90d", "closed_competitors_90d"]
    alive = merged["alive_end"]
    for c in cols:
        merged[c] = np.where(alive, merged[c].fillna(0), np.nan)
    return merged


# ---------------------------------------------------------------------------
# §3.4, §3.6 상권×업종 스냅샷, 기준선, 국면
# ---------------------------------------------------------------------------

def _area_category_base(raw: dict[str, pd.DataFrame], panel: pd.DataFrame, months: pd.DataFrame) -> pd.DataFrame:
    merchants = raw["raw_merchants"]
    rows = []
    month_end = dict(zip(months["t"], months["month_end"]))
    for t, d in month_end.items():
        alive = merchants[alive_at(merchants, d)]
        cnt = alive.groupby(["area_id", "category_id"]).size().rename("active_store_count")
        part = cnt.to_frame()
        if t - 12 in month_end:
            d0 = month_end[t - 12]
            opens = merchants[(merchants["opened_date"] > d0) & (merchants["opened_date"] <= d)]
            closes = merchants[(merchants["closed_date"] > d0) & (merchants["closed_date"] <= d)]
            part = part.join(opens.groupby(["area_id", "category_id"]).size().rename("opens_12m"), how="outer")
            part = part.join(closes.groupby(["area_id", "category_id"]).size().rename("closes_12m"), how="outer")
            base = merchants[alive_at(merchants, d0)].groupby(["area_id", "category_id"]).size().rename("base_store_count")
            part = part.join(base, how="outer")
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
    p["ss_growth_i"] = np.where(ss, p["sales_growth_yoy"], np.nan)
    p["ss_tx_cur"] = np.where(ss, p["tx_r3m"], 0.0)
    p["ss_tx_prev"] = np.where(ss, p["tx_r3m_prev"], 0.0)
    sums = p.groupby(["area_id", "category_id", "t"]).agg(
        same_store_count=("is_same_store", "sum"),
        ss_cur=("ss_cur", "sum"),
        ss_prev=("ss_prev", "sum"),
        same_store_median_growth_yoy=("ss_growth_i", "median"),
        demand_cur=("sales_r3m", "sum"),
        demand_prev=("sales_r3m_prev", lambda s: s.sum(min_count=1)),
        ss_tx_cur=("ss_tx_cur", "sum"),
        ss_tx_prev=("ss_tx_prev", "sum"),
    ).reset_index()
    df = counts.merge(sums, on=["area_id", "category_id", "t"], how="left")
    df.loc[df["t"] < 2, "demand_cur"] = np.nan
    df = df.merge(months[["t", "period_key"]], on="t", how="left")
    return df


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


def _baseline(df: pd.DataFrame, group_cols: list[str]) -> pd.DataFrame:
    """group 합계에서 자기 상권을 뺀 leave-one-out 기준선."""
    sum_cols = ["ss_cur_adj", "ss_prev_adj", "demand_cur_adj", "demand_prev_adj", "closes_12m",
                "base_store_count", "ss_cur", "ss_tx_cur", "ss_prev", "ss_tx_prev", "pop_g", "pop_n",
                "eligible"]
    tot = df.groupby(group_cols)[sum_cols].transform("sum")
    o = tot - df[sum_cols].fillna(0)
    res = pd.DataFrame(index=df.index)
    res["n_other_areas"] = o["eligible"]
    res["base_same_store_growth"] = (o["ss_cur_adj"] / o["ss_prev_adj"].replace(0, np.nan) - 1) * 100
    res["base_demand_growth"] = (o["demand_cur_adj"] / o["demand_prev_adj"].replace(0, np.nan) - 1) * 100
    res["base_closure_rate_12m"] = o["closes_12m"] / o["base_store_count"].replace(0, np.nan) * 100
    t_cur = o["ss_cur"] / o["ss_tx_cur"].replace(0, np.nan)
    t_prev = o["ss_prev"] / o["ss_tx_prev"].replace(0, np.nan)
    res["base_avg_ticket_growth"] = (t_cur / t_prev - 1) * 100
    res["base_floating_pop_growth"] = o["pop_g"] / o["pop_n"].replace(0, np.nan)
    return res


def _density_pctl(df: pd.DataFrame) -> pd.Series:
    alive = df["active_store_count"] > 0
    reg = df[alive].groupby(["parent_region_id", "category_id", "t"])["store_density_per_sqkm"]
    reg_rank = reg.rank(pct=True)
    reg_n = reg.transform("size")
    nat = df[alive].groupby(["area_type", "category_id", "t"])["store_density_per_sqkm"].rank(pct=True)
    pctl = pd.Series(np.nan, index=df.index)
    use_reg = (reg_n - 1) >= C.MIN_BASELINE_AREAS
    pctl.loc[alive] = np.where(use_reg, reg_rank, nat)
    return pctl


def compute_area_category(raw: dict[str, pd.DataFrame], panel: pd.DataFrame, months: pd.DataFrame) -> pd.DataFrame:
    areas = raw["raw_trade_areas"]
    df = _area_category_base(raw, panel, months)
    df = df.merge(areas[["area_id", "parent_region_id", "area_type", "area_sqkm"]], on="area_id", how="left")
    df = df.merge(_area_env(raw, months), on=["area_id", "t"], how="left")

    # 카드 결제 비중 보정 (값이 없으면 1.0 → 보정 없음)
    sc = df["share_r3m"].fillna(1.0)
    sp = df["share_prev"].fillna(1.0)
    df["ss_cur_adj"] = df["ss_cur"] / sc
    df["ss_prev_adj"] = df["ss_prev"] / sp
    df["demand_cur_adj"] = df["demand_cur"] / sc
    df["demand_prev_adj"] = df["demand_prev"] / sp
    df["pop_g"] = df["floating_pop_growth_yoy"].fillna(0)
    df["pop_n"] = df["floating_pop_growth_yoy"].notna().astype(int)
    df["eligible"] = (df["ss_prev"] > 0).astype(int)

    df["store_density_per_sqkm"] = df["active_store_count"] / df["area_sqkm"]
    df["net_store_growth_12m"] = (df["opens_12m"] - df["closes_12m"]) / df["base_store_count"].replace(0, np.nan)
    df["closure_rate_12m"] = df["closes_12m"] / df["base_store_count"].replace(0, np.nan) * 100
    df["same_store_sales_growth_yoy"] = (df["ss_cur_adj"] / df["ss_prev_adj"].replace(0, np.nan) - 1) * 100
    df["area_cat_sales_growth_pct"] = (df["demand_cur_adj"] / df["demand_prev_adj"].replace(0, np.nan) - 1) * 100
    # 객단가는 점포 구성(mix) 변화에 민감하므로 동일점포 집합 기준으로 계산한다.
    t_cur = df["ss_cur"] / df["ss_tx_cur"].replace(0, np.nan)
    t_prev = df["ss_prev"] / df["ss_tx_prev"].replace(0, np.nan)
    df["avg_ticket_growth_yoy"] = (t_cur / t_prev - 1) * 100

    # 점포당 평균 매출 성장률(전체 점포 기준, 참고용)과 희석 격차
    df = df.sort_values(["area_id", "category_id", "t"])
    prev_cnt = df.groupby(["area_id", "category_id"])["active_store_count"].shift(12)
    per_cur = df["demand_cur_adj"] / df["active_store_count"].replace(0, np.nan)
    per_prev = df["demand_prev_adj"] / prev_cnt.replace(0, np.nan)
    df["all_store_sales_growth_yoy"] = (per_cur / per_prev - 1) * 100
    df["dilution_gap"] = df["all_store_sales_growth_yoy"] - df["same_store_sales_growth_yoy"]

    # 기준선: 권역 우선, 비교 상권 부족 시 전국 area_type 폴백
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
    df["density_pctl"] = _density_pctl(df)

    df = df[df["active_store_count"] > 0].copy()
    df["history_months"] = df["t"] + 1
    df = R.classify_frame(df)
    df = R.add_regime_streak(df)
    df["snapshot_id"] = df["area_id"] + "__" + df["category_id"] + "__" + df["period_key"]
    drop = ["ss_cur_adj", "ss_prev_adj", "demand_cur_adj", "demand_prev_adj", "pop_g", "pop_n", "eligible",
            "share_r3m", "share_prev"]
    return df.drop(columns=drop).reset_index(drop=True)


# ---------------------------------------------------------------------------
# §3.5 가맹점 성과 (상권 중앙값·기준선 대비)
# ---------------------------------------------------------------------------

def add_merchant_performance(panel: pd.DataFrame, area_cat: pd.DataFrame) -> pd.DataFrame:
    p = panel.copy()
    mature_ok = (p["lifecycle_stage"] == "MATURE") & p["ok_r3m"]
    med = p[mature_ok].groupby(["area_id", "category_id", "t"])["sales_r3m"].median().rename("_peer_median")
    p = p.merge(med, on=["area_id", "category_id", "t"], how="left")
    p["relative_sales_ratio"] = np.where(mature_ok, p["sales_r3m"] / p["_peer_median"], np.nan)
    base = area_cat[["area_id", "category_id", "t", "base_same_store_growth", "snapshot_id"]].rename(
        columns={"snapshot_id": "area_category_snapshot_id"})
    p = p.merge(base, on=["area_id", "category_id", "t"], how="left")
    p["sales_excess_yoy"] = p["sales_growth_yoy"] - p["base_same_store_growth"]
    return p.drop(columns=["_peer_median", "base_same_store_growth"])


# ---------------------------------------------------------------------------
# 전체 실행
# ---------------------------------------------------------------------------

@dataclass
class MetricsResult:
    months: pd.DataFrame
    panel: pd.DataFrame
    pairs: pd.DataFrame
    links: pd.DataFrame
    area_cat: pd.DataFrame


def compute_all(raw: dict[str, pd.DataFrame]) -> MetricsResult:
    raw = normalize_raw(raw)
    months = build_month_table(raw["raw_merchant_period_metrics"])
    panel = build_merchant_panel(raw, months)
    panel = assign_price_tiers(panel, raw["raw_brands"])
    pairs = compute_pair_relations(raw, months["month_start"].iloc[0])
    links = build_merchant_links(pairs, panel, months)
    panel = compute_exposure(panel, pairs, links, months)
    area_cat = compute_area_category(raw, panel, months)
    panel = add_merchant_performance(panel, area_cat)
    return MetricsResult(months=months, panel=panel, pairs=pairs, links=links, area_cat=area_cat)
