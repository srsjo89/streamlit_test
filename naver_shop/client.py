"""네이버 쇼핑 검색 API 클라이언트 (재시도·속도 제한·호출 수 집계)."""
from __future__ import annotations

import time
from typing import Any

import requests

from . import config


class QuotaExceeded(RuntimeError):
    pass


class NaverShopClient:
    def __init__(self, client_id: str | None = None, client_secret: str | None = None,
                 interval: float = config.REQUEST_INTERVAL_SEC):
        self.client_id = client_id or config.CLIENT_ID
        self.client_secret = client_secret or config.CLIENT_SECRET
        if not (self.client_id and self.client_secret):
            raise RuntimeError("NAVER_CLIENT_ID / NAVER_CLIENT_SECRET 환경변수를 설정하세요.")
        self.interval = interval
        self.calls = 0
        self._last = 0.0
        self.session = requests.Session()
        self.session.headers.update({
            "X-Naver-Client-Id": self.client_id,
            "X-Naver-Client-Secret": self.client_secret,
        })

    def search(self, query: str, start: int = 1, display: int = config.DISPLAY,
               sort: str = "sim") -> dict[str, Any]:
        params = {"query": query, "start": start, "display": display, "sort": sort,
                  "exclude": config.EXCLUDE}
        for attempt in range(4):
            wait = self.interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            resp = self.session.get(config.API_URL, params=params, timeout=10)
            self.calls += 1
            if resp.status_code == 200:
                return resp.json()
            body = resp.text[:200]
            # 429: 속도 초과 → 대기 후 재시도 / 일일 한도 초과도 429로 옴
            if resp.status_code == 429:
                if "limit" in body.lower() and "quota" in body.lower():
                    raise QuotaExceeded(body)
                time.sleep(2 ** attempt)
                continue
            if resp.status_code >= 500:
                time.sleep(2 ** attempt)
                continue
            raise RuntimeError(f"API 오류 {resp.status_code}: {body}")
        raise RuntimeError(f"재시도 초과: {query} start={start} sort={sort}")
