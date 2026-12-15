"""설계서 v1.2 §6 검증 시나리오.

실행: python -m pytest -q
"""
from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd
import pytest

from src import config as C
from src import regime as R
from src.build_ontology import build_ontology, classify_cannibal_evidence
from src.compute_metrics import links_as_of
from src.generate_sample_data import AreaSpec, CatSpec, generate_dataset, generate_default


# ---------------------------------------------------------------------------
# 공용 fixture: 기본 시나리오는 한 번만 생성·적재한다
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def onto():
    return build_ontology(generate_default(seed=42))


@pytest.fixture(scope="session")
def onto_no_customers():
    return build_ontology(generate_default(seed=42, include_customers=False))


def _acs(o, area_id, category_id, t=None):
    a = o.objects["AreaCategorySnapshot"]
    a = a[(a["area_id"] == area_id) & (a["category_id"] == category_id)]
    return a if t is None else a[a["t"] == t].iloc[0]


def _alerts(o, rule_id):
    a = o.alerts[o.alerts["rule_id"] == rule_id]
    return [dict(json.loads(d), period_key=p, target_id=t)
            for d, p, t in zip(a["details"], a["period_key"], a["target_id"])]


def _base_metrics(**over):
    m = {
        "active_store_count": 12, "same_store_count": 10, "base_same_store_growth": 2.0,
        "net_store_growth_12m": 0.1, "density_pctl": 0.9, "ss_excess": -8.0,
        "demand_excess": 1.0, "ticket_excess": 1.0, "closure_excess": 0.0,
        "floating_pop_growth_yoy": 1.0, "customer_data_available": True,
        "customer_base_excess": 2.0, "multi_homing_excess": 0.5,
    }
    m.update(over)
    return m


# ---------------------------------------------------------------------------
# 1. 판정 트리 완전성·배타성
# ---------------------------------------------------------------------------

def test_regime_tree_complete_and_exclusive():
    rng = np.random.default_rng(0)
    seen = set()
    for _ in range(10_000):
        def v(lo, hi, p_nan=0.08):
            return math.nan if rng.random() < p_nan else float(rng.uniform(lo, hi))
        m = {
            "active_store_count": int(rng.integers(0, 30)), "same_store_count": int(rng.integers(0, 20)),
            "base_same_store_growth": v(-20, 20, 0.03), "net_store_growth_12m": v(-0.5, 0.5),
            "density_pctl": v(0, 1), "ss_excess": v(-30, 30), "demand_excess": v(-30, 30),
            "ticket_excess": v(-20, 20), "closure_excess": v(-10, 10),
            "floating_pop_growth_yoy": v(-10, 10), "customer_base_excess": v(-20, 20, 0.3),
            "multi_homing_excess": v(-10, 10, 0.3),
        }
        res = R.classify(m, history_months=int(rng.integers(0, 30)))
        regime = res["market_regime"]
        assert regime in R.ALL_REGIMES
        seen.add(regime)
        if regime == R.INSUFFICIENT_DATA:
            assert res["insufficient_reasons"]
            continue
        evals = json.loads(res["regime_rule_trace"])["evaluations"]
        matched = [r for r in R.DECISION_ORDER if evals[r]["match"]]
        # 채택 국면 = 처음 만족한 국면, 아무것도 없으면 TRANSITIONAL
        assert regime == (matched[0] if matched else R.TRANSITIONAL)
        if regime == R.TRANSITIONAL:
            assert res["regime_confidence"] is None and res["nearest_regime"] in R.DECISION_ORDER
        else:
            assert 0.0 <= res["regime_confidence"] <= 1.0
    assert seen == set(R.ALL_REGIMES)


# ---------------------------------------------------------------------------
# 2. 시나리오별 국면
# ---------------------------------------------------------------------------

# (상권, 업종, 기대 국면, 확인 구간 시작, 끝, 구간 안에서 기대 국면이어야 하는 최소 비율)
SCENARIOS = [
    ("A_AGG", "CAFE", R.AGGLOMERATION, 14, 35, 1.0),
    ("A_AGG", "KOREAN", R.AGGLOMERATION, 14, 35, 1.0),
    ("A_OVER", "CAFE", R.OVER_COMPETITION, 14, 35, 1.0),
    ("A_DES", "DESSERT", R.OVER_COMPETITION, 14, 35, 1.0),
    ("B_OVER", "KOREAN", R.OVER_COMPETITION, 14, 35, 1.0),
    ("A_EMG", "CAFE", R.EMERGING, 14, 35, 1.0),
    ("B_EMG", "CONVENIENCE", R.EMERGING, 14, 35, 1.0),
    ("B_AGG", "KOREAN", R.AGGLOMERATION, 14, 35, 1.0),
    ("A_SAT", "CONVENIENCE", R.SATURATED, 14, 35, 1.0),
    # 권역 카페 기준선이 다른 상권의 급성장·급락에 따라 출렁여 포화/과도기 경계를 오간다
    ("A_SAT", "CAFE", R.SATURATED, 14, 35, 0.5),
    # 국면 전환: 초반 집적 → 후반 과열
    ("A_SHIFT", "CAFE", R.AGGLOMERATION, 14, 17, 1.0),
    ("A_SHIFT", "CAFE", R.OVER_COMPETITION, 26, 35, 1.0),
]


@pytest.mark.parametrize("area_id,category_id,expected,t0,t1,share", SCENARIOS)
def test_scenario_regimes(onto, area_id, category_id, expected, t0, t1, share):
    snaps = _acs(onto, area_id, category_id)
    win = snaps[snaps["t"].between(t0, t1)]
    assert len(win) == t1 - t0 + 1
    hit = (win["market_regime"] == expected).mean()
    assert hit >= share, win[["period_key", "market_regime"]]


def test_over_competition_zone_alert(onto):
    zones = _alerts(onto, "Flag_OverCompetition_Zone")
    designed = {"A_OVER__CAFE", "A_DES__DESSERT", "B_OVER__KOREAN", "A_SHIFT__CAFE"}
    hit = {z["target_id"].rsplit("__", 1)[0] for z in zones}
    # 경보는 과열로 설계한 상권에서만 나오고, 넷 모두에서 나온다 (중립 상권의 일시적 과열은 신뢰도 미달)
    assert hit == designed
    assert all(z["regime_streak"] >= C.ALERT_MIN_STREAK for z in zones)


# ---------------------------------------------------------------------------
# 3. 거시 침체는 과열이 아니다 (권역 기준선이 함께 내려감)
# ---------------------------------------------------------------------------

def test_macro_decline_is_not_over_competition():
    specs = []
    for k in range(6):
        specs.append(AreaSpec(
            f"D_{k}", f"침체 상권 {k}", "mixed", "R9", 37.5 + (k // 3) * 0.03, 127.0 + (k % 3) * 0.035,
            {"CAFE": CatSpec(10 + k, trend=-0.10, customer_trend=-0.10, elasticity=0.5),
             "KOREAN": CatSpec(8, trend=-0.10, customer_trend=-0.10)},
            pop_trend=-0.05, n_unmapped=0,
        ))
    o = build_ontology(generate_dataset(specs, seed=3))
    a = o.objects["AreaCategorySnapshot"]
    judged = a[(a["category_level"] == "minor") & (a["market_regime"] != R.INSUFFICIENT_DATA)]
    assert not judged.empty
    assert (judged["market_regime"] != R.OVER_COMPETITION).all()
    # 동일점포 성장 자체는 크게 마이너스지만 기준선 대비 초과분은 작다
    assert judged["same_store_sales_growth_yoy"].median() < -5
    assert judged["ss_excess"].abs().median() < 5


# ---------------------------------------------------------------------------
# 4. 신규 점포 램프업이 과열로 오판되지 않는다
# ---------------------------------------------------------------------------

def test_ramp_up_entries_do_not_trigger_over_competition():
    specs = []
    for k in range(5):
        cafe = CatSpec(8, trend=0.03, elasticity=0.0,
                       entries=list(range(2, 21, 2)) if k == 0 else [])
        specs.append(AreaSpec(f"E_{k}", f"상권 {k}", "mixed", "R8", 37.5, 127.0 + k * 0.035,
                              {"CAFE": cafe, "KOREAN": CatSpec(8)}, n_unmapped=0))
    o = build_ontology(generate_dataset(specs, seed=5))
    a = _acs(o, "E_0", "CAFE")
    judged = a[a["market_regime"] != R.INSUFFICIENT_DATA]
    assert not judged.empty
    assert (judged["market_regime"] != R.OVER_COMPETITION).all()
    mps = o.objects["MerchantPeriodSnapshot"]
    assert not mps.loc[mps["lifecycle_stage"] == "RAMP_UP", "is_same_store"].any()


# ---------------------------------------------------------------------------
# 5. as-of 조회
# ---------------------------------------------------------------------------

def test_as_of_query_respects_validity(onto):
    comp = onto.links["COMPETES_WITH"]
    merchants = onto.objects["Merchant"]
    closed = merchants[merchants["closed_date"].notna() & (merchants["category_assignment"] != "UNMAPPED")]
    checked = 0
    for r in closed.itertuples():
        involved = comp[(comp["source_id"] == r.merchant_id) | (comp["target_id"] == r.merchant_id)]
        if involved.empty:
            continue
        before = links_as_of(involved, r.closed_date - pd.Timedelta(days=1))
        after = links_as_of(involved, r.closed_date)
        assert len(before) > 0 and len(after) == 0
        checked += 1
    assert checked >= 3
    # 같은 쌍의 버전 구간은 겹치지 않는다
    for _, g in comp.groupby("pair_key"):
        g = g.sort_values("valid_from")
        ends = g["valid_to"].iloc[:-1].to_numpy()
        starts = g["valid_from"].iloc[1:].to_numpy()
        assert (ends <= starts).all()


# ---------------------------------------------------------------------------
# 6. 자기잠식 후보 ⊂ 경쟁 관계
# ---------------------------------------------------------------------------

def test_cannibal_candidates_are_competitors(onto):
    p = onto.metrics.pairs
    assert p["is_cannibal_candidate"].any()
    assert (~p["is_cannibal_candidate"] | p["is_competitor"]).all()


# ---------------------------------------------------------------------------
# 7. 브랜드 보호 반경 (NULL → 기본값)
# ---------------------------------------------------------------------------

def test_brand_protection_radius(onto):
    p = onto.metrics.pairs
    same = p[p["is_same_brand"] & p["is_franchise_pair"]]
    assert not same.empty
    brands = onto.objects["Brand"].set_index("brand_id")["protection_radius_m"]
    brand_i = onto.objects["Merchant"].set_index("merchant_id")["brand_id"]
    for r in same.itertuples():
        radius = brands[brand_i[r.merchant_id_i]]
        radius = C.DEFAULT_PROTECTION_RADIUS_M if pd.isna(radius) else radius
        assert r.within_protection_radius == (r.distance_m <= radius)
    # 반경이 NULL 인 브랜드(BR_MID)는 기본 반경을 쓴다
    mid = same[same["merchant_id_i"].map(brand_i) == "BR_MID"]
    assert not mid.empty and (mid["protection_radius_m"] == C.DEFAULT_PROTECTION_RADIUS_M).all()


# ---------------------------------------------------------------------------
# 8. RAMP_UP 점포는 위험 등급을 받지 않는다
# ---------------------------------------------------------------------------

def test_ramp_up_never_flagged(onto):
    mps = onto.objects["MerchantPeriodSnapshot"]
    ramp = mps[mps["lifecycle_stage"] == "RAMP_UP"]
    assert not ramp.empty
    assert not ramp["risk_level"].isin(["watch", "high_risk"]).any()
    assert mps["risk_level"].isin(["watch", "high_risk"]).any()


# ---------------------------------------------------------------------------
# 9. 제로섬 진입과 과열의 구분 (고객 지표)
# ---------------------------------------------------------------------------

def test_zero_sum_entry_vs_over_competition():
    # 신규 진입으로 동일점포 매출은 줄었지만 수요·고객 기반이 커지고 교차 이용이 늘지 않음 → 과열 아님
    zero_sum = R.classify(_base_metrics(), history_months=24)
    assert zero_sum["market_regime"] != R.OVER_COMPETITION
    # 같은 매출 신호라도 고객 기반 축소 + 다중 이용 증가 + 수요 부진이면 과열
    over = R.classify(_base_metrics(demand_excess=-2.0, customer_base_excess=-4.0, multi_homing_excess=5.0),
                      history_months=24)
    assert over["market_regime"] == R.OVER_COMPETITION
    tr = json.loads(over["regime_rule_trace"])["evaluations"][R.OVER_COMPETITION]
    assert tr["support_required"] == C.OVER_MIN_SUPPORT_WITH_CUSTOMER and tr["support_ok_count"] == 3


# ---------------------------------------------------------------------------
# 10. 고객 데이터가 없을 때의 폴백
# ---------------------------------------------------------------------------

def test_customer_missing_fallback_unit():
    m = _base_metrics(demand_excess=-2.0, ticket_excess=-1.0, customer_data_available=False,
                      customer_base_excess=math.nan, multi_homing_excess=math.nan)
    res = R.classify(m, history_months=24)
    assert res["market_regime"] == R.OVER_COMPETITION
    trace = json.loads(res["regime_rule_trace"])
    assert trace["customer_factor"] == C.NO_CUSTOMER_CONFIDENCE_FACTOR
    assert trace["evaluations"][R.OVER_COMPETITION]["support_required"] == C.OVER_MIN_SUPPORT_SIGNALS
    assert res["regime_confidence"] <= C.NO_CUSTOMER_CONFIDENCE_FACTOR


def test_customer_missing_fallback_pipeline(onto_no_customers):
    o = onto_no_customers
    a = o.objects["AreaCategorySnapshot"]
    assert not a["customer_data_available"].astype(bool).any()
    assert o.links["SHARES_CUSTOMERS_WITH"].empty
    late = _acs(o, "A_OVER", "CAFE")
    late = late[late["t"] >= 17]  # noqa: 고객 데이터 없이도 과열 판정 유지
    assert (late["market_regime"] == R.OVER_COMPETITION).all()
    assert (late["regime_confidence"] <= C.NO_CUSTOMER_CONFIDENCE_FACTOR + 1e-9).all()
    evidence = {x["evidence_level"] for x in _alerts(o, "Detect_SameBrand_Cannibalization")}
    assert evidence == {"SALES_ONLY"}


# ---------------------------------------------------------------------------
# 11. 공유 고객은 비율이 아니라 lift 로 본다
# ---------------------------------------------------------------------------

def test_overlap_lift_not_ratio(onto):
    ov = onto.metrics.overlap
    ov = ov[(ov["t"] == ov["t"].max()) & ov["overlap_lift"].notna()]
    med = ov.groupby("category_pair_relation")["overlap_lift"].median()
    assert med["EXACT"] > 1.8
    assert 0.7 < med["OTHER"] < 1.4
    # 공유 비율은 높지만(큰 점포끼리) lift 는 낮은 비경쟁 쌍이 존재한다 → 비율만으론 경쟁 판단 불가
    exact_ratio = ov.loc[ov["category_pair_relation"] == "EXACT", "overlap_ratio_i"].median()
    other = ov[ov["category_pair_relation"] == "OTHER"]
    assert ((other["overlap_ratio_i"] > exact_ratio) & (other["overlap_lift"] < 1.5)).any()


# ---------------------------------------------------------------------------
# 12. 비식별 처리(마스킹)된 쌍은 보정하지 않는다
# ---------------------------------------------------------------------------

def test_masked_pairs_get_neutral_factor():
    raw = generate_default(seed=42)
    m0 = build_ontology(raw).metrics
    t = int(m0.months["t"].max())
    comp = links_as_of(m0.links[m0.links["link_type"] == "COMPETES_WITH"],
                       m0.months.set_index("t").loc[t, "month_end"])
    target = comp[comp["source_id"].str.len() > 0].iloc[0]
    a, b = target["source_id"], target["target_id"]

    ov = raw["raw_merchant_pair_customer_overlap"].copy()
    hit = ((ov["merchant_id_a"] == min(a, b)) & (ov["merchant_id_b"] == max(a, b)))
    assert hit.any()
    ov.loc[hit, ["shared_customers", "shared_customers_same_day"]] = np.nan
    ov.loc[hit, "is_suppressed"] = True
    masked = build_ontology({**raw, "raw_merchant_pair_customer_overlap": ov}).metrics

    # 전 기간 비식별 처리된 쌍은 관측 링크가 생기지 않는다
    assert target["pair_key"] not in set(masked.overlap["pair_key"])
    # 노출도 계산에서는 보정 계수 1.0(구조 가중치 그대로)으로 들어가고, 관측 비중이 1 미만이 된다
    p = masked.panel.set_index(["merchant_id", "t"]).loc[(a, t)]
    assert p["pressure_observed_share"] < 1.0
    p0 = m0.panel.set_index(["merchant_id", "t"]).loc[(a, t)]
    assert p["structural_pressure_idx"] == pytest.approx(p0["structural_pressure_idx"])
    obs = masked.overlap
    assert obs["overlap_factor"].between(C.OVERLAP_FACTOR_MIN, C.OVERLAP_FACTOR_MAX).all()
    assert (obs.loc[obs["nonsame_day_lift"].isna(), "overlap_factor"] == 1.0).all()


# ---------------------------------------------------------------------------
# 13. 자기잠식 고객 이동 증거 수준
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("migration,cust_excess,expected", [
    (math.nan, -20.0, "SALES_ONLY"),
    (None, None, "SALES_ONLY"),
    (0.20, -15.0, "STRONG"),
    (0.20, -2.0, "MODERATE"),
    (0.10, -15.0, "MODERATE"),
    (0.03, -15.0, "WEAK"),
    (0.20, math.nan, "MODERATE"),
])
def test_cannibal_evidence_levels(migration, cust_excess, expected):
    assert classify_cannibal_evidence(migration, cust_excess) == expected


def test_cannibal_detected_with_strong_evidence(onto):
    alerts = _alerts(onto, "Detect_SameBrand_Cannibalization")
    # 심어 둔 두 사건(A_N01 메가샷, B_N02 데일리마트)이 각각 한 번씩 탐지된다
    assert sorted(a["target_id"] for a in alerts) == ["BR_CVS", "BR_MEGA"]
    for a in alerts:
        assert a["evidence_level"] == "STRONG"
        assert a["distance_m"] <= a["protection_radius_m"]
        assert a["migration_ratio"] >= C.CANNIBAL_MIGRATION_TH


# ---------------------------------------------------------------------------
# 14. 중분류 롤업
# ---------------------------------------------------------------------------

def test_rollup_snapshots(onto):
    a = onto.objects["AreaCategorySnapshot"]
    mid = a[a["category_level"] == "mid"]
    assert not mid.empty
    assert mid["category_id"].str.startswith("MID:").all()
    conf = mid["regime_confidence"].dropna()
    assert not conf.empty and (conf <= C.ROLLUP_CONFIDENCE_FACTOR + 1e-9).all()
    # 롤업은 소분류가 표본 부족일 때만 만든다
    minor = a[a["category_level"] == "minor"].set_index(["area_id", "category_mid", "t"]).sort_index()
    for r in mid.itertuples():
        members = minor.loc[(r.area_id, r.category_mid, r.t)]
        members = members if isinstance(members, pd.DataFrame) else members.to_frame().T
        assert (members["market_regime"] == R.INSUFFICIENT_DATA).any()
    # 점포 스냅샷이 롤업에 연결된다
    ims = onto.links["IN_MARKET_STATE"]
    assert (ims["category_level"] == "mid").any()


# ---------------------------------------------------------------------------
# 15. 업종 미매핑 점포는 분석에서 제외
# ---------------------------------------------------------------------------

def test_unmapped_merchants_excluded(onto):
    merchants = onto.objects["Merchant"]
    unmapped = set(merchants.loc[merchants["category_assignment"] == "UNMAPPED", "merchant_id"])
    manual = set(merchants.loc[merchants["category_assignment"] == "MANUAL", "merchant_id"])
    assert unmapped and manual
    assert not unmapped & set(onto.objects["MerchantPeriodSnapshot"]["merchant_id"])
    assert not unmapped & set(onto.links["BELONGS_TO_CATEGORY"]["source_id"])
    comp = onto.links["COMPETES_WITH"]
    assert not unmapped & (set(comp["source_id"]) | set(comp["target_id"]))
    assert manual <= set(onto.objects["MerchantPeriodSnapshot"]["merchant_id"])
    assert onto.quality["category_assignment"]["UNMAPPED"] == len(unmapped)
    assert onto.quality["unmapped_source_codes"] == {"C900": len(unmapped)}


# ---------------------------------------------------------------------------
# 16. 업종 관계 발견 (§5.4)
# ---------------------------------------------------------------------------

def test_discover_category_relation(onto):
    alerts = _alerts(onto, "Discover_Category_Relation")
    found = {(a["parent_region_id"], a["target_id"], a["suggested_relation"]) for a in alerts}
    for region in ("R1", "R2"):
        assert (region, "CAFE|CONVENIENCE", "SUBSTITUTE") in found
        assert (region, "BAKERY|CAFE", "COMPLEMENTARY") in found
    # 마스터와 일치하는 관계는 보고하지 않는다
    assert not any(t in {"CAFE|DESSERT", "CAFE|KOREAN", "DESSERT|KOREAN"} for _, t, _ in found)
    # 같은 권역·관계는 한 번만 보고
    assert len(found) == len(alerts)
