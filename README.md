# 내 매수 체크 차트

종목을 고르면 매수 전에 보는 네 가지를 한 화면에 보여주는 웹앱이에요.

- 맨 위 요약 카드: **MACD**, **MACD OSC**, **거래량**(직전 20봉 평균 대비 몇 배), **고점 대비 하락률**
- 아래 5단 차트: 캔들 + 이동평균(5·20·60·120) / 거래량 / MACD·시그널(▲골든 ▼데드) / MACD OSC / 고점 대비 하락률
- 일봉·주봉·월봉 전환, 차트 기간(3개월~3년), 고점 기준 기간(1개월~52주), MACD 기간 변경 가능
- 데이터: FinanceDataReader(네이버 금융 일봉), 실패하면 yfinance로 다시 시도. **API 키 필요 없음**

## 파일

| 파일 | 역할 |
|---|---|
| `app.py` | 앱 본체 |
| `requirements.txt` | 필요한 파이썬 라이브러리 목록 (Streamlit Cloud가 자동 설치) |
| `README.md` | 이 설명서 |

## 인터넷에 올리기 (무료, 약 15분)

1. **GitHub 가입** — github.com 에서 무료 계정을 만들어요.
2. **저장소 만들기** — 오른쪽 위 `+` → `New repository` → 이름(예: `my-stock-chart`) 입력 → `Public` → `Create repository`.
3. **파일 올리기** — 만든 저장소 화면에서 `uploading an existing file` 클릭 → `app.py`, `requirements.txt`, `README.md` 세 파일을 끌어다 놓기 → `Commit changes`.
4. **Streamlit Community Cloud 로그인** — share.streamlit.io 에서 `Continue with GitHub`로 로그인해요.
5. **앱 배포** — `Create app` → GitHub에서 배포 선택 → Repository는 방금 만든 저장소, Branch는 `main`, Main file path는 `app.py` → `Advanced settings`에서 Python 버전을 **3.12**로 → `Deploy`.
   몇 분 뒤 `https://원하는이름.streamlit.app` 주소가 생겨요.
6. **폰에서 열기** — 그 주소를 폰 브라우저로 열고, 메뉴에서 **홈 화면에 추가**를 누르면 앱처럼 쓸 수 있어요.

## 고치고 싶을 때

- **관심종목 바꾸기**: GitHub에서 `app.py`를 열고 연필(✏️) 아이콘 → 맨 위 `WATCHLIST` 부분을 고쳐요.
  ```python
  WATCHLIST = {
      "SK하이닉스": "000660",
      "삼성전자": "005930",
      "현대차": "005380",   # 이렇게 한 줄 추가
  }
  ```
  `Commit changes`를 누르면 잠시 뒤 앱에 자동으로 반영돼요.
- 목록에 없는 종목은 앱의 **다른 종목 검색** 칸에 이름(예: 현대차)이나 6자리 코드를 넣으면 돼요.

## 내 PC에서 먼저 돌려보기 (선택)

파이썬 3.10 이상이 깔려 있다면:

```bash
pip install -r requirements.txt
streamlit run app.py
```

브라우저에 `http://localhost:8501`이 열려요.

## 알아둘 점

- **분봉(15분봉 등)은 없어요.** 일봉·주봉·월봉만 돼요. 분봉이나 실시간 시세는 증권사 API(한국투자증권, 키움 등)가 필요해요.
- 데이터 출처에 따라 증권사 앱의 **통합시세(NXT 시간외 포함)**와 가격·거래량이 조금 다를 수 있어요.
- 장중에는 오늘 봉이 아직 완성되지 않은 상태예요. 시세는 10분마다 새로 받아요(설정 → 시세 다시 받기로 바로 갱신).
- 무료 서버라 **12시간 동안 아무도 안 열면 앱이 잠들어요.** 다음에 열 때 앱을 깨우는 버튼을 누르고 잠깐 기다리면 다시 켜져요.
- `Public` 저장소와 앱은 주소를 아는 사람이면 누구나 볼 수 있어요. 개인 정보는 넣지 마세요.
- 지표는 과거 가격으로 계산한 참고값이에요. 매매 판단과 책임은 본인에게 있어요.
