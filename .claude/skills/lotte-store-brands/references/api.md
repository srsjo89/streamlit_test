# lotteshopping.com 층·브랜드 API 상세 (2026-12-05 조사)

수집 스크립트가 깨졌을 때(`check` 실패, 구조 의심, 4xx) 구조가 바뀌었는지 이 문서와 대조한다.
각 요소 옆 `SEL.xxx`/`URL.xxx`는 `scripts/lotte_brands.py` 맨 위 정의의 항목 이름이다. 구조가 바뀌면 그 항목을 고친다.

## 목차
0. 변경 이력
1. 요청 흐름
2. `.floor-item` (층 목록)
3. `floorDetailAjax` 응답 구조
4. 하위 건물 탭 (`goBranchInfo`)
5. 검색 관련 요청 (수집에 쓰지 않음)
6. 점포 코드 메모

## 0. 변경 이력

| 날짜 | 내용 |
|---|---|
| 2026-12-05 | 최초 조사. 점검 기준값: 사이트맵 57, 잠실 하위 탭 3, 서울역(0343) 4개 층·92건 |

## 1. 요청 흐름

JSON API가 없다. 층 정보는 HTML 조각(text/html)으로 내려온다.

| 단계 | 요청 | 응답 |
|---|---|---|
| 지점 목록 | `GET /etc/sitemap` | '지점안내' 영역의 `/store/main?cstrCd=XXXX` 링크 (57개, 0349 수원은 백화점·타임빌라스 중복) |
| 하위 건물 | `GET /store/main?cstrCd=XXXX` (`URL.main`) | `button[data-cstrCd][onclick^=goBranchInfo]` 탭 (`SEL.branch_tab`) |
| 층 목록 | `GET /store/floor?cstrCd=XXXX` (`URL.floor`) | `.floor-item[data-cstrTownCd]` 가 서버 렌더링됨 (`SEL.floor_item`) |
| 층 상세 | `GET /store/floorDetailAjax?cstrCd=&cstrTownCd=&flrCd=&_=<ms>` (`URL.floor_ajax`, 헤더 `X-Requested-With: XMLHttpRequest`) | 층 브랜드 목록 HTML 조각 |
| (부수) | `GET /search/getGnbSearch?cstrCd=` | 헤더 검색 패널 HTML, 지점 선택 팝업(JSON 인라인: cstrCd, cstrDspNm, lrclsDtlCdNm, mdclsDtlCdNm, grpClsNm) |
| (부수) | `/service/shoppingMapAjax` | 매장 지도 (미사용) |

- `_` 는 jQuery `cache:false` 타임스탬프. 생략 가능.
- 페이지의 `getFloorDetail(el)` 이 `.floor-item` 의 data 속성으로 위 Ajax 를 호출한다.

## 2. `.floor-item[data-cstrtowncd]`

| 속성 | 예 | 의미 |
|---|---|---|
| `floor-index` | 8F, B1, P, PH, MF, GF | 층 표기 |
| `data-cstrCd` | 0013 | 점포 코드 |
| `data-cstrTownCd` | C00401 | 동(건물) 코드 — 점포마다 같은 값이 재사용됨 |
| `data-cstrTownNm` | 백화점 / 더콘란샵 / FINE VILLE / 본동 | 동 이름 |
| `data-flrCd` | 08, B1, P | 층 코드 |
| `disabled` | (있으면) | UI 비활성(대개 주차장). Ajax 는 정상 응답 |

data 속성 없는 `.floor-item` 이 다른 UI용으로 중복 존재한다.

## 3. `floorDetailAjax` 응답

```
div.__floor-title
  b                    층 표기
  span.__floor         층 설명 (예: 해외패션ㅣ화장품ㅣ시계ㆍ보석)        SEL.floor_desc
ul.__category-list     data-shpgMapUseYn, data-flrImgPathWeb, data-flrImgNmWeb (층 도면)
  li[category-type]    대분류 탭 ('all' = 전체 탭. 데이터 중복 아님)
div.__category-item
  div[category-type]   대분류 = CSV '카테고리'                        SEL.category
    div.__item-wrap                                                     SEL.item_wrap
      div.__item-title          중분류 = '세부카테고리'                  SEL.item_title
      ul.__item-list > li.__item  매장 1건                                 SEL.item
          data-cstrCd, data-brndCd, data-cstrShopNo, data-flrCd, data-lrclsCd, onclick=goDetail(this)
        div.__brand             브랜드명                                 SEL.brand
        div.__desc span         전화번호 (없을 수 있음)                  SEL.phone
        button.__pin            지도 핀 (지도 사용 층만): data-cstrShopNo, data-cstrTownCd, data-cstrFlrCd
```

- 원문 대조 신호(`SEL.raw_item_signals`): 조각 안의 `data-brndCd=` 개수가 매장 수와 같다(2026-12-05, 56개 층 전부 일치). `goDetail(`은 일부 매장(식당가 등)에 없어 더 적게 나온다.
- `brndCd`: 0xxxxxx 일반 브랜드, Bxxxxxx 편의시설·서비스, Fxxxxxx 식음 등.
- `cstrShopNo`: SHP+17자리, 점포 내 고유.
- `lrclsCd` 는 화면 카테고리와 1:1이 아니다(100000 이 리빙/가전·F&B·화장품에 걸침). 카테고리는 `category-type` 을 쓴다.
- '편의시설' 카테고리에는 안내데스크·ATM·라운지·주차정산 등이 들어 있어 브랜드 수를 셀 때 보통 제외한다.

## 4. 하위 건물 탭

지점 메인 페이지 상단 탭. 사이트맵·지점 팝업에는 없다.

| 부모 | 탭 → 코드 |
|---|---|
| 0001 본점 | 백화점 0001, 에비뉴엘 0394 |
| 0002 잠실점 | 백화점 0002, 에비뉴엘 0348, 월드몰 0409, 캐슬플라자 0375 |

하위 코드의 층 페이지 상단에는 부모 지점명이 표시된다. 부모 층 페이지에는 하위 건물이 들어 있지 않으므로(0001 은 '백화점' 동만) 따로 수집해야 빠지지 않는다. 지점 팝업의 `grpClsNm`(예: `백화점|에비뉴엘|영플라자`)은 그룹 이름일 뿐, 탭이 실제로 있는지와 다를 수 있다.

## 5. 검색 (수집에 쓰지 않음)

- 입력 중: `POST /search/autocomplete` body `q=나이키` → `{"resultCode":"0000","resultList":["나이키","나이키키즈",…],"resultMsg":"OK, 전송 성공"}` — 검색어 후보만 있다.
- Enter: `GET /search/result?cstrCd=&searchTerm=` → 서버 렌더링 HTML. robots.txt `Disallow: /*/search/result` 대상이라 수집하지 않는다.

## 6. 테스트 기록 (2026-12-05)

| 코드 | 점포 | 층(브랜드 있는 층) | 행 | 편의시설 제외 |
|---|---|---|---:|---:|
| 0013 | 강남점 | 21(12) | 345 | 321 |
| 0406 | 의왕 프리미엄아울렛 | 10(7) | 270 | 253 |
| 0343 | 서울역 아울렛 | 4(3) | 92 | 81 |
| 0401 | 은평 쇼핑몰 | 10(7) | 171 | 154 |
| 0394 | 본점 에비뉴엘 | 11(9) | 73 | 51 |
