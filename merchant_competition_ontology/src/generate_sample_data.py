"""목업 데이터 생성기 (설계서 v1.2 §2 스키마).

시나리오 (기본 데이터셋, 2023-12 ~ 2026-11, 36개월, 3개 권역 25개 상권):
  권역 R1
  - A_AGG   : 카페·한식 집적 시너지 (수요·고유 고객 성장 + 다수 진입, 잠식 없음)
  - A_OVER  : 카페 과열경쟁 (고유 고객 정체 + 다수 진입, 같은 고객을 나눠 가짐, 객단가 하락, 폐업 증가)
  - A_SAT   : 카페·한식·편의점 포화 정체 (진입 정지, 완만한 위축, 유동인구 감소)
  - A_EMG   : 카페·한식 성장/공급부족 (저밀도, 수요 급성장). 디저트·베이커리는 표본 부족 → 롤업
  - A_SHIFT : 국면 전환. 2025-06(t=18)까지 카페 집적, 이후 고객 성장이 멈추고 진입이 이어져 과열
  - A_DES   : 디저트 과열경쟁
  - A_N01~10: 중립 상권 (권역 기준선). A_N01 동일 브랜드 자기잠식, A_N08~10 은 디저트·베이커리 소수
  권역 R2
  - B_OVER  : 한식 과열경쟁 / B_AGG : 한식·카페·베이커리 집적 / B_SAT : 편의점 포화 / B_EMG : 편의점 성장
  - B_N01~04: 중립 상권. B_N02 편의점 자기잠식(약한 잠식)
  권역 R3
  - C_N01~02: 비교 상권이 둘뿐이라 전국 area_type 기준선으로 폴백

업종 (v1.2):
  - 마스터에 없는 '숨은 관계'를 고객 공유로만 드러나게 심어 둔다.
    CAFE–CONVENIENCE: 대체 (날을 바꿔 번갈아 이용), BAKERY–CAFE: 보완 (같은 날 동반 이용)
  - 상권마다 원천 업종코드가 모호한(C900) 점포를 하나 두어 UNMAPPED 처리를 확인한다.
    A_N02 의 C900 점포는 수동 보정(MANUAL → DESSERT) 사례다.

매출 모델 (점포 i, 월 t):
  sales = base_i × (1+trend)^(t/12) × season(t) × ramp(tenure) × crowd(t) × cannibal_i(t) × noise × 영업일 비율
  crowd(t) = (Neff(0) / Neff(t)) ^ elasticity

고객 모델 (v1.2):
  u_i (월 고유 고객)       = tx_i / vpc_i(t),  vpc = 고객 1명이 한 점포를 월에 방문하는 횟수
  U   (상권×업종 고유 고객) = U0 × (1+customer_trend)^(t/12) × season,  U0 = Σu(0) / H0
  H   (복수 이용 지수)      = Σu / U          → 고객 수는 그대로인데 Σu 가 늘면 H 상승 (제로섬)
  복수 점포 이용 고객       = U × clip((H-1)/1.2, 0, 0.95)
  쌍 공유 고객             = Poisson(u_i u_j / U_area × lift),  같은 날 동반 비중은 관계 유형별로 다름
"""
from __future__ import annotations

import argparse
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

DEFAULT_START = "2023-12"
DEFAULT_MONTHS = 36
H0 = 1.35
UNMAPPED_SIM = "X_UNMAPPED"

CATEGORIES = pd.DataFrame(
    [
        ("CAFE", "카페/디저트", "커피", "커피전문점", "SG_COFFEE", 48.0),
        ("DESSERT", "카페/디저트", "디저트/베이커리", "디저트카페", "SG_COFFEE", 42.0),
        ("BAKERY", "카페/디저트", "디저트/베이커리", "베이커리", "SG_BAKERY", 60.0),
        ("KOREAN", "외식", "한식", "한식 일반", "SG_MEAL", 54.0),
        ("CONVENIENCE", "소매", "편의점", "편의점", "SG_CVS", 72.0),
    ],
    columns=[
        "category_id", "category_major", "category_mid", "category_minor",
        "substitute_group_id", "avg_lifespan_months",
    ],
)

CATEGORY_CODE_MAP = pd.DataFrame(
    [
        ("CARD_SYN", "C101", "커피전문점", "CAFE", "exact"),
        ("CARD_SYN", "C102", "제과점", "BAKERY", "exact"),
        ("CARD_SYN", "C103", "디저트카페", "DESSERT", "exact"),
        ("CARD_SYN", "C104", "아이스크림/빙수", "DESSERT", "many_to_one"),
        ("CARD_SYN", "C201", "한식 일반음식점", "KOREAN", "exact"),
        ("CARD_SYN", "C202", "한식 분식", "KOREAN", "many_to_one"),
        ("CARD_SYN", "C301", "편의점", "CONVENIENCE", "exact"),
        ("CARD_SYN", "C900", "기타 휴게음식점", None, "ambiguous"),
    ],
    columns=["source_system", "source_category_code", "source_category_name", "category_id", "mapping_confidence"],
)
SOURCE_CODES = {"CAFE": ["C101"], "BAKERY": ["C102"], "DESSERT": ["C103", "C104"],
                "KOREAN": ["C201", "C202"], "CONVENIENCE": ["C301"], UNMAPPED_SIM: ["C900"]}
CODE_NAME = dict(zip(CATEGORY_CODE_MAP["source_category_code"], CATEGORY_CODE_MAP["source_category_name"]))

AFFINITY = pd.DataFrame(
    [
        ("KOREAN", "CAFE", "COMPLEMENTARY", 0.6, "EXPERT"),
        ("KOREAN", "DESSERT", "COMPLEMENTARY", 0.4, "EXPERT"),
        ("CAFE", "DESSERT", "SUBSTITUTE", 0.5, "EXPERT"),
    ],
    columns=["source_category_id", "target_category_id", "relation_type", "affinity_score", "score_source"],
)
# 시뮬레이션에서만 쓰는 숨은 관계 (마스터에는 없음)
HIDDEN_RELATIONS = {frozenset({"CAFE", "CONVENIENCE"}): "hidden_sub", frozenset({"BAKERY", "CAFE"}): "hidden_comp"}

BRANDS = pd.DataFrame(
    [
        ("BR_STAR", "스타빈", "CAFE", "premium", True, 300.0),
        ("BR_MEGA", "메가샷", "CAFE", "budget", True, 200.0),
        ("BR_MID", "미드커피", "CAFE", "mid", True, None),  # NULL → 기본 보호 반경
        ("BR_BAP", "한솥밥상", "KOREAN", "mid", True, 250.0),
        ("BR_BREAD", "브레드하우스", "BAKERY", "mid", True, 300.0),
        ("BR_CVS", "데일리마트", "CONVENIENCE", "mid", True, 250.0),
        ("INDEPENDENT", "개인 점포", None, None, False, None),
    ],
    columns=["brand_id", "brand_name", "category_id", "price_tier", "is_franchise", "protection_radius_m"],
)

BRAND_POOL = {
    "CAFE": [("BR_STAR", 0.15, 6500), ("BR_MEGA", 0.2, 2500), ("BR_MID", 0.15, 4500), ("INDEPENDENT", 0.5, None)],
    "DESSERT": [("INDEPENDENT", 1.0, None)],
    "BAKERY": [("BR_BREAD", 0.4, 8000), ("INDEPENDENT", 0.6, None)],
    "KOREAN": [("BR_BAP", 0.2, 9000), ("INDEPENDENT", 0.8, None)],
    "CONVENIENCE": [("BR_CVS", 0.7, 7000), ("INDEPENDENT", 0.3, None)],
    UNMAPPED_SIM: [("INDEPENDENT", 1.0, None)],
}
INDEPENDENT_TICKET = {"CAFE": (3000, 7000), "DESSERT": (4000, 9000), "BAKERY": (6000, 11000),
                      "KOREAN": (8000, 15000), "CONVENIENCE": (5000, 9000), UNMAPPED_SIM: (4000, 8000)}
BASE_SALES = {"CAFE": 30e6, "DESSERT": 22e6, "BAKERY": 25e6, "KOREAN": 45e6, "CONVENIENCE": 60e6,
              UNMAPPED_SIM: 18e6}
VPC_RANGE = {"CAFE": (2.0, 3.0), "DESSERT": (1.3, 1.8), "BAKERY": (1.5, 2.2), "KOREAN": (1.5, 2.2),
             "CONVENIENCE": (3.0, 4.5), UNMAPPED_SIM: (1.3, 1.8)}

# 쌍 공유 고객: (기본 lift, 같은 날 동반 비중)
PAIR_PROFILE = {
    "exact": (3.0, 0.06),
    "subgroup": (2.0, 0.08),
    "comp": (1.8, 0.50),
    "hidden_sub": (2.4, 0.07),
    "hidden_comp": (1.8, 0.50),
    "other": (1.0, 0.15),
}
LIFT_DECAY_M = 400.0
MIN_SHARED_CUSTOMERS = 5


@dataclass
class CatSpec:
    n_initial: int
    trend: float = 0.03            # 연간 매출 추세
    elasticity: float = 0.5        # 진입에 따른 잠식 탄력성
    entries: list[int] = field(default_factory=list)
    closures: list[int] = field(default_factory=list)
    ticket_trend: float = 0.02
    customer_trend: float | None = None  # 상권×업종 고유 고객 연간 추세 (None → trend 와 동일)
    vpc_trend: float = 0.0               # 점포당 1인 방문 횟수 추세 (음수 → 고객이 여러 점포로 분산)
    inflow_share: float = 0.25           # 외부 신규 유입 고객 비중
    complement_boost: float = 1.0        # 보완 업종 동반 이용 강도
    phase_t: int | None = None           # 이 달부터 phase 의 값으로 추세가 바뀐다 (국면 전환 시나리오)
    phase: dict = field(default_factory=dict)

    def series(self, name: str, months: int) -> np.ndarray:
        """월별 파라미터 값. customer_trend 가 None 이면 trend 를 따른다."""
        base = getattr(self, name)
        if name == "customer_trend" and base is None:
            base = self.trend
        out = np.full(months, float(base))
        if self.phase_t is not None:
            alt = self.phase.get(name)
            if alt is None and name == "customer_trend" and "trend" in self.phase and self.customer_trend is None:
                alt = self.phase["trend"]
            if alt is not None:
                out[self.phase_t:] = float(alt)
        return out


def _cum_growth(rate: np.ndarray) -> np.ndarray:
    """월별 연율 → t=0 기준 누적 배수. 상수 r 이면 (1+r)^(t/12) 와 같다."""
    step = (1 + rate) ** (1 / 12)
    return np.concatenate([[1.0], np.cumprod(step[1:])])


@dataclass
class AreaSpec:
    area_id: str
    area_name: str
    area_type: str
    parent_region_id: str
    lat: float
    lon: float
    categories: dict[str, CatSpec]
    area_sqkm: float = 0.5
    pop_trend: float = 0.01
    spread_m: float = 350.0
    n_unmapped: int = 1
    manual_unmapped: bool = False  # True 이면 C900 점포를 MANUAL 로 DESSERT 에 배정


@dataclass
class CannibalEvent:
    area_id: str
    category_id: str
    brand_id: str
    open_t: int
    distance_m: float = 120.0
    incumbent_factor: float = 0.7


def default_area_specs(seed: int = 7, months: int = DEFAULT_MONTHS) -> tuple[list[AreaSpec], list[CannibalEvent]]:
    """기본 시나리오. 3개 권역, 25개 상권, 36개월.

    판정에는 이력 15개월이 필요하므로 t=14(2025-02)부터 22개월 동안 국면이 나온다.
    """
    rng = np.random.default_rng(seed)
    last = months - 1
    specs: list[AreaSpec] = []

    def pos(i: int, region_lat: float) -> tuple[float, float]:
        return region_lat + (i // 5) * 0.03, 127.00 + (i % 5) * 0.035

    def n(lo: int, hi: int) -> int:
        return int(rng.integers(lo, hi + 1))

    def every(start: int, step: int, stop: int | None = None) -> list[int]:
        return list(range(start, (stop if stop is not None else last) + 1, step))

    def extras(small: bool = False, **over) -> dict[str, CatSpec]:
        lo, hi = (2, 3) if small else (5, 8)
        base = {
            "DESSERT": CatSpec(n(lo, hi), entries=[n(4, last)] if not small else []),
            "BAKERY": CatSpec(n(lo, hi)),
            "CONVENIENCE": CatSpec(n(lo, hi), trend=0.02),
        }
        base.update(over)
        return base

    # ---- 권역 R1 ---------------------------------------------------------------
    r1 = []
    r1.append(AreaSpec("A_AGG", "먹자골목 집적상권", "commercial_core", "R1", 0, 0, {
        "CAFE": CatSpec(18, trend=0.08, elasticity=0.0, entries=every(4, 3),
                        customer_trend=0.25, inflow_share=0.35, complement_boost=1.5),
        "KOREAN": CatSpec(14, trend=0.07, elasticity=0.0, entries=every(6, 5), customer_trend=0.12,
                          complement_boost=1.5),
        **extras(DESSERT=CatSpec(6, trend=0.05, elasticity=0.3), BAKERY=CatSpec(6, trend=0.06, elasticity=0.0,
                                                                               entries=[12, 26])),
    }, pop_trend=0.05, spread_m=300.0))
    r1.append(AreaSpec("A_OVER", "카페 과밀 상권", "commercial_core", "R1", 0, 0, {
        "CAFE": CatSpec(16, trend=0.0, elasticity=1.0, entries=every(4, 2),
                        closures=every(15, 3), ticket_trend=-0.06,
                        customer_trend=0.0, vpc_trend=-0.08, inflow_share=0.18),
        "KOREAN": CatSpec(8),
        **extras(),
    }, pop_trend=0.0))
    r1.append(AreaSpec("A_SAT", "정체 오피스 상권", "office", "R1", 0, 0, {
        "CAFE": CatSpec(13, trend=0.012, elasticity=0.5, customer_trend=-0.01, phase_t=17,
                        phase={"trend": -0.025}),
        "KOREAN": CatSpec(9, trend=-0.005, customer_trend=-0.01),
        **extras(CONVENIENCE=CatSpec(7, trend=-0.005, customer_trend=-0.01)),
    }, pop_trend=-0.03))
    r1.append(AreaSpec("A_EMG", "신도시 성장 상권", "residential", "R1", 0, 0, {
        "CAFE": CatSpec(5, trend=0.30, elasticity=0.0, entries=[16, 28], inflow_share=0.45),
        "KOREAN": CatSpec(5, trend=0.22, elasticity=0.0, entries=[20]),
        **extras(small=True, DESSERT=CatSpec(2, trend=0.15)),
    }, pop_trend=0.08))
    # 국면 전환: 초반 집적 → t=18 이후 고객 성장이 멈추고 진입이 이어지며 과열로 바뀐다
    r1.append(AreaSpec("A_SHIFT", "역세권 신흥 상권", "transit", "R1", 0, 0, {
        "CAFE": CatSpec(12, trend=0.10, elasticity=0.0, customer_trend=0.22, entries=every(3, 2),
                        closures=every(27, 2), phase_t=18,
                        phase={"trend": 0.0, "customer_trend": -0.02, "vpc_trend": -0.10, "elasticity": 1.1,
                               "ticket_trend": -0.05}),
        "KOREAN": CatSpec(9, trend=0.05),
        **extras(),
    }, pop_trend=0.03))
    # 디저트 과열: 디저트 점포가 몰리고 고객은 그대로
    r1.append(AreaSpec("A_DES", "디저트 거리", "commercial_core", "R1", 0, 0, {
        "DESSERT": CatSpec(10, trend=0.0, elasticity=1.0, entries=every(5, 2), closures=every(18, 4),
                           customer_trend=0.0, vpc_trend=-0.07, ticket_trend=-0.04),
        "CAFE": CatSpec(9, trend=0.03, elasticity=0.5),
        "BAKERY": CatSpec(7, trend=0.03),
        "KOREAN": CatSpec(6),
        "CONVENIENCE": CatSpec(5, trend=0.02),
    }))
    types = ["residential", "office", "mixed", "residential", "mixed",
             "office", "residential", "mixed", "residential", "office"]
    for k in range(10):
        r1.append(AreaSpec(f"A_N{k + 1:02d}", f"중립 상권 {k + 1}", types[k], "R1", 0, 0, {
            "CAFE": CatSpec(n(7, 12), trend=0.03, elasticity=0.5,
                            entries=sorted(rng.integers(2, last + 1, size=n(2, 4)).tolist()),
                            closures=sorted(rng.integers(2, last + 1, size=n(2, 4)).tolist())),
            "KOREAN": CatSpec(n(6, 10), trend=0.03, entries=[n(2, last)], closures=[n(2, last)]),
            **extras(small=k >= 7),
        }, manual_unmapped=(k == 1)))
    for i, sp in enumerate(r1):
        sp.lat, sp.lon = pos(i, 37.50)
    specs += r1

    # ---- 권역 R2 ---------------------------------------------------------------
    r2 = [
        AreaSpec("B_OVER", "학원가 분식·한식", "residential", "R2", 0, 0, {
            "KOREAN": CatSpec(14, trend=0.0, elasticity=1.0, entries=every(4, 2), closures=every(16, 3),
                              customer_trend=0.0, vpc_trend=-0.08, ticket_trend=-0.05),
            "CAFE": CatSpec(8, trend=0.03, elasticity=0.5),
            **extras(),
        }),
        AreaSpec("B_AGG", "대학가 상권", "commercial_core", "R2", 0, 0, {
            "KOREAN": CatSpec(12, trend=0.08, elasticity=0.0, entries=every(5, 3), customer_trend=0.20,
                              complement_boost=1.5),
            "CAFE": CatSpec(10, trend=0.07, elasticity=0.0, entries=every(8, 4), customer_trend=0.15,
                            complement_boost=1.5),
            **extras(BAKERY=CatSpec(6, trend=0.08, elasticity=0.0, entries=[10, 22], customer_trend=0.15)),
        }, pop_trend=0.05, spread_m=300.0),
        AreaSpec("B_SAT", "노후 주거 상권", "residential", "R2", 0, 0, {
            "CONVENIENCE": CatSpec(10, trend=0.01, elasticity=0.5, customer_trend=-0.015),
            "KOREAN": CatSpec(8, trend=-0.005, customer_trend=-0.01),
            "CAFE": CatSpec(7, trend=-0.005, customer_trend=-0.01),
            **{k: v for k, v in extras().items() if k != "CONVENIENCE"},
        }, pop_trend=-0.03),
        AreaSpec("B_EMG", "택지지구 상권", "residential", "R2", 0, 0, {
            "CONVENIENCE": CatSpec(5, trend=0.28, elasticity=0.0, entries=[18], inflow_share=0.45),
            "KOREAN": CatSpec(6, trend=0.20, elasticity=0.0, entries=[22]),
            "CAFE": CatSpec(6, trend=0.18, elasticity=0.0),
        }, pop_trend=0.08),
    ]
    for k in range(4):
        r2.append(AreaSpec(f"B_N{k + 1:02d}", f"외곽 주거 상권 {k + 1}", ["residential", "mixed"][k % 2], "R2", 0, 0, {
            "CAFE": CatSpec(n(7, 11), trend=0.03, elasticity=0.5, entries=[n(4, last)], closures=[n(4, last)]),
            "KOREAN": CatSpec(n(6, 10), trend=0.03, entries=[n(4, last)]),
            **extras(),
        }))
    for i, sp in enumerate(r2):
        sp.lat, sp.lon = pos(i, 37.62)
    specs += r2

    # ---- 권역 R3: 비교 상권이 둘뿐 → 전국 area_type 기준선 폴백 ----------------
    for k in range(2):
        lat, lon = pos(k, 37.74)
        specs.append(AreaSpec(f"C_N{k + 1:02d}", f"읍내 상권 {k + 1}", "mixed", "R3", lat, lon, {
            "CAFE": CatSpec(n(6, 9), trend=0.02, elasticity=0.5, entries=[n(6, last)]),
            "KOREAN": CatSpec(n(6, 9), trend=0.02),
        }, n_unmapped=0))

    cannibal = [
        CannibalEvent("A_N01", "CAFE", "BR_MEGA", open_t=24, distance_m=120.0),
        CannibalEvent("B_N02", "CONVENIENCE", "BR_CVS", open_t=26, distance_m=150.0, incumbent_factor=0.82),
    ]
    return specs, cannibal


# ---------------------------------------------------------------------------
# 유틸
# ---------------------------------------------------------------------------

def _offset_latlon(lat: float, lon: float, dx_m: float, dy_m: float) -> tuple[float, float]:
    dlat = dy_m / 111_320.0
    dlon = dx_m / (111_320.0 * math.cos(math.radians(lat)))
    return lat + dlat, lon + dlon


def _haversine(lat1, lon1, lat2, lon2):
    p1, p2 = np.radians(lat1), np.radians(lat2)
    a = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(np.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6_371_000.0 * np.arcsin(np.sqrt(a))


def _season(month: int) -> float:
    return 1.0 + 0.08 * math.sin(2 * math.pi * (month - 3) / 12)


def _ramp(tenure: np.ndarray) -> np.ndarray:
    return np.minimum(1.0, 0.4 + 0.1 * np.maximum(tenure, 0))


def _sim_relation(a: str, b: str, sg: dict[str, str], comp: set[frozenset]) -> str:
    if UNMAPPED_SIM in (a, b):
        return "other"
    if a == b:
        return "exact"
    if sg.get(a) == sg.get(b):
        return "subgroup"
    key = frozenset({a, b})
    if key in comp:
        return "comp"
    return HIDDEN_RELATIONS.get(key, "other")


# ---------------------------------------------------------------------------
# 생성
# ---------------------------------------------------------------------------

def generate_dataset(
    area_specs: list[AreaSpec],
    cannibal_events: list[CannibalEvent] | None = None,
    start: str = DEFAULT_START,
    months: int = DEFAULT_MONTHS,
    seed: int = 42,
    noise_sd: float = 0.03,
    include_customers: bool = True,
    r_max_m: float = 500.0,
) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    periods = pd.period_range(start, periods=months, freq="M")
    cannibal_events = cannibal_events or []
    brand_names = BRANDS.set_index("brand_id")["brand_name"]
    spec_by_area = {s.area_id: s for s in area_specs}
    season = np.array([_season(p.month) for p in periods])
    tt = np.arange(months)

    # 미매핑 점포는 별도 시뮬레이션 그룹으로 둔다 (수동 보정 점포는 DESSERT 그룹)
    for s in area_specs:
        if s.n_unmapped > 0 and not s.manual_unmapped and UNMAPPED_SIM not in s.categories:
            s.categories = {**s.categories, UNMAPPED_SIM: CatSpec(s.n_unmapped)}
        if s.manual_unmapped and "DESSERT" not in s.categories:
            s.categories = {**s.categories, "DESSERT": CatSpec(0)}

    merchants: list[dict] = []
    seq = 0

    def new_merchant(spec: AreaSpec, sim_cat: str, opened: pd.Timestamp, brand: str | None = None,
                     at: tuple[float, float] | None = None, code: str | None = None,
                     manual_cat: str | None = None) -> dict:
        nonlocal seq
        seq += 1
        pool = BRAND_POOL[sim_cat]
        if brand is None:
            probs = np.array([p for _, p, _ in pool])
            brand = pool[int(rng.choice(len(pool), p=probs / probs.sum()))][0]
        ticket = next((tk for b, _, tk in pool if b == brand), None)
        if ticket is None:
            lo, hi = INDEPENDENT_TICKET[sim_cat]
            ticket = float(rng.uniform(lo, hi))
        if at is None:
            r = spec.spread_m * math.sqrt(rng.uniform())
            th = rng.uniform(0, 2 * math.pi)
            at = _offset_latlon(spec.lat, spec.lon, r * math.cos(th), r * math.sin(th))
        code = code or str(rng.choice(SOURCE_CODES[sim_cat]))
        label = brand_names[brand] if brand != "INDEPENDENT" else CODE_NAME[code]
        lo, hi = VPC_RANGE[sim_cat]
        m = {
            "merchant_id": f"M{seq:05d}",
            "merchant_name": f"{label} {spec.area_name} {seq}",
            "area_id": spec.area_id,
            "source_system": "CARD_SYN",
            "source_category_code": code,
            "source_category_name": CODE_NAME[code],
            "category_id": manual_cat,
            "category_assignment": "MANUAL" if manual_cat else None,
            "brand_id": brand,
            "lat": at[0],
            "lon": at[1],
            "opened_date": opened,
            "closed_date": pd.NaT,
            "sim_cat": sim_cat,
            "x_base": BASE_SALES[sim_cat] * float(rng.lognormal(0, 0.3)),
            "x_ticket": ticket,
            "x_vpc": float(rng.uniform(lo, hi)),
            "x_cannibal_t": -1,
            "x_cannibal_factor": 1.0,
            "x_cannibal_with": None,
        }
        merchants.append(m)
        return m

    def day_in(p: pd.Period, lo: int = 1, hi: int = 25) -> pd.Timestamp:
        return p.start_time + pd.Timedelta(days=int(rng.integers(lo - 1, hi)))

    for spec in area_specs:
        for cat, cs in spec.categories.items():
            for _ in range(cs.n_initial):
                opened = periods[0].start_time - pd.Timedelta(days=int(rng.integers(400, 2200)))
                new_merchant(spec, cat, opened)
            for t in cs.entries:
                new_merchant(spec, cat, day_in(periods[t]))
        if spec.manual_unmapped:
            opened = periods[0].start_time - pd.Timedelta(days=700)
            new_merchant(spec, "DESSERT", opened, code="C900", manual_cat="DESSERT")

    for ev in cannibal_events:
        spec = spec_by_area[ev.area_id]
        incumbents = [m for m in merchants if m["area_id"] == ev.area_id and m["sim_cat"] == ev.category_id
                      and m["brand_id"] == ev.brand_id and m["opened_date"] < periods[0].start_time]
        if not incumbents:
            opened = periods[0].start_time - pd.Timedelta(days=900)
            incumbents = [new_merchant(spec, ev.category_id, opened, brand=ev.brand_id)]
        inc = incumbents[0]
        th = rng.uniform(0, 2 * math.pi)
        at = _offset_latlon(inc["lat"], inc["lon"], ev.distance_m * math.cos(th), ev.distance_m * math.sin(th))
        new = new_merchant(spec, ev.category_id, day_in(periods[ev.open_t]), brand=ev.brand_id, at=at)
        inc["x_cannibal_t"] = ev.open_t
        inc["x_cannibal_factor"] = ev.incumbent_factor
        inc["x_cannibal_with"] = new["merchant_id"]

    mdf = pd.DataFrame(merchants)

    for spec in area_specs:
        for cat, cs in spec.categories.items():
            for t in sorted(cs.closures):
                p = periods[t]
                cand = mdf[(mdf.area_id == spec.area_id) & (mdf.sim_cat == cat)
                           & (mdf.opened_date <= p.start_time - pd.DateOffset(months=6))
                           & mdf.closed_date.isna()
                           & (mdf.x_cannibal_t < 0)]  # 자기잠식 이벤트의 기존 점포는 폐업 대상에서 제외
                if cand.empty:
                    continue
                mdf.loc[cand["x_base"].idxmin(), "closed_date"] = day_in(p, 10, 25)

    # ---- 월별 실적·고객 -----------------------------------------------------
    n = len(mdf)
    opened_ym = (mdf["opened_date"].dt.year * 12 + mdf["opened_date"].dt.month).to_numpy()
    opened = mdf["opened_date"].to_numpy()
    closed = mdf["closed_date"].to_numpy()
    days = np.zeros((n, months), dtype=int)
    tenure = np.zeros((n, months), dtype=int)
    for t, p in enumerate(periods):
        ms, me1 = np.datetime64(p.start_time), np.datetime64(p.end_time.normalize() + pd.Timedelta(days=1))
        start = np.maximum(opened, ms)
        end = np.where(pd.isna(closed), me1, np.minimum(closed, me1))
        days[:, t] = np.clip((end - start).astype("timedelta64[D]").astype(int), 0, None)
        tenure[:, t] = (p.year * 12 + p.month) - opened_ym
    ramp = _ramp(tenure)
    frac = days / np.array([p.days_in_month for p in periods])[None, :]
    active_all = days > 0

    sales = np.zeros((n, months))
    tx = np.zeros((n, months))
    cust = np.zeros((n, months))
    group_U: dict[tuple[str, str], np.ndarray] = {}
    group_H: dict[tuple[str, str], np.ndarray] = {}
    for (area_id, cat), idx in mdf.groupby(["area_id", "sim_cat"]).indices.items():
        cs = spec_by_area[area_id].categories[cat]
        active = active_all[idx]
        neff = (ramp[idx] * active).sum(axis=0)
        crowd = np.where(neff > 0, (neff[0] / np.where(neff > 0, neff, 1)) ** cs.series("elasticity", months), 1.0)
        growth = _cum_growth(cs.series("trend", months)) * season * crowd
        cann = np.ones((len(idx), months))
        for k, (ct, cf) in enumerate(zip(mdf["x_cannibal_t"].to_numpy()[idx], mdf["x_cannibal_factor"].to_numpy()[idx])):
            if ct >= 0:
                cann[k, ct:] = cf
        noise = rng.lognormal(0, noise_sd, size=(len(idx), months))
        s = mdf["x_base"].to_numpy()[idx, None] * growth[None, :] * ramp[idx] * cann * frac[idx] * noise
        s = np.where(active, s, 0.0)
        ticket = (mdf["x_ticket"].to_numpy()[idx, None] * _cum_growth(cs.series("ticket_trend", months))[None, :]
                  * rng.lognormal(0, 0.01, size=(len(idx), months)))
        x = np.where(active, np.maximum(1, np.round(s / ticket)), 0)
        vpc = mdf["x_vpc"].to_numpy()[idx, None] * _cum_growth(cs.series("vpc_trend", months))[None, :]
        u = np.where(active, np.maximum(1, np.round(x / vpc)), 0)
        sales[idx], tx[idx], cust[idx] = s, x, u
        su = u.sum(axis=0)
        U = (su[0] / H0) * _cum_growth(cs.series("customer_trend", months)) * season
        U = np.minimum(U, su / 1.02)  # 복수 이용 지수 H >= 1.02 보장
        group_U[(area_id, cat)] = U
        group_H[(area_id, cat)] = np.where(U > 0, su / np.where(U > 0, U, 1), np.nan)

    # 쌍 후보와 시뮬레이션용 관계
    sim_cat = mdf["sim_cat"].to_numpy()
    area_arr = mdf["area_id"].to_numpy()
    ids = mdf["merchant_id"].to_numpy()
    lat, lon = mdf["lat"].to_numpy(), mdf["lon"].to_numpy()
    ii, jj = np.triu_indices(n, k=1)
    dist = _haversine(lat[ii], lon[ii], lat[jj], lon[jj])
    near = dist <= r_max_m
    ii, jj, dist = ii[near], jj[near], dist[near]
    sg = dict(zip(CATEGORIES["category_id"], CATEGORIES["substitute_group_id"]))
    comp = {frozenset({r.source_category_id, r.target_category_id})
            for r in AFFINITY.itertuples() if r.relation_type == "COMPLEMENTARY"}
    rel = np.array([_sim_relation(sim_cat[a], sim_cat[b], sg, comp) for a, b in zip(ii, jj)])

    # 점포별 신규 고객·교차 이용률
    competitor_pair = np.isin(rel, ["exact", "subgroup"]) & (dist <= 300)
    complement_pair = np.isin(rel, ["comp", "hidden_comp"]) & (dist <= 300)
    multi_rate = np.vstack([np.clip((group_H[(area_arr[k], sim_cat[k])] - 1) / 1.2, 0, 0.95) for k in range(n)])
    boost = np.array([spec_by_area[area_arr[k]].categories[sim_cat[k]].complement_boost for k in range(n)])
    cross_comp = np.zeros((n, months))
    cross_cmp = np.zeros((n, months))
    for t in range(months):
        act = active_all[:, t]
        both = act[ii] & act[jj]
        cnt_comp, cnt_cmp = np.zeros(n), np.zeros(n)
        for mask, cnt in ((competitor_pair & both, cnt_comp), (complement_pair & both, cnt_cmp)):
            np.add.at(cnt, ii[mask], 1)
            np.add.at(cnt, jj[mask], 1)
        cross_comp[:, t] = np.clip(multi_rate[:, t] * (0.5 + 0.15 * np.sqrt(cnt_comp)), 0, 0.95)
        cross_cmp[:, t] = np.clip((0.05 + 0.04 * np.sqrt(cnt_cmp)) * boost, 0, 0.8)
    cross_comp *= rng.lognormal(0, 0.03, size=(n, months))
    cross_cmp *= rng.lognormal(0, 0.03, size=(n, months))
    new_share = np.minimum(np.where(tenure < 6, 0.6, 0.2) * rng.lognormal(0, 0.05, size=(n, months)), 1.0)
    repeat = np.clip(rng.normal(0.35, 0.05, size=(n, months)), 0, 1)

    kk, tt_idx = np.nonzero(active_all)
    metrics = pd.DataFrame({
        "period_key": [str(periods[t]) for t in tt_idx],
        "merchant_id": ids[kk],
        "sales_amount": np.round(sales[kk, tt_idx], 0),
        "tx_count": tx[kk, tt_idx].astype(int),
        "unique_customer_est": cust[kk, tt_idx].astype(int),
        "repeat_customer_rate": np.round(repeat[kk, tt_idx], 3),
        "active_days": days[kk, tt_idx],
    })
    if include_customers:
        metrics["new_customer_est"] = np.round(cust[kk, tt_idx] * new_share[kk, tt_idx]).astype(int)
        metrics["cross_shop_rate_competitor"] = np.round(cross_comp[kk, tt_idx], 4)
        metrics["cross_shop_rate_complement"] = np.round(cross_cmp[kk, tt_idx], 4)

    # ---- 상권 환경·고객 ------------------------------------------------------
    area_rows, ac_rows = [], []
    U_area_by_area: dict[str, np.ndarray] = {}
    for s in area_specs:
        U_area = np.zeros(months)
        for cat, cs in s.categories.items():
            U = group_U.get((s.area_id, cat))
            if U is None:
                continue
            U_area += U
            if cat == UNMAPPED_SIM:
                continue
            H = group_H[(s.area_id, cat)]
            for t in range(months):
                if U[t] <= 0:
                    continue
                ac_rows.append({
                    "area_id": s.area_id, "category_id": cat, "period_key": str(periods[t]),
                    "unique_customers_dedup": int(round(U[t])),
                    "multi_store_customers": int(round(U[t] * np.clip((H[t] - 1) / 1.2, 0, 0.95))),
                    "new_customers_dedup": int(round(U[t] * cs.inflow_share * float(rng.lognormal(0, 0.03)))),
                })
        U_area = np.round(U_area / 1.25)  # 여러 업종을 함께 이용하는 고객 중복 제거
        U_area_by_area[s.area_id] = U_area
        for t, p in enumerate(periods):
            row = {
                "area_id": s.area_id,
                "period_key": str(p),
                "floating_pop_index": round(100 * (1 + s.pop_trend) ** (t / 12) * _season(p.month)
                                            * float(rng.lognormal(0, 0.005)), 3),
                "card_payment_share_est": round(0.90 + 0.005 * t / 12, 4),
            }
            if include_customers:
                row["area_unique_customers"] = int(U_area[t])
            area_rows.append(row)

    # ---- 쌍 공유 고객 --------------------------------------------------------
    overlap = []
    if include_customers:
        base_lift = np.array([PAIR_PROFILE[r][0] for r in rel])
        p_same = np.array([PAIR_PROFILE[r][1] for r in rel])
        lift0 = 1 + (base_lift - 1) * np.exp(-dist / LIFT_DECAY_M)
        cann_with = mdf["x_cannibal_with"].to_numpy()
        cann_t = mdf["x_cannibal_t"].to_numpy()
        inc_is_i = cann_with[ii] == ids[jj]
        inc_is_j = cann_with[jj] == ids[ii]
        cann_pair = inc_is_i | inc_is_j
        cann_open = np.maximum(cann_t[ii], cann_t[jj])
        a_ids = np.where(ids[ii] < ids[jj], ids[ii], ids[jj])
        b_ids = np.where(ids[ii] < ids[jj], ids[jj], ids[ii])
        U_i = np.vstack([U_area_by_area[a] for a in area_arr[ii]]) if len(ii) else np.zeros((0, months))
        H_i = np.vstack([group_H[(area_arr[a], sim_cat[a])] for a in ii]) if len(ii) else np.zeros((0, months))
        for t, p in enumerate(periods):
            ua, ub = cust[ii, t], cust[jj, t]
            ok = (ua > 0) & (ub > 0)
            if not ok.any():
                continue
            lift = np.where(rel == "exact", lift0 * H_i[:, t] / H0, lift0)  # 복수 이용이 늘면 동일 업종 공유도 증가
            mean = ua * ub / np.maximum(U_i[:, t], 1) * lift
            inc_u = np.where(inc_is_i, ua, ub)
            mean = np.where(cann_pair & (t >= cann_open), np.maximum(mean, 0.4 * inc_u), mean)
            shared = rng.poisson(np.where(ok, mean, 0))
            shared = np.minimum(shared, np.floor(0.9 * np.minimum(ua, ub))).astype(int)
            same = rng.binomial(shared, p_same)
            sel = np.nonzero(ok)[0]
            sup = shared[sel] < MIN_SHARED_CUSTOMERS
            overlap.append(pd.DataFrame({
                "period_key": str(p),
                "merchant_id_a": a_ids[sel],
                "merchant_id_b": b_ids[sel],
                "shared_customers": pd.array(np.where(sup, 0, shared[sel]), dtype="Int64"),
                "shared_customers_same_day": pd.array(np.where(sup, 0, same[sel]), dtype="Int64"),
                "is_suppressed": sup,
            }))
    overlap_df = pd.concat(overlap, ignore_index=True) if overlap else pd.DataFrame()
    if not overlap_df.empty:
        overlap_df.loc[overlap_df["is_suppressed"], ["shared_customers", "shared_customers_same_day"]] = pd.NA

    today = periods[-1].end_time.normalize()
    mdf["status"] = np.where(mdf["closed_date"].notna() & (mdf["closed_date"] <= today), "closed", "active")
    merchants_out = mdf[[
        "merchant_id", "merchant_name", "area_id", "source_system", "source_category_code", "source_category_name",
        "category_id", "category_assignment", "brand_id", "lat", "lon", "opened_date", "closed_date", "status",
    ]].copy()
    areas = pd.DataFrame([{
        "area_id": s.area_id, "area_name": s.area_name, "area_type": s.area_type,
        "parent_region_id": s.parent_region_id, "area_sqkm": s.area_sqkm, "lat": s.lat, "lon": s.lon,
    } for s in area_specs])

    raw = {
        "raw_trade_areas": areas,
        "raw_categories": CATEGORIES.copy(),
        "raw_category_code_map": CATEGORY_CODE_MAP.copy(),
        "raw_category_affinity": AFFINITY.copy(),
        "raw_brands": BRANDS.copy(),
        "raw_merchants": merchants_out,
        "raw_merchant_period_metrics": metrics,
        "raw_area_period_metrics": pd.DataFrame(area_rows),
    }
    if include_customers:
        raw["raw_area_category_customers"] = pd.DataFrame(ac_rows)
        raw["raw_merchant_pair_customer_overlap"] = overlap_df
    return raw


def generate_default(seed: int = 42, include_customers: bool = True) -> dict[str, pd.DataFrame]:
    specs, cannibal = default_area_specs()
    return generate_dataset(specs, cannibal, seed=seed, include_customers=include_customers)


def save_raw(raw: dict[str, pd.DataFrame], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, df in raw.items():
        df.to_csv(out_dir / f"{name}.csv", index=False)


def main() -> None:
    ap = argparse.ArgumentParser(description="목업 원시 데이터셋 생성")
    ap.add_argument("--out", default="data/raw")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--no-customers", action="store_true", help="고객·공유 고객 데이터 없이 생성 (폴백 확인용)")
    args = ap.parse_args()
    raw = generate_default(seed=args.seed, include_customers=not args.no_customers)
    save_raw(raw, Path(args.out))
    for name, df in raw.items():
        print(f"{name:36s} {len(df):>8,d} rows")


if __name__ == "__main__":
    main()
