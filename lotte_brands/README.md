# 롯데쇼핑(lotteshopping.com) 점포별 입점 브랜드 수집 – API 조사 결과

조사일: 2026-12-05 · 도구: Playwright(Chromium) + requests/BeautifulSoup

## 0. robots.txt (사본: `robots_20261205.txt`)

- `User-agent: *` → `/store`, `/etc`, `/search` 등 **Allow**
- 주요 **Disallow**: `/*/search/result`, `/*/resources/`, `/*/resources-lddi/`, 이미지·css·js 파일, `/*/cscenter/consult/nonMemberWrite` 등
- 층별 안내(`/store/floor`, `/store/floorDetailAjax`)와 사이트맵(`/etc/sitemap`)은 허용 범위.
- 검색 결과 페이지(`/search/result`)는 Disallow 의도로 보여 **수집에는 쓰지 않음**(2번 확인용으로 1회만 열람).
- Crawl-delay 지정은 없음. 수집기는 요청 간 1.5~2.0초 간격.

## 1. 층 클릭 시 발생하는 요청 (강남점 0013)

JSON API는 없음. 층 정보는 **HTML 조각(text/html)** 으로 내려옴.

| 단계 | 요청 | 응답 |
|---|---|---|
| 페이지 로드 | `GET /store/floor?cstrCd=0013` (document) | 전체 HTML. 동/층 목록이 `.floor-item` 요소에 **서버 렌더링**됨 |
| 로드 직후 | `GET /search/getGnbSearch?cstrCd=0013` (XHR) | 헤더 검색 패널 HTML (지점 선택 팝업 포함) |
| 로드 직후·층 클릭 | `GET /store/floorDetailAjax?cstrCd=0013&cstrTownCd=C00401&flrCd=08&_=<timestamp>` (XHR, jQuery `cache:false`) | 해당 층 브랜드 목록 HTML 조각 |
| (참고) 지도 버튼 | `/service/shoppingMapAjax` (JS에 존재, 이번엔 호출 안 함) | 매장 지도 |

- 층 클릭 핸들러 `getFloorDetail(el)`가 `.floor-item`의 `data-cstrCd / data-cstrTownCd / data-flrCd`로 위 Ajax를 호출하고, 이미 받은 층은 다시 요청하지 않음.
- `_` 파라미터는 캐시 방지용 타임스탬프 → 생략해도 됨. `X-Requested-With: XMLHttpRequest` 헤더를 붙여 호출.
- 강남점은 동(`cstrTownCd`)이 3개: C00401 백화점(8F~B2), C00402 더콘란샵(2F,1F,P), C00403 문화센터(7F~B1). `cstrTownCd` 값은 점포마다 같은 코드(C00401…)가 재사용되고 이름(`cstrTownNm`)만 다름(예: 의왕점 FINE VILLE / PLAY VILLE / GLASS VILLE, 은평·0394 '본동').

### 1-1. 층 목록 요소 `.floor-item[data-cstrtowncd]` (`/store/floor` HTML 안)

| 속성 | 예 | 의미 |
|---|---|---|
| `floor-index` | `8F`, `B1`, `P`, `PH`, `MF`, `GF` | 층 표기 |
| `data-cstrCd` | `0013` | 점포 코드 |
| `data-cstrTownCd` | `C00401` | 동(건물) 코드 |
| `data-cstrTownNm` | `백화점` | 동 이름 |
| `data-flrCd` | `08`, `B1`, `P` | 층 코드(Ajax 파라미터) |
| `disabled` (있으면) | | UI에서 비활성(대개 주차장 등 브랜드 없음) – Ajax는 정상 응답 |

※ 같은 클래스의 data 속성 없는 `.floor-item`이 다른 UI용으로 중복 존재 → `[data-cstrtowncd]`로 걸러야 함.

### 1-2. `floorDetailAjax` 응답(HTML 조각) 구조와 필드

```
div.__floor-title
  b                       → 층 표기 (예: 1F)
  span.__floor            → 층 설명 (예: 해외패션ㅣ화장품ㅣ시계ㆍ보석)
ul.__category-list        data-shpgMapUseYn(지도 사용 Y/N), data-flrImgPathWeb, data-flrImgNmWeb(층 도면 이미지)
  li[category-type]       → 대분류 탭 (‘all’=전체 탭, 데이터 중복 아님)
div.__category-item
  div[category-type="화장품"]           → 대분류(카테고리)
    div.__item-wrap
      div.__item-title                  → 중분류(세부카테고리, 예: 가전/가구/서비스)
      ul.__item-list > li.__item        → 브랜드(매장) 1건
          data-cstrCd      점포 코드
          data-brndCd      브랜드 코드 (0xxxxxx=일반 브랜드, Bxxxxxx=편의시설/서비스, Fxxxxxx=식음 등)
          data-cstrShopNo  매장 번호 (SHP + 17자리, 점포 내 고유 – 중복 0건 확인)
          data-flrCd       층 코드
          data-lrclsCd     대분류 코드(6자리). ※ 화면 카테고리와 1:1 아님(예: 100000이 리빙/가전·F&B·화장품에 걸침)
          onclick=goDetail(this)  → 브랜드 상세(이번 범위 밖)
        div.__brand        → 브랜드명
        div.__desc span    → 매장 전화번호 (없는 경우 있음: 951건 중 52건)
        button.__pin       → 지도 핀 (지도 사용 층만): data-cstrShopNo, data-cstrTownCd, data-cstrFlrCd
```

## 2. 브랜드 검색('나이키') 시 요청

| 동작 | 요청 | 응답 |
|---|---|---|
| 검색창 입력(자동완성) | `POST /search/autocomplete` body `q=나이키` (form-urlencoded, XHR) | **JSON** |
| Enter | `GET /search/result?cstrCd=0013&searchTerm=나이키` (document) | 검색 결과 전체 HTML(서버 렌더링, 별도 XHR 없음) |

자동완성 응답 필드:

```json
{"resultCode":"0000",
 "resultList":["나이키","나이키키즈","나이키골프", ...],   // 검색어 후보 문자열 배열(최대 10개)
 "resultMsg":"OK, 전송 성공"}
```

→ 자동완성은 점포·층 정보가 없는 단순 키워드 목록이라 수집에는 부적합. 검색 결과 페이지는 robots.txt Disallow이므로 쓰지 않는 것이 맞음. **층별 수집은 `floorDetailAjax`로 충분함.**

## 3. 테스트 점포 수집 결과

| 점포코드 | 점포명 | 구분 | 층(전체) | 브랜드 있는 층 | 행 수 | 편의시설 제외 |
|---|---|---|---:|---:|---:|---:|
| 0013 | 강남점 | 백화점/서울 | 21 | 12 | 345 | 321 |
| 0406 | 의왕점 | 프리미엄 아울렛 | 10 | 7 | 270 | 253 |
| 0343 | 서울역점 | 아울렛 | 4 | 3 | 92 | 81 |
| 0401 | 은평점 | 쇼핑몰 | 10 | 7 | 171 | 154 |
| 0394 | 본점 에비뉴엘(추정) | 백화점(사이트맵 미등재) | 11 | 9 | 73 | 51 |
| 합계 | | | 56 | 38 | **951** | 860 |

층별 수: `floor_brand_counts.csv` / 전체 행: `lotte_store_brands.csv` (UTF-8 BOM, 엑셀에서 바로 열림)

CSV 컬럼: 점포코드, 점포명, 구분, 동, 층, 브랜드명, 카테고리(대분류 탭), 세부카테고리(중분류), 브랜드코드, 매장번호, 대분류코드, 연락처
- '브랜드'에는 안내데스크·ATM·주차정산·라운지 같은 **편의시설(카테고리=편의시설, 코드 B…)도 포함**됨. 순수 브랜드만 쓰려면 `카테고리 != 편의시설`로 거르면 됨.

### 0394에 대해
- `/etc/sitemap`의 57개 코드에 **없음**. 하지만 `/store/floor?cstrCd=0394`는 정상 동작.
- 페이지 상단·사이드바 점포명은 '본점'(0001)으로 표시되고, 층 구성(1F·B1 해외부틱, 3F/B1 '백화점연결', 5F 10 꼬르소 꼬모, 7~8F 롯데시네마)과 매장명(에비뉴엘 라운지·에비뉴엘 바)으로 볼 때 **본점 에비뉴엘**로 판단(공식 명칭 확인은 안 됨).
- 본점(0001) 층 페이지에는 '백화점' 동(C00401)만 있어 0394와 겹치지 않음 → 전체 수집 시 0394를 따로 추가해야 에비뉴엘이 빠지지 않음. 비슷하게 사이트맵에 없는 하위 코드(영플라자, 잠실 에비뉴엘·월드몰 등)가 더 있을 수 있음.

## 4. 점포 목록 (`stores.json`)

`/etc/sitemap`의 '지점안내' 영역에서 `/store/main?cstrCd=XXXX` 링크 58개 → 고유 코드 57개
(0349 수원이 '백화점'과 '타임빌라스'에 중복). 구분: 백화점 30(서울10·경기인천8·지방12), 프리미엄 아울렛 6, 아울렛 11, 쇼핑몰 10, 타임빌라스 1(중복).

## 5. 실행

```bash
python3 scripts/parse_sitemap.py sitemap.html stores.json          # sitemap.html = /etc/sitemap 저장본
python3 scripts/collect.py stores.json out 0013 0406 0343 0401 0394  # 코드 나열, 57개 전체도 가능
```
57개 전체는 점포당 약 10~20층 × 1.5~2초 → 대략 30분 내외 예상.
