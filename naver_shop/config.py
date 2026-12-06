"""PoC 설정: 대상 카테고리, 시드 검색어, 수집 파라미터."""
from __future__ import annotations

import os
from pathlib import Path

# ── 인증 ───────────────────────────────────────────────────
# https://developers.naver.com 에서 애플리케이션 등록 후 '검색' API 사용 설정
CLIENT_ID = os.environ.get("NAVER_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("NAVER_CLIENT_SECRET", "")

API_URL = "https://openapi.naver.com/v1/search/shop.json"

# ── 저장소 ─────────────────────────────────────────────────
DB_PATH = Path(os.environ.get("NAVER_SHOP_DB", Path(__file__).resolve().parent.parent / "data" / "naver_shop.db"))

# ── 대상 범위 ──────────────────────────────────────────────
# 응답의 category1 이 이 값일 때만 '범위 안'으로 보고 검색어 확장에 사용한다.
# (범위 밖 결과도 raw_items 에는 저장하지만 확장 재료로 쓰지 않음)
TARGET_CATEGORY1 = {"패션의류"}

# 시드: 의류 대표 명사. 이후 category3/4·브랜드로 자동 확장된다.
SEED_QUERIES = [
    # 여성
    "여성 원피스", "여성 블라우스", "여성 니트", "여성 가디건", "여성 코트", "여성 패딩",
    "여성 슬랙스", "여성 청바지", "여성 스커트", "여성 티셔츠", "여성 자켓", "트렌치코트",
    # 남성
    "남성 셔츠", "남성 니트", "남성 코트", "남성 패딩", "남성 슬랙스", "남성 청바지",
    "남성 정장", "남성 티셔츠", "남성 맨투맨", "남성 후드티", "남성 자켓", "남성 조거팬츠",
    # 공용/기타
    "바람막이", "플리스 자켓", "경량패딩", "롱패딩", "레깅스", "트레이닝복",
    "잠옷", "남성 속옷", "여성 속옷", "브라렛", "히트텍 내의", "수영복",
    "아동복", "유아 내복", "교복", "작업복",
]

# ── 수집 파라미터 ──────────────────────────────────────────
DISPLAY = 100               # 1회 최대 100
MAX_START = 1000            # API 제한: start <= 1000
SORTS = ("sim", "date", "asc", "dsc")
EXCLUDE = "used:rental:cbshop"  # 중고/렌탈/해외직구 제외
REQUEST_INTERVAL_SEC = 0.12     # 초당 10회 미만 유지
SATURATION_PAGES = 2            # 연속 N페이지 신규 브랜드 0이면 해당 (검색어,정렬) 중단

# 확장 정책
EXPAND_FROM_CATEGORY_LEVELS = (3, 4)  # category3/4 이름을 새 검색어로
EXPAND_FROM_BRAND = True              # 처음 본 브랜드를 역검색
MIN_BRAND_LEN = 2                     # 너무 짧은 브랜드 문자열은 확장 제외
