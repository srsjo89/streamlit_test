"""설계서 v1.1 §6 설정값.

모든 값은 초기 가정이며 실데이터로 보정해야 한다.
단위 규약: 성장률·비율은 % (예: -5.0 = -5%), 기준선 대비 차이는 %p.
예외: net_store_growth_12m 은 비율(0.05 = 5%)로 다룬다.
"""

# --- 공간 / 쌍 관계 (§3.1) ---
R_MAX_M = 500.0
RADIUS_BANDS_M = (100.0, 300.0, 500.0)
DECAY_SCALE_M = 200.0
SUBSTITUTION_COEF = {"exact": 1.0, "group": 0.7}
PRICE_OVERLAP_COEF = {0: 1.0, 1: 0.6, 2: 0.3}
DEFAULT_PROTECTION_RADIUS_M = 250.0
ADJACENT_AREA_MAX_M = 4000.0  # ADJACENT_AREA 링크 생성 기준 (중심 간 거리)

# --- 가격대 (§3.2) ---
MIN_TX_FOR_TIER = 30
PRICE_TIER_ORDER = {"budget": 0, "mid": 1, "premium": 2}
PRICE_TIER_CUTS = (1 / 3, 2 / 3)  # 객단가 백분위 P33 / P67

# --- 생애주기·동일점포 (§3.3) ---
RAMP_UP_MONTHS = 6
MIN_ACTIVE_DAYS = 20

# --- 노출도 (§3.5) ---
EXPOSURE_WINDOW_DAYS = 90
EXPOSURE_RADIUS_M = 300.0

# --- 기준선 (§3.4) ---
MIN_BASELINE_AREAS = 3

# --- 국면 판정 (§3.6) ---
MIN_STORES = 5
MIN_SAME_STORES = 3
MIN_HISTORY_MONTHS = 15
DENSITY_HIGH_PCTL = 0.8
DENSITY_LOW_PCTL = 0.4
SS_DECLINE_TH = -5.0
CLOSURE_EXCESS_TH = 2.0
DEMAND_EMERGING_TH = 10.0
SS_EMERGING_TH = 5.0
OVER_MIN_SUPPORT_SIGNALS = 2  # 고객 지표 미관측 시 a~c 3개 중 필요 개수
# 신뢰도 margin 정규화 스케일: 성장률·비율(%p), 백분위.
# 점포 순증감률은 소수 점포의 개·폐업으로 정해지는 이산 지표라 margin 산출에서 제외한다
# (예: 진입이 없는 포화 상권은 net=0 이 정상인데, 경계값이라 신뢰도가 0이 되는 문제를 막는다).
MARGIN_SCALE = {"pct": 5.0, "pctl": 0.1}
CONFIDENCE_FULL_SAME_STORES = 10

# --- 경보 규칙 (§5) ---
ALERT_MIN_CONFIDENCE = 0.5
ALERT_MIN_STREAK = 2
RISK_REL_SALES_TH = 0.7
CANNIBAL_EXCESS_TH = -10.0
CANNIBAL_LOOKBACK_MONTHS = 12
CANNIBAL_POST_MONTHS = 3
ANCHOR_TOP_PCTL = 0.9
ANCHOR_RECOMMEND_MAX_PCTL = 0.5  # 추천 보완 업종: 해당 상권 밀도 백분위 상한

# ===========================================================================
# v1.2 추가 설정 (업종·고객·중복 구매)
# ===========================================================================

# --- 업종 롤업 (§3.7.3) ---
ROLLUP_CONFIDENCE_FACTOR = 0.8
ROLLUP_SAMPLE_REASONS = ("active_store_count", "same_store_count")

# --- 고객 지표 기반 판정 (§3.7) ---
OVER_MIN_SUPPORT_WITH_CUSTOMER = 3   # 고객 지표 관측 시 보조 신호 5개 중 필요 개수
MULTI_HOMING_RISE_TH = 2.0           # %p
NO_CUSTOMER_CONFIDENCE_FACTOR = 0.85

# --- 쌍 공유 고객 (§3.2, §3.3) ---
MIN_SHARED_CUSTOMERS = 5
OVERLAP_LIFT_REF = 2.0
COSHOP_LIFT_REF = 2.0
OVERLAP_FACTOR_MIN = 0.5
OVERLAP_FACTOR_MAX = 2.0
COSHOP_LIFT_TH = 1.5
ALTERNATION_LIFT_TH = 1.5
CROSS_SHOP_RISE_TH = 3.0             # %p

# --- 자기잠식 고객 이동 증거 (§5.2) ---
CANNIBAL_MIGRATION_TH = 0.15
CANNIBAL_MIGRATION_LOW = 0.05

# --- 업종 관계 발견 (§5.4) ---
RELATION_STABLE_MONTHS = 3
MIN_PAIRS_FOR_RELATION = 10
