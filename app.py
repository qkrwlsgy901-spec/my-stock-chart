"""내 매수 체크 차트 (Streamlit 앱)

[관심종목] 화면: 트레이딩뷰 왓치리스트처럼 그룹별 표(현재가·대비·등락률·거래량). 종목을 누르면 차트로 넘어가요.
[차트] 화면: 종목 하나를 아래 다섯 칸으로 보여줘요.
1) 캔들 + 이동평균(5·20·60·120) + 일목구름
2) 거래량
3) MACD · 시그널
4) MACD OSC
5) 고점 대비 하락률
차트 아래에는 매수 전에 보는 네 가지(MACD, OSC, 거래량, 고점 대비)를 카드로 요약해요.

시세: 국내주식·코스피·코스닥·미국 주식·ETF는 한국투자증권 Open API로 실시간(키가 있을 때),
지수·환율·선물·금리는 야후 파이낸스(지연). 일봉은 FinanceDataReader(네이버 금융)·야후 파이낸스.
지표는 과거 가격으로 계산한 참고값이에요. 매매 판단과 책임은 본인에게 있어요.
"""

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import streamlit as st
from streamlit.runtime.scriptrunner import add_script_run_ctx, get_script_run_ctx

# 앱이 도는 동안 오른쪽 위에 뜨는 '운동하는 사람' 그림 대신 빙글빙글 도는 동그라미를 보여 줘요.
# 무거운 라이브러리(pandas·plotly)를 불러오기 전에 먼저 넣어서, 앱이 막 깨어났을 때도 동그라미가 보여요.
LOADING_CSS = """
<style>
[data-testid="stStatusWidgetRunningIcon"] {
  width: 1.6rem !important;
  height: 1.6rem !important;
}
[data-testid="stStatusWidgetRunningIcon"] > * {
  display: none !important;
}
[data-testid="stStatusWidgetRunningIcon"]::after {
  content: "";
  box-sizing: border-box;
  width: 1.1rem;
  height: 1.1rem;
  border-radius: 50%;
  border: 2.5px solid rgba(128, 128, 128, 0.25);
  border-top-color: #FF4B4B;
  animation: mbc-spin 0.8s linear infinite;
}
@keyframes mbc-spin {
  to { transform: rotate(360deg); }
}
/* 차트 화면에서 지금 화면을 저장하는 보이지 않는 칸이 자리를 차지하지 않게 해요 */
.st-key-screen_saver {
  display: none !important;
}
</style>
"""
if __name__ == "__main__":
    st.html(LOADING_CSS)

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import requests
from plotly.subplots import make_subplots

# 관심종목 기본 목록(그룹별). 관심종목을 저장한 적 없는 기기에서 처음 보이는 목록이에요.
# kind: kr = 국내주식(6자리 코드), kr_index = 국내지수(0001 코스피, 1001 코스닥, 2001 코스피200),
#       us = 미국 주식·ETF(티커), yahoo = 야후 파이낸스 심볼(지수·환율·선물·금리, 지연 시세)
HOLDINGS = "내 보유"  # 맨 앞 그룹: 내가 가진 종목(차트 화면의 💼 버튼으로 넣고 빼요)
KR_ETF_GROUP, US_ETF_GROUP = "국내 ETF", "해외 ETF"  # 업종별 돈의 흐름을 보는 ETF 그룹(장 시간이 달라 나눠요)
OLD_ETF_GROUP = "지수 ETF (실시간)"  # 예전 그룹 이름. 저장된 목록을 고칠 때 이 종목들은 '해외 ETF'로 옮겨요
DEFAULT_GROUPS = [
    {"name": HOLDINGS, "items": []},
    {"name": "지수", "items": [
        {"name": "코스피", "kind": "kr_index", "sym": "0001"},
        {"name": "코스닥", "kind": "kr_index", "sym": "1001"},
        {"name": "S&P500", "kind": "yahoo", "sym": "^GSPC"},
        {"name": "나스닥", "kind": "yahoo", "sym": "^IXIC"},
        {"name": "나스닥100", "kind": "yahoo", "sym": "^NDX"},
        {"name": "다우", "kind": "yahoo", "sym": "^DJI"},
        {"name": "니케이225", "kind": "yahoo", "sym": "^N225"},
    ]},
    {"name": KR_ETF_GROUP, "items": [  # 업종마다 거래가 많은 대표 ETF 하나씩
        {"name": "반도체 · KODEX", "kind": "kr", "sym": "091160"},
        {"name": "2차전지 · KODEX", "kind": "kr", "sym": "305720"},
        {"name": "자동차 · KODEX", "kind": "kr", "sym": "091180"},
        {"name": "조선 · SOL", "kind": "kr", "sym": "466920"},  # SOL 조선TOP3플러스
        {"name": "방산 · PLUS", "kind": "kr", "sym": "449450"},  # PLUS K방산
        {"name": "원전 · HANARO", "kind": "kr", "sym": "434730"},  # HANARO 원자력iSelect
        {"name": "은행 · KODEX", "kind": "kr", "sym": "091170"},
        {"name": "증권 · KODEX", "kind": "kr", "sym": "102970"},
        {"name": "바이오 · KODEX", "kind": "kr", "sym": "244580"},
        {"name": "인터넷 · TIGER", "kind": "kr", "sym": "157490"},  # TIGER 소프트웨어(네이버·카카오 비중이 커요)
        {"name": "건설 · KODEX", "kind": "kr", "sym": "117700"},
        {"name": "철강 · KODEX", "kind": "kr", "sym": "117680"},
    ]},
    {"name": US_ETF_GROUP, "items": [  # 미국 지수 ETF + 섹터 ETF(SPDR 11개 + 반도체 SMH)
        {"name": "SPY · S&P500", "kind": "us", "sym": "SPY"},
        {"name": "QQQ · 나스닥100", "kind": "us", "sym": "QQQ"},
        {"name": "DIA · 다우", "kind": "us", "sym": "DIA"},
        {"name": "EWY · 한국", "kind": "us", "sym": "EWY"},
        {"name": "XLK · 기술", "kind": "us", "sym": "XLK"},
        {"name": "SMH · 반도체", "kind": "us", "sym": "SMH"},
        {"name": "XLC · 통신", "kind": "us", "sym": "XLC"},
        {"name": "XLY · 경기소비", "kind": "us", "sym": "XLY"},
        {"name": "XLF · 금융", "kind": "us", "sym": "XLF"},
        {"name": "XLV · 헬스케어", "kind": "us", "sym": "XLV"},
        {"name": "XLI · 산업재", "kind": "us", "sym": "XLI"},
        {"name": "XLE · 에너지", "kind": "us", "sym": "XLE"},
        {"name": "XLB · 소재", "kind": "us", "sym": "XLB"},
        {"name": "XLP · 필수소비", "kind": "us", "sym": "XLP"},
        {"name": "XLU · 유틸", "kind": "us", "sym": "XLU"},
        {"name": "XLRE · 부동산", "kind": "us", "sym": "XLRE"},
    ]},
    {"name": "외환", "items": [
        {"name": "달러/원", "kind": "yahoo", "sym": "KRW=X"},
        {"name": "유로/원", "kind": "yahoo", "sym": "EURKRW=X"},
        {"name": "엔/원", "kind": "yahoo", "sym": "JPYKRW=X"},
        {"name": "달러/엔", "kind": "yahoo", "sym": "JPY=X"},
    ]},
    {"name": "국내주식", "items": [
        {"name": "SK하이닉스", "kind": "kr", "sym": "000660"},
        {"name": "삼성전자", "kind": "kr", "sym": "005930"},
    ]},
    {"name": "해외주식", "items": [
        {"name": "MSFT", "kind": "us", "sym": "MSFT"},
        {"name": "AAPL", "kind": "us", "sym": "AAPL"},
        {"name": "NFLX", "kind": "us", "sym": "NFLX"},
        {"name": "NVDA", "kind": "us", "sym": "NVDA"},
        {"name": "TSLA", "kind": "us", "sym": "TSLA"},
    ]},
    {"name": "선물·금리", "items": [
        {"name": "나스닥100 선물", "kind": "yahoo", "sym": "NQ=F"},
        {"name": "다우 선물", "kind": "yahoo", "sym": "YM=F"},
        {"name": "미국채 10년", "kind": "yahoo", "sym": "^TNX"},
    ]},
]
WATCHLIST_VERSION = 2  # 저장 형식 번호. 2 = '국내 ETF'·'해외 ETF' 그룹이 생긴 뒤
KR_ETF_CODES = frozenset(it["sym"] for g in DEFAULT_GROUPS if g["name"] == KR_ETF_GROUP for it in g["items"])
# 미국 ETF가 한국투자증권에서 조회되는 거래소 코드(미리 알려 두면 거래소를 찾느라 묻는 횟수가 줄어요)
US_KNOWN_EXCHANGES = {"QQQ": "NAS", "SMH": "NAS", **{s: "AMS" for s in (
    "SPY", "DIA", "EWY", "XLK", "XLC", "XLY", "XLF", "XLV", "XLI", "XLE", "XLB", "XLP", "XLU", "XLRE")}}
KINDS = ("kr", "kr_index", "us", "yahoo")
REALTIME_KINDS = ("kr", "kr_index", "us")  # 한국투자증권 키가 있으면 실시간
KR_INDEX = {  # 국내지수 코드: (이름, FinanceDataReader 심볼, 야후 심볼)
    "0001": ("코스피", "KS11", "^KS11"),
    "1001": ("코스닥", "KQ11", "^KQ11"),
    "2001": ("코스피200", "KS200", "^KS200"),
}
RATE_SYMBOLS = ("^TNX", "^FVX", "^TYX", "^IRX")  # 미국 국채금리(%)
VIEWS = ["📋 관심종목", "📈 차트"]
TABLE_REFRESH_SECONDS = 5  # 관심종목 표 자동 새로고침 간격(초). 시세는 뒤에서 받아 두니 표는 기다리지 않아요

# 지표 기본값 (증권사 MTS 기본값과 같아요)
MACD_FAST, MACD_SLOW, MACD_SIGNAL = 12, 26, 9
MA_WINDOWS = (5, 20, 60, 120)

# 색 (한국식: 상승 빨강, 하락 파랑)
UP, DOWN = "#E5383B", "#2D6BD8"
MA_COLORS = ("#F59E0B", "#38BDF8", "#22A35A", "#9CA3AF")
MACD_COLOR, SIGNAL_COLOR, DD_COLOR = "#F28C28", "#2E9E5B", "#7C5CFA"
# 일목균형표 구름: 전환선 9, 기준선 26, 선행스팬2 52 (증권사·트레이딩뷰 기본값)
ICHIMOKU = (9, 26, 52)
CLOUD_SHIFT = ICHIMOKU[1] - 1  # 선행스팬은 이번 봉을 1로 세어 26봉째 자리에 그려요(트레이딩뷰와 같아요)
CLOUD_UP, CLOUD_DOWN = "rgba(229, 56, 59, 0.16)", "rgba(45, 107, 216, 0.16)"  # 양운 빨강, 음운 파랑
SPAN_A_COLOR, SPAN_B_COLOR = "rgba(229, 56, 59, 0.6)", "rgba(45, 107, 216, 0.6)"  # 선행스팬1, 선행스팬2
# 차트 칸 높이 비율 (위에서부터 가격, 거래량, MACD, OSC, 고점 대비 하락률)
PANEL_HEIGHTS = (0.36, 0.13, 0.18, 0.15, 0.18)

TIMEFRAMES = ["일봉", "주봉", "월봉"]
LIVE_TIMEFRAMES = ["15분봉", "일봉", "주봉", "월봉"]  # 실시간 모드에서만 15분봉
BAR_UNIT = {"15분봉": "봉", "일봉": "일", "주봉": "주", "월봉": "개월"}
PERIODS = {"3개월": 3, "6개월": 6, "1년": 12, "2년": 24, "3년": 36}
MINUTE_PERIODS = {"1일": 1, "2일": 2, "3일": 3, "5일": 5}
DEFAULT_PERIOD = {"15분봉": "2일", "일봉": "6개월", "주봉": "2년", "월봉": "3년"}
PEAK_WINDOWS = {"1개월": 21, "3개월": 63, "6개월": 126, "1년(52주)": 250}  # 거래일 수
HISTORY_YEARS = 10  # 지표를 정확하게 계산하려고 넉넉히 받아요
LISTING_CACHE_URL = (
    "https://raw.githubusercontent.com/FinanceData/fdr_krx_data_cache/"
    "refs/heads/master/data/listing/krx/{}.csv"
)
CODE_PATTERN = re.compile(r"^\d{4}[0-9A-Z]{2}$")  # 005930, 0001A0 같은 6자리 종목코드


# [데이터 받아오기]
def clean_ohlcv(raw):
    """데이터 소스마다 조금씩 다른 결과를 Open/High/Low/Close/Volume 일봉 표로 맞춰요."""
    if raw is None or len(raw) == 0:
        return pd.DataFrame()
    df = raw.copy()
    df.columns = [str(c).strip().title() for c in df.columns]
    need = ["Open", "High", "Low", "Close", "Volume"]
    if not set(need).issubset(df.columns):
        return pd.DataFrame()
    df = df[need].apply(pd.to_numeric, errors="coerce")
    idx = pd.DatetimeIndex(pd.to_datetime(df.index))
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    df.index = idx.normalize()
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df = df[df["Close"] > 0].copy()
    for col in ("Open", "High", "Low"):  # 거래정지일처럼 시가·고가·저가가 0으로 오는 날 보정
        bad = df[col].isna() | (df[col] <= 0)
        df.loc[bad, col] = df.loc[bad, "Close"]
    df["High"] = df[["Open", "High", "Close"]].max(axis=1)
    df["Low"] = df[["Open", "Low", "Close"]].min(axis=1)
    df["Volume"] = df["Volume"].fillna(0)
    return df.astype(float)


@st.cache_data(ttl=600, show_spinner=False)
def load_prices(code, market=None):
    """일봉 시세를 받아와요. (표, 데이터 출처)를 돌려줘요. 10분 동안은 다시 받지 않아요."""
    return download_prices(code, market)


@st.cache_data(ttl=60 * 60 * 3, max_entries=200, show_spinner=False)
def load_prices_long(code, market=None):
    """실시간 차트용 일봉. 최근 2주는 한국투자증권 일봉으로 덮어쓰니까(merge_live_daily) 3시간 동안 다시 써요.
    같은 종목을 다시 열 때 10년치를 또 받지 않아서 차트가 빨리 떠요."""
    return download_prices(code, market)


def download_prices(code, market=None):
    """국내주식 일봉(약 10년)을 네이버 금융(FinanceDataReader)에서, 안 되면 야후 파이낸스에서 받아요."""
    start = (date.today() - timedelta(days=365 * HISTORY_YEARS)).isoformat()
    problems = []

    try:
        import FinanceDataReader as fdr

        df = clean_ohlcv(fdr.DataReader(code, start))
        if not df.empty:
            return df, "FinanceDataReader(네이버 금융)"
        problems.append("FinanceDataReader: 받은 데이터가 없어요")
    except Exception as e:  # 네트워크 문제, 사이트 구조 변경 등
        problems.append(f"FinanceDataReader: {e}")

    try:
        import yfinance as yf

        market = (market or "").upper()
        if market.startswith("KOSDAQ"):
            suffixes = [".KQ"]
        elif market.startswith("KOSPI"):
            suffixes = [".KS"]
        else:
            suffixes = [".KS", ".KQ"]
        for suffix in suffixes:
            raw = yf.Ticker(code + suffix).history(start=start, auto_adjust=False)
            df = clean_ohlcv(raw)
            if not df.empty:
                return df, "yfinance(야후 파이낸스)"
        problems.append("yfinance: 받은 데이터가 없어요")
    except Exception as e:
        problems.append(f"yfinance: {e}")

    raise RuntimeError(" / ".join(problems))


@st.cache_data(ttl=60 * 60 * 12, show_spinner=False)
def load_listing():
    """종목명 검색용 상장 종목 목록(Code, Name, Market, Marcap)."""
    lst = None
    try:
        import FinanceDataReader as fdr

        lst = fdr.StockListing("KRX")
    except Exception:
        # 한국거래소 접속이 막히면 FinanceDataReader가 매일 올려두는 목록 파일을 직접 읽어요.
        # 주말·휴일 파일은 시가총액이 비어 있어서, 시가총액이 들어 있는 가장 최근 파일을 골라요.
        backup = None
        for back in range(10):
            day = (date.today() - timedelta(days=back)).isoformat()
            try:
                cand = pd.read_csv(LISTING_CACHE_URL.format(day), dtype={"Code": str})
            except Exception:
                continue
            if "Marcap" in cand.columns and pd.to_numeric(cand["Marcap"], errors="coerce").notna().any():
                lst = cand
                break
            if backup is None:
                backup = cand
        if lst is None:
            lst = backup
    if lst is None or len(lst) == 0:
        raise RuntimeError("종목 목록을 받아오지 못했어요")

    cols = {str(c).lower(): c for c in lst.columns}
    out = pd.DataFrame(
        {
            "Code": lst[cols["code"]].astype(str).str.strip().str.zfill(6),
            "Name": lst[cols["name"]].astype(str).str.strip(),
            "Market": lst[cols["market"]].astype(str) if "market" in cols else "",
            "Marcap": pd.to_numeric(lst[cols["marcap"]], errors="coerce") if "marcap" in cols else np.nan,
        }
    )
    return out.reset_index(drop=True)


@st.cache_data(ttl=600, show_spinner=False)
def yahoo_history(sym):
    """야후 파이낸스 일봉(약 10년). 해외 지수·환율·선물·금리·미국 주식 차트에 써요."""
    problems = []
    try:
        import yfinance as yf

        df = clean_ohlcv(yf.Ticker(sym).history(period="10y", interval="1d", auto_adjust=False))
        if not df.empty:
            return df
        problems.append("yfinance: 받은 데이터가 없어요")
    except Exception as e:
        problems.append(f"yfinance: {e}")
    try:
        import FinanceDataReader as fdr

        start = (date.today() - timedelta(days=365 * HISTORY_YEARS)).isoformat()
        df = clean_ohlcv(fdr.DataReader("YAHOO:" + sym, start))
        if not df.empty:
            return df
        problems.append("FinanceDataReader: 받은 데이터가 없어요")
    except Exception as e:
        problems.append(f"FinanceDataReader: {e}")
    raise RuntimeError(" / ".join(problems))


@st.cache_data(ttl=600, show_spinner=False)
def kr_index_history(code):
    """국내지수 일봉. FinanceDataReader(한국거래소 지수)를 먼저, 안 되면 야후 파이낸스."""
    _, fdr_sym, yahoo_sym = KR_INDEX[code]
    try:
        import FinanceDataReader as fdr

        start = (date.today() - timedelta(days=365 * HISTORY_YEARS)).isoformat()
        df = clean_ohlcv(fdr.DataReader(fdr_sym, start))
        if not df.empty:
            return df, "FinanceDataReader(한국거래소)"
    except Exception:
        pass
    return yahoo_history(yahoo_sym), "yfinance(야후 파이낸스)"


def load_history(item, live=False):
    """종목 종류에 맞는 곳에서 일봉을 받아요. (일봉 표, 데이터 출처)
    live: 실시간 차트라서 최근 며칠을 한국투자증권 값으로 덮어쓸 때(국내주식은 더 오래 받아 둔 걸 써요)."""
    kind, sym = item["kind"], item["sym"]
    if kind == "kr":
        return (load_prices_long if live else load_prices)(sym, item.get("market"))
    if kind == "kr_index":
        return kr_index_history(sym)
    if kind == "us":
        try:
            return yahoo_history(sym), "yfinance(야후 파이낸스)"
        except Exception as yahoo_error:
            if kis_config() is None:
                raise
            try:  # 야후가 막히면 한국투자증권 일봉(최근 약 300거래일)으로
                return kis_us_daily(sym), "한국투자증권"
            except Exception as kis_error:
                raise RuntimeError(f"{yahoo_error} / 한국투자증권: {kis_error}") from None
    return yahoo_history(sym), "yfinance(야후 파이낸스)"


def ticker_frame(data, sym):
    """yf.download 결과(종목이 여러 개면 2단 열)에서 한 종목 표만 꺼내요."""
    if isinstance(data.columns, pd.MultiIndex):
        for level in range(data.columns.nlevels):
            if sym in data.columns.get_level_values(level):
                return data.xs(sym, axis=1, level=level)
        raise KeyError(sym)
    return data


@st.cache_data(ttl=60, show_spinner=False)
def yahoo_quotes(syms):
    """야후 파이낸스 지연 시세를 한 번에 받아요(1분 동안은 다시 받지 않아요). {심볼: 시세 또는 오류}"""
    try:
        import yfinance as yf

        data = yf.download(
            list(syms), period="7d", interval="1d", group_by="ticker",
            auto_adjust=False, progress=False, threads=True,
        )
    except Exception as e:
        return {s: {"error": f"yfinance: {e}"} for s in syms}
    out = {}
    for s in syms:
        try:
            df = ticker_frame(data, s).dropna(subset=["Close"])
            out[s] = daily_quote(df) if len(df) else {"error": "야후 파이낸스에 시세가 없어요"}
        except Exception as e:
            out[s] = {"error": f"yfinance: {e}"}
    return out


def daily_quote(df):
    """일봉 마지막 두 줄로 현재가·전일 대비·등락률·거래량을 만들어요."""
    close = df["Close"].astype(float)
    last = float(close.iloc[-1])
    prev = float(close.iloc[-2]) if len(close) > 1 else np.nan
    change = last - prev
    volume = float(df["Volume"].iloc[-1]) if "Volume" in df.columns and pd.notna(df["Volume"].iloc[-1]) else 0.0
    return {
        "price": last, "base": prev, "change": change,
        "pct": change / prev * 100 if prev and prev == prev else np.nan,
        "volume": volume, "time": f"{pd.Timestamp(df.index[-1]):%m-%d}",
    }


# [지표 계산]
def to_timeframe(daily, timeframe):
    """일봉을 주봉·월봉으로 묶어요. 각 봉의 날짜는 그 기간의 마지막 거래일이에요."""
    if timeframe == "일봉":
        return daily.copy()
    tmp = daily.assign(LastDay=daily.index)
    agg = {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum", "LastDay": "last"}
    rule = "W-FRI" if timeframe == "주봉" else "ME"
    try:
        out = tmp.resample(rule).agg(agg)
    except ValueError:  # 오래된 pandas는 월말을 "M"으로 써요
        out = tmp.resample("M").agg(agg)
    out = out.dropna(subset=["Close"])
    out.index = pd.DatetimeIndex(out.pop("LastDay"))
    out.index.name = None
    return out


def mid_price(df, n):
    """n봉 동안의 (최고가 + 최저가) / 2. 일목균형표의 기본 계산이에요."""
    return (df["High"].rolling(n).max() + df["Low"].rolling(n).min()) / 2


def add_indicators(df, fast=MACD_FAST, slow=MACD_SLOW, signal=MACD_SIGNAL):
    """이동평균, 일목구름, MACD, 시그널, OSC, 거래량 평균, 골든·데드크로스 표시를 붙여요."""
    out = df.copy()
    close = out["Close"]
    for n in MA_WINDOWS:
        out[f"MA{n}"] = close.rolling(n).mean()

    # 일목균형표 구름: 선행스팬1 = (전환선 + 기준선) / 2, 선행스팬2 = 52봉 (최고가 + 최저가) / 2
    tenkan_n, kijun_n, span_b_n = ICHIMOKU
    out["CloudA"] = (mid_price(out, tenkan_n) + mid_price(out, kijun_n)) / 2  # 이 봉에서 계산한 값
    out["CloudB"] = mid_price(out, span_b_n)
    out["SpanA"] = out["CloudA"].shift(CLOUD_SHIFT)  # 이 봉 자리에 그려지는 구름(25봉 전에 계산한 값)
    out["SpanB"] = out["CloudB"].shift(CLOUD_SHIFT)

    # EMA(N): 이번 봉 EMA = 종가 × k + 직전 EMA × (1 − k), k = 2 / (N + 1)
    ema_fast = close.ewm(span=fast, adjust=False).mean()
    ema_slow = close.ewm(span=slow, adjust=False).mean()
    out["MACD"] = ema_fast - ema_slow  # MACD = EMA(12) − EMA(26)
    out["Signal"] = out["MACD"].ewm(span=signal, adjust=False).mean()  # 시그널 = MACD의 EMA(9)
    out["OSC"] = out["MACD"] - out["Signal"]  # OSC = MACD − 시그널

    out["VolMA20"] = out["Volume"].rolling(20).mean()  # 차트에 그리는 20봉 평균
    out["VolPrev20"] = out["Volume"].shift(1).rolling(20).mean()  # 직전 20봉 평균(이번 봉 제외)

    prev_osc = out["OSC"].shift(1)
    out["Golden"] = (prev_osc <= 0) & (out["OSC"] > 0)  # MACD가 시그널을 위로 뚫음
    out["Dead"] = (prev_osc >= 0) & (out["OSC"] < 0)  # MACD가 시그널을 아래로 뚫음
    return out


def drawdown_from_peak(daily, window):
    """최근 window 거래일의 최고가 대비 몇 % 아래인지. (하락률 시계열, 최고가, 최고가 날짜)"""
    peak = daily["High"].rolling(window, min_periods=1).max()
    dd = (daily["Close"] / peak - 1.0) * 100
    recent = daily["High"].iloc[-window:]
    return dd, float(recent.max()), recent.idxmax()


# [화면 글귀]
def fmt(x, signed=False):
    """큰 값은 정수로, 작은 값일수록 소수 자리를 늘려서 보여줘요(환율처럼 값이 작은 종목의 MACD용)."""
    if pd.isna(x):
        return "-"
    size = abs(x)
    spec = ",.0f" if size >= 100 else ",.2f" if size >= 1 else ",.3f" if size >= 0.01 else ",.4f"
    return format(x, ("+" if signed else "") + spec)


def price_decimals(item, value):
    """가격을 소수 몇 자리까지 보여줄지. 국내주식 0, 환율 2~3, 금리 3, 나머지 2."""
    size = abs(value) if value is not None and value == value else 0
    if item["kind"] == "kr":
        return 0
    if item["kind"] == "yahoo" and item["sym"] in RATE_SYMBOLS:
        return 3
    if item["kind"] == "yahoo" and item["sym"].endswith("=X"):
        return 2 if size >= 1000 else 3
    return 2 if size >= 1 else 4


def fmt_num(value, decimals, signed=False):
    if value is None or pd.isna(value):
        return "-"
    return format(value, ("+" if signed else "") + f",.{decimals}f")


def fmt_volume(value):
    """거래량을 트레이딩뷰처럼 짧게(1.27M, 318.17K). 거래량이 없는 종목은 빈칸."""
    if value is None or pd.isna(value) or value <= 0:
        return ""
    for unit, size in (("B", 1e9), ("M", 1e6), ("K", 1e3)):
        if value >= size:
            return f"{value / size:.2f}{unit}"
    return f"{value:,.0f}"


def price_text(item, value):
    """차트 화면용 가격 글자: 국내주식은 '원', 미국 주식은 '$'를 붙여요."""
    text = fmt_num(value, price_decimals(item, value))
    if item["kind"] == "kr":
        return text + "원"
    if item["kind"] == "us":
        return "$" + text
    return text


def osc_state(now, before):
    if now > 0:
        return "시그널 위 · 오르는 힘 커지는 중" if now > before else "시그널 위 · 오르는 힘 줄어드는 중"
    return "시그널 아래 · 내리는 힘 줄어드는 중" if now > before else "시그널 아래 · 내리는 힘 커지는 중"


def last_cross(ind):
    crosses = ind[ind["Golden"] | ind["Dead"]]
    if crosses.empty:
        return "최근 골든·데드크로스 없음"
    when = crosses.index[-1]
    kind = "골든크로스" if crosses["Golden"].iloc[-1] else "데드크로스"
    bars_ago = len(ind) - 1 - ind.index.get_loc(when)
    ago = "이번 봉" if bars_ago == 0 else f"{bars_ago}봉 전"
    return f"최근 {kind}: {when:%Y-%m-%d} ({ago})"


# [차트]
def panel_domains(heights, gaps):
    """칸 높이 비율과 칸 사이 간격(그림 전체 대비)으로 각 칸의 세로 범위를 위에서부터 계산해요."""
    room, total = 1 - sum(gaps), sum(heights)
    top, domains = 1.0, []
    for i, h in enumerate(heights):
        bottom = max(top - room * h / total, 0.0)
        domains.append((bottom, top))
        top = bottom - (gaps[i] if i < len(gaps) else 0)
    return domains


def future_index(index, timeframe, count):
    """구름을 미리 그릴 자리(마지막 봉 다음 count개)의 날짜·시간. 휴장일은 모르니 평일만 세요."""
    last = index[-1]
    if timeframe == "15분봉":
        recent = index[index >= last - pd.Timedelta(days=7)]
        slots = sorted({(t.hour, t.minute) for t in recent})  # 최근 봉들에 나온 시각들(장 시간)
        day = last.normalize()
        out = [day + pd.Timedelta(hours=h, minutes=m) for h, m in slots if (h, m) > (last.hour, last.minute)]
        while len(out) < count:
            day += pd.Timedelta(days=1)
            if day.weekday() < 5:
                out += [day + pd.Timedelta(hours=h, minutes=m) for h, m in slots]
        return pd.DatetimeIndex(out[:count])
    if timeframe == "일봉":
        return pd.bdate_range(last + pd.Timedelta(days=1), periods=count)
    if timeframe == "주봉":  # 주봉 날짜는 그 주의 마지막 거래일이라, 다음 주 금요일부터 세요
        week_end = last + pd.Timedelta(days=(4 - last.weekday()) % 7)
        return pd.DatetimeIndex([week_end + pd.Timedelta(weeks=k) for k in range(1, count + 1)])
    month_end = last + pd.offsets.MonthEnd(0)  # 월봉: 이번 달 말일 다음 달부터
    return pd.DatetimeIndex([month_end + pd.offsets.MonthEnd(k) for k in range(1, count + 1)])


def cloud_values(view, count=CLOUD_SHIFT):
    """차트에 그릴 선행스팬1·2 값. 보이는 봉 수 + 앞으로 미리 그릴 count칸 길이예요."""
    def one(col_now, col_raw):
        future = np.full(count, np.nan)
        raw = view[col_raw].to_numpy(float)[-count:]  # 마지막 count개 봉에서 계산한 값이 앞으로 그려져요
        future[count - len(raw):] = raw
        return np.concatenate([view[col_now].to_numpy(float), future])

    return one("SpanA", "CloudA"), one("SpanB", "CloudB")


def cloud_paths(span_a, span_b):
    """선행스팬1·2 사이를 칠할 조각들. 두 선이 엇갈리는 점에서 잘라 양운·음운 색을 바꿔요.
    가로 자리는 가로축 칸 번호(0, 1, 2…)예요. 돌려주는 값: [(SVG 경로, 양운인지), ...]"""
    pieces = []
    top, bottom, up = [], [], None  # 지금 조각의 선행스팬1 점들, 선행스팬2 점들, 양운인지

    def close_piece():
        if len(top) >= 2:
            points = top + bottom[::-1]
            pieces.append(("M " + " L ".join(f"{x:.3f},{y:.10g}" for x, y in points) + " Z", up))

    for i, (a, b) in enumerate(zip(span_a, span_b)):
        if not (np.isfinite(a) and np.isfinite(b)):
            close_piece()
            top, bottom, up = [], [], None
            continue
        now_up = bool(a >= b)
        if up is not None and now_up != up:  # 직전 봉과 이 봉 사이에서 두 선이 만나요
            a0, b0 = top[-1][1], bottom[-1][1]
            t = (a0 - b0) / ((a0 - b0) - (a - b))
            cross = (i - 1 + t, a0 + t * (a - a0))
            top.append(cross)
            bottom.append(cross)
            close_piece()
            top, bottom = [cross], [cross]
        top.append((i, float(a)))
        bottom.append((i, float(b)))
        up = now_up
    close_piece()
    return pieces


def build_figure(view, timeframe, params, interactive=False, decimals=0, cloud=False):
    """가격·거래량·MACD·OSC·고점 대비 하락률 5단 차트를 만들어요. decimals는 가격 소수 자리, cloud는 일목구름."""
    fast, slow, signal = params
    unit = BAR_UNIT[timeframe]
    # 가로축 글씨: 15분봉은 날짜 아래 줄에 시간, 일·주봉은 날짜, 월봉은 연.월
    x_format = {"15분봉": "%m.%d<br>%H:%M", "월봉": "%Y.%m"}.get(timeframe, "%y.%m.%d")
    x = view.index.strftime(x_format)
    labels = list(x)
    # 구름은 가로축 칸 번호로 그려요. 날짜 글씨가 겹치는 칸이 있으면 번호가 어긋나서 그리지 않아요.
    cloud = cloud and len(set(labels)) == len(labels)

    ma_legend = " ".join(f"<span style='color:{c}'>{n}</span>" for n, c in zip(MA_WINDOWS, MA_COLORS))
    cloud_legend = " · <span style='color:#888'>일목구름</span>" if cloud else ""
    titles = (
        f"가격 · 이동평균 {ma_legend}{cloud_legend}",
        f"거래량 · <span style='color:#888'>20{unit} 평균선</span>",
        f"<span style='color:{MACD_COLOR}'>MACD({fast},{slow})</span> · "
        f"<span style='color:{SIGNAL_COLOR}'>Signal({signal})</span> · ▲골든 ▼데드",
        "MACD OSC (MACD − Signal)",
        "고점 대비 하락률 (%)",
    )
    fig = make_subplots(
        rows=5, cols=1, shared_xaxes=True, row_heights=list(PANEL_HEIGHTS), subplot_titles=titles,
    )

    # ① 일목구름(맨 밑에 깔아요) + 캔들 + 이동평균
    if cloud:
        future = list(future_index(view.index, timeframe, CLOUD_SHIFT).strftime(x_format))
        span_a, span_b = cloud_values(view)
        for path, up in cloud_paths(span_a, span_b):
            fig.add_shape(type="path", path=path, fillcolor=CLOUD_UP if up else CLOUD_DOWN,
                          line=dict(width=0), layer="below", row=1, col=1)
        for y, color, name in ((span_a, SPAN_A_COLOR, "선행스팬1"), (span_b, SPAN_B_COLOR, "선행스팬2")):
            fig.add_trace(
                go.Scatter(x=labels + future, y=y, mode="lines", line=dict(color=color, width=0.8),
                           name=name, hoverinfo="skip"),
                row=1, col=1,
            )
    when = view.index.strftime(x_format.replace("<br>", " "))  # 캔들을 누르면 맨 윗줄에 날짜(시간)
    candle_text = [
        f"<b>{d}</b><br>시 {o:,.{decimals}f}<br>고 {h:,.{decimals}f}<br>저 {lo:,.{decimals}f}<br>종 {c:,.{decimals}f}"
        for d, o, h, lo, c in zip(when, view["Open"], view["High"], view["Low"], view["Close"])
    ]
    fig.add_trace(
        go.Candlestick(
            x=x, open=view["Open"], high=view["High"], low=view["Low"], close=view["Close"],
            increasing=dict(line=dict(color=UP), fillcolor=UP),
            decreasing=dict(line=dict(color=DOWN), fillcolor=DOWN),
            text=candle_text, hoverinfo="text", name="가격",
        ),
        row=1, col=1,
    )
    for n, color in zip(MA_WINDOWS, MA_COLORS):
        fig.add_trace(
            go.Scatter(x=x, y=view[f"MA{n}"], mode="lines", line=dict(color=color, width=1.2),
                       name=f"{n}이평", hoverinfo="skip"),
            row=1, col=1,
        )

    # ② 거래량
    vol_colors = np.where(view["Close"] >= view["Open"], UP, DOWN)
    fig.add_trace(go.Bar(x=x, y=view["Volume"], marker_color=vol_colors, name="거래량"), row=2, col=1)
    fig.add_trace(
        go.Scatter(x=x, y=view["VolMA20"], mode="lines", line=dict(color="#888", width=1),
                   name=f"20{unit} 평균", hoverinfo="skip"),
        row=2, col=1,
    )

    # ③ MACD · 시그널 + 골든/데드크로스 표시
    macd = view["MACD"].to_numpy()
    golden, dead = view["Golden"].to_numpy(bool), view["Dead"].to_numpy(bool)
    fig.add_trace(go.Scatter(x=x, y=macd, mode="lines", line=dict(color=MACD_COLOR, width=1.6), name="MACD"), row=3, col=1)
    fig.add_trace(
        go.Scatter(x=x, y=view["Signal"], mode="lines", line=dict(color=SIGNAL_COLOR, width=1.2), name="Signal"),
        row=3, col=1,
    )
    fig.add_trace(
        go.Scatter(x=x[golden], y=macd[golden], mode="markers", name="골든크로스",
                   marker=dict(symbol="triangle-up", size=10, color=UP)),
        row=3, col=1,
    )
    fig.add_trace(
        go.Scatter(x=x[dead], y=macd[dead], mode="markers", name="데드크로스",
                   marker=dict(symbol="triangle-down", size=10, color=DOWN)),
        row=3, col=1,
    )

    # ④ MACD OSC
    osc_colors = np.where(view["OSC"] >= 0, UP, DOWN)
    fig.add_trace(go.Bar(x=x, y=view["OSC"], marker_color=osc_colors, name="OSC"), row=4, col=1)

    # ⑤ 고점 대비 하락률
    fig.add_trace(
        go.Scatter(x=x, y=view["DD"], mode="lines", fill="tozeroy", line=dict(color=DD_COLOR, width=1.4),
                   name="고점 대비"),
        row=5, col=1,
    )

    for row in (3, 4):
        fig.add_hline(y=0, line=dict(color="gray", width=1, dash="dot"), row=row, col=1)

    fig.update_layout(
        height=1060, showlegend=False, hovermode="x unified", bargap=0.15,
        margin=dict(l=4, r=4, t=40, b=4), dragmode="pan" if interactive else False,
    )
    fig.update_xaxes(type="category", nticks=6, showgrid=False, rangeslider_visible=False, tickangle=0,
                     tickfont_size=11)
    # 가격·거래량 칸 아래에도 날짜(15분봉은 날짜와 시간)를 보여 줘요. 글씨가 들어갈 만큼 그 칸들 아래를 벌려요.
    label_gap = 0.072 if timeframe == "15분봉" else 0.058
    domains = panel_domains(PANEL_HEIGHTS, (label_gap, label_gap, 0.042, 0.042))
    for row, (bottom, top) in enumerate(domains, start=1):
        fig.update_yaxes(domain=[bottom, top], row=row, col=1)
        fig.layout.annotations[row - 1].y = top  # 칸 제목도 칸 위로 옮겨요
    for row in (1, 2):
        fig.update_xaxes(showticklabels=True, row=row, col=1)
    fig.update_yaxes(side="right", tickformat=",", hoverformat=",.0f")
    fig.update_yaxes(hoverformat=f",.{decimals}f", row=1, col=1)
    fig.update_yaxes(tickformat="~s", row=2, col=1)
    fig.update_yaxes(hoverformat=",.2f", row=3, col=1)
    fig.update_yaxes(hoverformat=",.2f", row=4, col=1)
    fig.update_yaxes(ticksuffix="%", tickformat=".0f", hoverformat=".1f", row=5, col=1)
    fig.update_annotations(font_size=12, x=0, xanchor="left")
    return fig


# [실시간 시세: 한국투자증권 Open API]
# Streamlit 앱 설정의 Secrets 칸에 아래처럼 넣으면 실시간 모드가 켜져요. 키는 코드나 GitHub에 절대 넣지 마세요.
#   [kis]
#   app_key = "발급받은 App Key"
#   app_secret = "발급받은 App Secret"
#   env = "real"  # 모의투자 키라면 "demo"
# 이 앱은 시세 조회만 해요. 주문하는 기능은 넣지 않았어요.
KST = ZoneInfo("Asia/Seoul")
KIS_URL = {"real": "https://openapi.koreainvestment.com:9443", "demo": "https://openapivts.koreainvestment.com:29443"}
REFRESH_SECONDS = 10  # 장중 자동 새로고침 간격(초)
MINUTE_DAYS = 5  # 15분봉 계산에 쓰는 최근 거래일 수


def kis_config():
    """Secrets에 한국투자증권 키가 있으면 설정을, 없으면 None을 돌려줘요."""
    try:
        sec = st.secrets["kis"]
        key, secret = str(sec["app_key"]).strip(), str(sec["app_secret"]).strip()
        env = str(sec.get("env", "real")).strip().lower()
    except Exception:
        return None
    if not key or not secret:
        return None
    return {"key": key, "secret": secret, "env": "demo" if env in ("demo", "paper", "vps") else "real"}


@st.cache_resource(ttl=60 * 60 * 20, show_spinner=False)
def kis_token(env, key, secret):
    """접근 토큰(하루 유효)을 받아 20시간 동안 다시 써요. 새로 받을 때 증권사 알림톡이 올 수 있어요."""
    res = requests.post(
        KIS_URL[env] + "/oauth2/tokenP",
        json={"grant_type": "client_credentials", "appkey": key, "appsecret": secret},
        headers={"content-type": "application/json"},
        timeout=10,
    )
    try:
        body = res.json()
    except ValueError:
        body = {}
    if res.status_code != 200 or not body.get("access_token"):
        reason = body.get("error_description") or body.get("msg1") or ""
        raise RuntimeError(f"토큰 발급 실패 ({res.status_code}) {reason}".strip())
    return body["access_token"]


class KisTokenError(RuntimeError):
    """접근 토큰이 만료됐거나 잘못됐을 때(새로 받으면 돼요)."""


class KisRateLimitError(RuntimeError):
    """초당 호출 한도에 계속 걸렸을 때(다른 거래소 코드로 다시 물어봐도 소용없어요)."""


@st.cache_resource(show_spinner=False)
def kis_limiter():
    """한국투자증권 호출 간격을 지켜 주는 장치(앱 전체가 같이 써요). 공지 한도는 초당 20건이지만 실제로는
    초당 4~5건 근처에서도 한도에 걸려서, 초당 4건으로 시작해 막힘이 없으면 초당 5건까지만 빨라지고
    한도에 걸리면 바로 2배 느려져요. 표는 기다리지 않고 받아 둔 시세를 먼저 보여 줘요(quote_board)."""
    return {"lock": threading.Lock(), "next": 0.0, "gap": 0.25, "min_gap": 0.2, "max_gap": 1.0, "ok": 0, "slowed": 0.0}


@st.cache_resource(show_spinner=False)
def kis_http():
    """한국투자증권 서버와의 연결을 열어 두고 다시 써요. 앱 서버(미국)에서 한국까지 매번 새로 연결하면
    호출 한 번에 몇 배의 시간이 들어서, 연결을 붙잡아 두면 시세가 훨씬 빨리 와요."""
    session = requests.Session()
    adapter = requests.adapters.HTTPAdapter(pool_connections=2, pool_maxsize=12)
    session.mount("https://", adapter)
    return session


def _kis_wait(limiter, background=False):
    """차례가 올 때까지 기다려요. 뒤에서 하는 일(표 시세 새로 받기)은 앞에서 기다리는 호출(차트 등)이
    있으면 잠깐 비켜 줘요. 그래야 표 시세를 받는 중에 종목을 눌러도 차트가 늦지 않아요."""
    if not limiter:
        return
    if background:
        for _ in range(100):  # 최대 5초까지만 비켜 줘요
            with limiter["lock"]:
                if time.monotonic() >= limiter.get("fg_until", 0.0):
                    break
            time.sleep(0.05)
    with limiter["lock"]:
        now = time.monotonic()
        if not background:
            limiter["fg_until"] = now + 1.5
        wait = limiter["next"] - now
        limiter["next"] = max(now, limiter["next"]) + limiter["gap"]
    if wait > 0:
        time.sleep(wait)


def _kis_ok(limiter):
    """호출이 잘 될 때: 20번 연속 문제없으면 간격을 15% 줄여요(조금 빨라져요)."""
    if not limiter or "min_gap" not in limiter:
        return
    with limiter["lock"]:
        limiter["ok"] += 1
        if limiter["ok"] >= 20:
            limiter["ok"] = 0
            limiter["gap"] = max(limiter["min_gap"], limiter["gap"] * 0.85)


def _kis_cooldown(limiter, seconds):
    """호출 한도에 걸리면 모두 잠깐 쉬고(다른 호출들도 같이 늦춰요), 앞으로의 간격도 2배로 늘려요."""
    if limiter:
        with limiter["lock"]:
            now = time.monotonic()
            limiter["next"] = max(limiter["next"], now + seconds)
            limiter["limited"] = limiter.get("limited", 0) + 1
            if "max_gap" in limiter:
                if now - limiter["slowed"] > 1.0:  # 동시에 여러 번 걸려도 한 번만 늦춰요
                    limiter["gap"] = min(limiter["max_gap"], limiter["gap"] * 2)
                    limiter["slowed"] = now
                limiter["ok"] = 0
    else:
        time.sleep(seconds)


def _kis_note(limiter, seconds=None, problem=None):
    """호출 기록(몇 번, 평균 몇 초, 연결 문제)을 남겨요. 주소 끝에 ?debug=1 을 붙이면 표 아래에 보여요."""
    if not limiter:
        return
    with limiter["lock"]:
        if seconds is not None:
            limiter["calls"] = limiter.get("calls", 0) + 1
            limiter["secs"] = limiter.get("secs", 0.0) + seconds
        if problem:
            limiter["problems"] = limiter.get("problems", 0) + 1
            limiter["last_problem"] = problem[:120]


def _kis_call(cfg, token, path, tr_id, params):
    """한국투자증권 시세 조회 한 번. Streamlit 기능을 쓰지 않아서 여러 개를 동시에 불러도 돼요.
    초당 호출 한도에 걸리면 잠깐 쉬었다가 다시 시도해요."""
    headers = {
        "content-type": "application/json; charset=utf-8",
        "authorization": "Bearer " + token,
        "appkey": cfg["key"],
        "appsecret": cfg["secret"],
        "tr_id": tr_id,
        "custtype": "P",
        "tr_cont": "",
    }
    http = cfg.get("http") or requests  # 열어 둔 연결(kis_http)이 있으면 그걸로
    limiter = cfg.get("limiter")
    for attempt in range(3):
        _kis_wait(limiter, cfg.get("background", False))
        started = time.monotonic()
        try:
            res = http.get(KIS_URL[cfg["env"]] + path, headers=headers, params=params, timeout=10)
        except requests.RequestException as e:  # 열어 둔 연결이 끊겼으면 새로 연결해서 다시 해요
            _kis_note(limiter, problem=f"{type(e).__name__}: {e}")
            if attempt < 2:
                continue
            raise RuntimeError(f"한국투자증권 연결 문제 ({type(e).__name__})") from None
        _kis_note(limiter, time.monotonic() - started)
        try:
            body = res.json()
        except ValueError:
            body = {}
        if body.get("rt_cd") == "0":
            _kis_ok(limiter)
            return body
        msg_cd = body.get("msg_cd", "")
        if msg_cd == "EGW00201":  # 초당 호출 한도 초과
            _kis_cooldown(limiter, 0.6 * (attempt + 1))
            continue
        if msg_cd in ("EGW00121", "EGW00123"):  # 토큰이 만료됐거나 잘못됨
            raise KisTokenError(msg_cd)
        raise RuntimeError(f"{msg_cd or res.status_code} {str(body.get('msg1', '')).strip()}".strip())
    raise KisRateLimitError("EGW00201 한국투자증권 API 초당 호출 한도에 계속 걸렸어요")


def kis_run(fn, *args):
    """토큰을 붙여 fn(cfg, token, *args)를 불러요. 토큰이 거부되면 한 번 새로 받아서 다시 해요."""
    cfg = kis_config()
    if cfg is None:
        raise RuntimeError("한국투자증권 키가 설정되어 있지 않아요")
    cfg = {**cfg, "limiter": kis_limiter(), "http": kis_http()}
    for _ in range(2):
        token = kis_token(cfg["env"], cfg["key"], cfg["secret"])
        try:
            return fn(cfg, token, *args)
        except KisTokenError:
            kis_token.clear()
    raise RuntimeError("한국투자증권 접근 토큰이 계속 거부됐어요")


def kis_get(path, tr_id, params):
    """시세 조회 API를 불러요."""
    return kis_run(_kis_call, path, tr_id, params)


def _num(row, key):
    try:
        return float(str(row.get(key) or 0).replace(",", ""))
    except ValueError:
        return 0.0


def _signed(value, sign):
    """대비 부호(1 상한, 2 상승, 3 보합, 4 하한, 5 하락)를 값에 붙여요."""
    sign = str(sign or "")
    if sign in ("4", "5"):
        return -abs(value)
    if sign in ("1", "2"):
        return abs(value)
    if sign == "3":
        return 0.0
    return value


def _quote_kr(cfg, token, code):
    """국내주식 현재가. 통합(KRX+NXT) 시세를 먼저 시도하고, 안 되면 KRX 시세를 써요."""
    error = None
    for market in ("UN", "J"):
        try:
            body = _kis_call(
                cfg, token, "/uapi/domestic-stock/v1/quotations/inquire-price", "FHKST01010100",
                {"FID_COND_MRKT_DIV_CODE": market, "FID_INPUT_ISCD": code},
            )
        except (KisTokenError, KisRateLimitError):
            raise
        except RuntimeError as e:
            error = e
            continue
        out = body.get("output") or {}
        price = _num(out, "stck_prpr")
        if price <= 0:
            continue
        base = _num(out, "stck_sdpr")  # 전일 기준가
        change = price - base if base > 0 else _signed(_num(out, "prdy_vrss"), out.get("prdy_vrss_sign"))
        pct = change / base * 100 if base > 0 else _signed(_num(out, "prdy_ctrt"), out.get("prdy_vrss_sign"))
        return {"price": price, "base": base, "change": change, "pct": pct,
                "volume": _num(out, "acml_vol"), "market": market}
    raise RuntimeError(str(error) if error else "현재가를 받지 못했어요")


def _quote_kr_many(cfg, token, codes):
    """국내 종목 여러 개의 현재가를 한 번에(30개씩) 받아요. 관심종목 멀티종목 시세조회(KRX 시세).
    {코드: 시세}. 응답에 없는 코드는 빠져요."""
    got = {}
    for start in range(0, len(codes), 30):
        chunk = list(codes[start:start + 30])
        params = {}
        for n, code in enumerate(chunk, 1):
            params[f"FID_COND_MRKT_DIV_CODE_{n}"] = "J"
            params[f"FID_INPUT_ISCD_{n}"] = code
        body = _kis_call(cfg, token, "/uapi/domestic-stock/v1/quotations/intstock-multprice", "FHKST11300006", params)
        rows = body.get("output") or []
        for row in [rows] if isinstance(rows, dict) else rows:
            code = str(row.get("inter_shrn_iscd") or "").strip()
            if len(code) == 7 and code.startswith("A"):
                code = code[1:]
            price = _num(row, "inter2_prpr")
            if code not in chunk or price <= 0:
                continue
            base = _num(row, "inter2_sdpr") or _num(row, "inter2_prdy_clpr")  # 기준가(보통 전일 종가)
            sign = row.get("prdy_vrss_sign")
            change = price - base if base > 0 else _signed(_num(row, "inter2_prdy_vrss"), sign)
            pct = change / base * 100 if base > 0 else _signed(_num(row, "prdy_ctrt"), sign)
            got[code] = {"price": price, "base": base, "change": change, "pct": pct,
                         "volume": _num(row, "acml_vol"), "market": "J"}
    return got


def _quote_index(cfg, token, code):
    """국내지수 현재값(코스피 0001, 코스닥 1001, 코스피200 2001)."""
    body = _kis_call(
        cfg, token, "/uapi/domestic-stock/v1/quotations/inquire-index-price", "FHPUP02100000",
        {"FID_COND_MRKT_DIV_CODE": "U", "FID_INPUT_ISCD": code},
    )
    out = body.get("output") or {}
    price = _num(out, "bstp_nmix_prpr")
    if price <= 0:
        raise RuntimeError("지수 현재값이 비어 있어요")
    sign = out.get("prdy_vrss_sign")
    change = _signed(_num(out, "bstp_nmix_prdy_vrss"), sign)
    return {"price": price, "base": price - change, "change": change,
            "pct": _signed(_num(out, "bstp_nmix_prdy_ctrt"), sign), "volume": _num(out, "acml_vol")}


US_EXCHANGES = ("NAS", "NYS", "AMS")  # 나스닥, 뉴욕, 아멕스
US_DAYTIME = {"NAS": "BAQ", "NYS": "BAY", "AMS": "BAA"}  # 미국 주간거래(한국 낮 시간) 시세 코드


def us_daytime_session(now=None):
    """미국 주식 주간거래 시간(한국 시간 평일 10:00~18:00)인지."""
    now = now or datetime.now(KST)
    return now.weekday() < 5 and 10 <= now.hour < 18


def us_regular_session(now=None):
    """미국 정규장 시간인지(한국 시간 23:30~06:00, 서머타임이면 22:30~05:00). 넉넉하게 22:00~06:30으로 봐요."""
    now = now or datetime.now(KST)
    minutes = now.hour * 60 + now.minute
    if minutes >= 22 * 60:
        return now.weekday() < 5  # 월~금 밤
    if minutes < 6 * 60 + 30:
        return 1 <= now.weekday() <= 5  # 화~토 새벽
    return False


def quote_bucket(market, now=None):
    """관심종목 시세를 새로 받을 주기. 국내장은 5초, 미국 정규장은 10초(종목이 많아 한도 안에서 돌게),
    미국 주간거래 때는 5분, 닫혀 있으면 10분마다 바뀌는 번호를 돌려줘요. 번호가 같은 동안에는 받아 둔 시세를 다시 써요."""
    now = now or datetime.now(KST)
    if market == "kr":
        seconds = 5 if market_hours(now) else 600
    else:
        seconds = 10 if us_regular_session(now) else 300 if us_daytime_session(now) else 600
    return seconds, int(now.timestamp() // seconds)


@st.cache_resource(show_spinner=False)
def us_exchange_cache():
    """미국 종목이 어느 거래소 코드로 조회되는지 기억해 둬요(한 번 찾으면 다시 안 찾아요)."""
    return dict(US_KNOWN_EXCHANGES)


def _quote_us(cfg, token, sym, known):
    """미국 주식·ETF 현재가. 거래소를 모르면 나스닥 → 뉴욕 → 아멕스 순서로 찾아요."""
    first = known.get(sym)
    regular = ([first] if first else []) + [e for e in US_EXCHANGES if e != first]
    order = [US_DAYTIME[e] for e in regular] + regular if us_daytime_session() else regular
    if first and us_daytime_session():
        order = [US_DAYTIME[first], first] + [e for e in regular if e != first]
    error = None
    for excd in order:
        try:
            body = _kis_call(
                cfg, token, "/uapi/overseas-price/v1/quotations/price", "HHDFS00000300",
                {"AUTH": "", "EXCD": excd, "SYMB": sym},
            )
        except (KisTokenError, KisRateLimitError):
            raise
        except RuntimeError as e:
            error = e
            continue
        out = body.get("output") or {}
        last = _num(out, "last")
        if last <= 0:
            continue
        base = _num(out, "base")  # 전일 종가
        sign = out.get("sign")
        change = last - base if base > 0 else _signed(_num(out, "diff"), sign)
        pct = change / base * 100 if base > 0 else _signed(_num(out, "rate"), sign)
        known[sym] = next((r for r, d in US_DAYTIME.items() if d == excd), excd)
        return {"price": last, "base": base, "change": change, "pct": pct,
                "volume": _num(out, "tvol"), "excd": excd}
    raise RuntimeError(str(error) if error else f"{sym} 시세를 찾지 못했어요(미국 거래소에 없는 티커일 수 있어요)")


def _quote_any(cfg, token, kind, sym, known):
    if kind == "kr":
        return _quote_kr(cfg, token, sym)
    if kind == "kr_index":
        return _quote_index(cfg, token, sym)
    if kind == "us":
        return _quote_us(cfg, token, sym, known)
    raise RuntimeError(f"실시간 시세를 지원하지 않는 종류예요: {kind}")


@st.cache_data(ttl=600, max_entries=64, show_spinner=False)
def kis_quotes(specs, bucket=None, background=False):
    """(종류, 심볼) 여러 개의 실시간 시세. {"종류:심볼": 시세 또는 {"error": ...}}
    국내 ETF는 한 번에 30개씩 받고, 나머지는 2개씩 동시에 받아요(빠르기는 kis_limiter가 지켜요).
    bucket이 같으면 받아 둔 걸 다시 써요(quote_bucket). background: 뒤에서 받는 중이라 다른 호출에 비켜 줘요."""
    cfg = kis_config()
    if cfg is None:
        return {f"{k}:{s}": {"error": "한국투자증권 키가 설정되어 있지 않아요"} for k, s in specs}
    cfg = {**cfg, "limiter": kis_limiter(), "http": kis_http(), "background": background}
    known = us_exchange_cache()
    batch = [s for k, s in specs if k == "kr" and s in KR_ETF_CODES]
    results = {}
    for _ in range(2):
        try:
            token = kis_token(cfg["env"], cfg["key"], cfg["secret"])
        except Exception as e:
            return {f"{k}:{s}": {"error": str(e)} for k, s in specs}
        results, token_bad = {}, False
        if batch:
            try:
                results.update({f"kr:{c}": q for c, q in _quote_kr_many(cfg, token, batch).items()})
            except KisTokenError:
                token_bad = True
            except KisRateLimitError as e:
                results.update({f"kr:{c}": {"error": str(e)} for c in batch})
            except Exception:
                pass  # 한꺼번에 받기가 안 되면 아래에서 하나씩 받아요
        todo = [] if token_bad else [(k, s) for k, s in specs if f"{k}:{s}" not in results]
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = {(k, s): pool.submit(_quote_any, cfg, token, k, s, known) for k, s in todo}
            for (k, s), fut in futures.items():
                try:
                    results[f"{k}:{s}"] = fut.result()
                except KisTokenError:
                    token_bad = True
                except Exception as e:
                    results[f"{k}:{s}"] = {"error": str(e)}
        if not token_bad:
            return results
        kis_token.clear()
    return results


def now_text():
    return datetime.now(KST).strftime("%H:%M:%S")


@st.cache_data(ttl=3, show_spinner=False)
def kis_price(code):
    """국내주식 현재가(차트 화면용)."""
    return {**kis_run(_quote_kr, code), "time": now_text()}


@st.cache_data(ttl=3, show_spinner=False)
def kis_index_price(code):
    """국내지수 현재값(차트 화면용)."""
    return {**kis_run(_quote_index, code), "time": now_text()}


@st.cache_data(ttl=3, show_spinner=False)
def kis_us_price(sym):
    """미국 주식·ETF 현재가(차트 화면용)."""
    return {**kis_run(_quote_us, sym, us_exchange_cache()), "time": now_text()}


@st.cache_data(ttl=600, show_spinner=False)
def kis_us_daily(sym, pages=3):
    """미국 주식 일봉을 한국투자증권에서 받아요(한 번에 100거래일, 기준일을 당기며 pages번)."""
    known = us_exchange_cache()
    if sym not in known:
        kis_us_price(sym)  # 거래소 코드를 먼저 찾아 둬요
    excd = known.get(sym, "NAS")
    rows, bymd = [], ""
    for _ in range(pages):
        body = kis_get(
            "/uapi/overseas-price/v1/quotations/dailyprice", "HHDFS76240000",
            {"AUTH": "", "EXCD": excd, "SYMB": sym, "GUBN": "0", "BYMD": bymd, "MODP": "1"},
        )
        page = [r for r in (body.get("output2") or []) if r.get("xymd")]
        if not page:
            break
        rows += page
        oldest = min(r["xymd"] for r in page)
        bymd = (datetime.strptime(oldest, "%Y%m%d") - timedelta(days=1)).strftime("%Y%m%d")
        if len(page) < 100:
            break
        time.sleep(0.1)
    if not rows:
        raise RuntimeError("한국투자증권 일봉이 비어 있어요")
    df = pd.DataFrame(
        {
            "Open": [_num(r, "open") for r in rows],
            "High": [_num(r, "high") for r in rows],
            "Low": [_num(r, "low") for r in rows],
            "Close": [_num(r, "clos") for r in rows],
            "Volume": [_num(r, "tvol") for r in rows],
        },
        index=pd.to_datetime([r["xymd"] for r in rows], format="%Y%m%d"),
    )
    return clean_ohlcv(df)


@st.cache_data(ttl=10, show_spinner=False)
def kis_daily_recent(code, market):
    """최근 2주 일봉(오늘 포함). 일봉 차트의 마지막 며칠을 실시간 값으로 바꾸는 데 써요."""
    today = datetime.now(KST).date()
    body = kis_get(
        "/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice",
        "FHKST03010100",
        {
            "FID_COND_MRKT_DIV_CODE": market,
            "FID_INPUT_ISCD": code,
            "FID_INPUT_DATE_1": (today - timedelta(days=14)).strftime("%Y%m%d"),
            "FID_INPUT_DATE_2": today.strftime("%Y%m%d"),
            "FID_PERIOD_DIV_CODE": "D",
            "FID_ORG_ADJ_PRC": "0",
        },
    )
    rows = [r for r in (body.get("output2") or []) if r.get("stck_bsop_date")]
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(
        {
            "Open": [_num(r, "stck_oprc") for r in rows],
            "High": [_num(r, "stck_hgpr") for r in rows],
            "Low": [_num(r, "stck_lwpr") for r in rows],
            "Close": [_num(r, "stck_clpr") for r in rows],
            "Volume": [_num(r, "acml_vol") for r in rows],
        },
        index=pd.to_datetime([r["stck_bsop_date"] for r in rows], format="%Y%m%d"),
    )
    return clean_ohlcv(df)


def merge_live_daily(daily, recent):
    """기존 일봉의 마지막 며칠을 한국투자증권 일봉 값으로 바꿔요(오늘 봉은 장중에 계속 바뀌어요)."""
    if recent is None or recent.empty:
        return daily
    out = daily.copy()
    cols = ["Open", "High", "Low", "Close", "Volume"]
    for day, row in recent.iterrows():
        out.loc[day, cols] = row[cols].to_numpy()
    return out.sort_index()


def kis_minutes_of_day(code, day, market):
    """하루치 1분봉. day는 'YYYYMMDD'. 120개씩 시간을 거슬러 올라가며 받아요."""
    rows, hour = [], "200000"
    for _ in range(8):
        body = kis_get(
            "/uapi/domestic-stock/v1/quotations/inquire-time-dailychartprice",
            "FHKST03010230",
            {
                "FID_COND_MRKT_DIV_CODE": market,
                "FID_INPUT_ISCD": code,
                "FID_INPUT_HOUR_1": hour,
                "FID_INPUT_DATE_1": day,
                "FID_PW_DATA_INCU_YN": "Y",
                "FID_FAKE_TICK_INCU_YN": "",
            },
        )
        out = [r for r in (body.get("output2") or []) if r.get("stck_cntg_hour")]
        same_day = [r for r in out if str(r.get("stck_bsop_date") or day) == day]
        rows.extend(same_day)
        if not same_day or len(same_day) < len(out) or len(out) < 120:
            break
        earliest = min(r["stck_cntg_hour"] for r in same_day)
        if earliest <= "080000":
            break
        hour = earliest
        time.sleep(0.07)
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(
        {
            "Open": [_num(r, "stck_oprc") for r in rows],
            "High": [_num(r, "stck_hgpr") for r in rows],
            "Low": [_num(r, "stck_lwpr") for r in rows],
            "Close": [_num(r, "stck_prpr") for r in rows],
            "Volume": [_num(r, "cntg_vol") for r in rows],
        },
        index=pd.to_datetime([day + r["stck_cntg_hour"] for r in rows], format="%Y%m%d%H%M%S"),
    )
    df = df[~df.index.duplicated(keep="first")].sort_index()
    return df[df["Close"] > 0]


@st.cache_data(ttl=60 * 60 * 12, show_spinner=False)
def kis_past_minutes(code, day, market):
    return kis_minutes_of_day(code, day, market)


@st.cache_data(ttl=30, show_spinner=False)
def kis_today_minutes(code, day, market):
    return kis_minutes_of_day(code, day, market)


def kis_recent_minutes(code, market):
    """최근 거래일 며칠치 1분봉을 이어 붙여요. 지난 날짜는 12시간, 오늘은 30초 동안 다시 받지 않아요."""
    today = datetime.now(KST).date()
    frames, day = [], today
    for _ in range(12):
        if len(frames) >= MINUTE_DAYS:
            break
        if day.weekday() < 5:
            key = day.strftime("%Y%m%d")
            df = kis_today_minutes(code, key, market) if day == today else kis_past_minutes(code, key, market)
            if not df.empty:
                frames.append(df)
        day -= timedelta(days=1)
    return pd.concat(frames[::-1]).sort_index() if frames else pd.DataFrame()


def to_minutes(df, minutes=15):
    """1분봉을 n분봉으로 묶어요."""
    if df.empty:
        return df
    agg = {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}
    return df.resample(f"{minutes}min", label="left", closed="left").agg(agg).dropna(subset=["Close"])


def market_hours(now=None):
    """평일 08:00~20:00(KRX + NXT 거래 시간)인지."""
    now = now or datetime.now(KST)
    return now.weekday() < 5 and 8 <= now.hour < 20


def any_market_hours():
    """해외 시장까지 생각한 거래 시간: 평일 내내 + 토요일 아침 7시까지(미국 금요일 장)."""
    now = datetime.now(KST)
    return now.weekday() < 5 or (now.weekday() == 5 and now.hour < 7)


# [화면 구성]
# 관심종목은 이 기기의 브라우저(localStorage)에 저장해요. 앱을 닫았다 열어도 그대로 남아 있어요.
# 예전 형식(v1: 국내주식 [이름, 코드] 목록)이 남아 있으면 읽어서 새 형식(그룹)으로 옮겨요.
STORE_JS = """
export default function(component) {
    const { data, setStateValue } = component;
    const KEY = 'my-buy-check-watchlist-v2';
    const OLD_KEY = 'my-buy-check-watchlist-v1';
    const LAST_KEY = 'my-buy-check-last-v1';
    let stored = null;
    let last = null;
    try {
        if (data && typeof data.save === 'string') {
            window.localStorage.setItem(KEY, data.save);
        }
        if (data && typeof data.last === 'string') {
            window.localStorage.setItem(LAST_KEY, data.last);
        }
        last = window.localStorage.getItem(LAST_KEY);
        stored = window.localStorage.getItem(KEY);
        if (stored === null) {
            const old = window.localStorage.getItem(OLD_KEY);
            if (old !== null) {
                stored = JSON.stringify({ v1: JSON.parse(old) });
            }
        }
    } catch (e) {
        return;
    }
    if (stored !== null && stored !== (data ? data.seen : null)) {
        setStateValue('stored', stored);
    }
    const lastOut = last === null ? '' : last;
    if (lastOut !== (data ? data.last_seen : null)) {
        setStateValue('last', lastOut);
    }
}
"""
watchlist_store = st.components.v2.component("watchlist_store", js=STORE_JS)

# 봉 단위·차트 기간은 차트 부분만 다시 그려서 위의 저장 칸까지 돌지 않아요.
# 그래서 차트 안에 마지막 화면만 저장하는 작은 칸을 하나 더 둬요(앱으로 보내는 값은 없어요).
SCREEN_JS = """
export default function(component) {
    const { data } = component;
    try {
        if (data && typeof data.last === 'string') {
            window.localStorage.setItem('my-buy-check-last-v1', data.last);
        }
    } catch (e) {
        return;
    }
}
"""
screen_saver = st.components.v2.component("screen_saver", js=SCREEN_JS)

# 관심종목 표(트레이딩뷰 왓치리스트 모양). 줄을 누르면 그 종목 키를 'pick'으로 보내요.
# 그룹 이름을 누르면 접히고, 접힌 상태는 이 기기에 기억해요.
TABLE_CSS = """
.wl { font-size: 13px; line-height: 1.25; font-variant-numeric: tabular-nums; }
.hd, .row {
    display: grid;
    grid-template-columns: minmax(0, 1.55fr) minmax(0, 1.15fr) minmax(0, 0.95fr) minmax(0, 0.85fr) minmax(0, 0.8fr);
    column-gap: 6px;
    align-items: center;
}
.hd { font-size: 11px; opacity: 0.6; padding: 2px 4px 6px; border-bottom: 1px solid rgba(128, 128, 128, 0.25); }
.hd span:not(:first-child), .row span:not(.nm) { text-align: right; }
.row {
    padding: 10px 4px;
    border-bottom: 1px solid rgba(128, 128, 128, 0.14);
    cursor: pointer;
    -webkit-tap-highlight-color: transparent;
}
.row:hover, .row:active { background: rgba(128, 128, 128, 0.10); }
.row.cur { background: rgba(229, 56, 59, 0.08); }
.row span { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.row .nm { display: flex; align-items: flex-start; min-width: 0; overflow: visible; }
.nm b { font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
.nm em { flex: none; font-style: normal; font-size: 9px; line-height: 1; color: #D97706; margin-left: 3px; }
.up { color: #E5383B; }
.dn { color: #2D6BD8; }
.fl { opacity: 0.6; }
.vol { opacity: 0.75; }
.grp { padding: 12px 4px 6px; font-size: 12px; font-weight: 600; opacity: 0.75; cursor: pointer; user-select: none; }
.arw { display: inline-block; width: 14px; }
.cnt { margin-left: 6px; font-weight: 400; opacity: 0.6; }
.empty { padding: 4px 4px 12px 18px; font-size: 12px; opacity: 0.55; border-bottom: 1px solid rgba(128, 128, 128, 0.14); }
"""
TABLE_JS = """
export default function(component) {
    const { data, setTriggerValue, parentElement } = component;
    if (!data || !data.groups) {
        return;
    }
    const STORE = 'my-buy-check-collapsed-v1';
    let collapsed = {};
    try {
        collapsed = JSON.parse(window.localStorage.getItem(STORE) || '{}') || {};
    } catch (e) {
        collapsed = {};
    }
    let root = parentElement.querySelector('.wl');
    if (!root) {
        root = document.createElement('div');
        root.className = 'wl';
        parentElement.appendChild(root);
    }
    const esc = function (s) {
        return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    };
    const render = function () {
        const parts = ['<div class="hd"><span>종목</span><span>현재가</span><span>대비</span><span>등락률</span><span>거래량</span></div>'];
        data.groups.forEach(function (g) {
            const closed = !!collapsed[g.name];
            parts.push('<div class="grp" data-grp="' + esc(g.name) + '"><span class="arw">' + (closed ? '▸' : '▾') + '</span>'
                + esc(g.name) + '<span class="cnt">' + g.rows.length + '</span></div>');
            if (closed) {
                return;
            }
            if (!g.rows.length && g.hint) {
                parts.push('<div class="empty">' + esc(g.hint) + '</div>');
            }
            g.rows.forEach(function (r) {
                const tone = r.dir > 0 ? 'up' : (r.dir < 0 ? 'dn' : 'fl');
                parts.push('<div class="row' + (r.key === data.current ? ' cur' : '') + '" data-key="' + esc(r.key) + '">'
                    + '<span class="nm"><b>' + esc(r.name) + '</b>' + (r.delayed ? '<em>지연</em>' : '') + '</span>'
                    + '<span>' + esc(r.price) + '</span>'
                    + '<span class="' + tone + '">' + esc(r.chg) + '</span>'
                    + '<span class="' + tone + '">' + esc(r.pct) + '</span>'
                    + '<span class="vol">' + esc(r.vol) + '</span></div>');
            });
        });
        root.innerHTML = parts.join('');
        root.querySelectorAll('.grp').forEach(function (el) {
            el.onclick = function () {
                const name = el.getAttribute('data-grp');
                collapsed[name] = !collapsed[name];
                try {
                    window.localStorage.setItem(STORE, JSON.stringify(collapsed));
                } catch (e) {}
                render();
            };
        });
        root.querySelectorAll('.row').forEach(function (el) {
            el.onclick = function () {
                setTriggerValue('pick', el.getAttribute('data-key'));
            };
        });
    };
    render();
}
"""
watch_table = st.components.v2.component("watch_table", css=TABLE_CSS, js=TABLE_JS)


def item_key(item):
    return f"{item['kind']}:{item['sym']}"


def clean_item(raw):
    """저장된 종목 하나를 확인해요. 형식이 이상하면 None."""
    if not isinstance(raw, dict):
        return None
    kind, sym = str(raw.get("kind", "")), str(raw.get("sym", "")).strip()
    if kind not in KINDS or not sym or len(sym) > 20:
        return None
    if kind == "kr" and not CODE_PATTERN.match(sym):
        return None
    if kind == "kr_index" and sym not in KR_INDEX:
        return None
    name = str(raw.get("name") or sym).strip()[:40] or sym
    return {"name": name, "kind": kind, "sym": sym}


def clean_groups(raw):
    """저장된 그룹 목록을 확인해요. 형식이 이상하면 None."""
    if not isinstance(raw, list):
        return None
    groups = []
    for g in raw:
        if not isinstance(g, dict) or not str(g.get("name") or "").strip():
            continue
        items, seen = [], set()
        for it in g.get("items") or []:
            it = clean_item(it)
            if it and item_key(it) not in seen:
                seen.add(item_key(it))
                items.append(it)
        groups.append({"name": str(g["name"]).strip()[:30], "items": items})
    return groups


def default_groups():
    return json.loads(json.dumps(DEFAULT_GROUPS))  # 기본 목록을 건드리지 않게 복사해서 써요


def upgrade_groups(groups):
    """예전에 저장한 목록(버전 1)에 '국내 ETF'·'해외 ETF' 그룹을 넣어요. 예전 '지수 ETF (실시간)' 그룹 자리에 두고,
    그 그룹 종목은 '해외 ETF' 맨 앞으로 옮겨요. 이미 다른 그룹에 있는 종목은 또 넣지 않아요(한 종목은 한 곳에만)."""
    defaults = {g["name"]: g["items"] for g in default_groups()}
    old_at = next((i for i, g in enumerate(groups) if g["name"] == OLD_ETF_GROUP), None)
    old_items = groups[old_at]["items"] if old_at is not None else []
    out = [dict(g, items=list(g["items"])) for g in groups if g["name"] != OLD_ETF_GROUP]
    have = {item_key(it) for g in out for it in g["items"]}
    pos = old_at if old_at is not None else next((i + 1 for i, g in enumerate(out) if g["name"] == "지수"), 0)
    added = []
    for name, first in ((KR_ETF_GROUP, []), (US_ETF_GROUP, old_items)):
        group = next((g for g in out if g["name"] == name), None)
        if group is None:
            group = {"name": name, "items": []}
            added.append(group)
        for it in list(first) + defaults[name]:
            if item_key(it) not in have:
                group["items"].append(dict(it))
                have.add(item_key(it))
    return out[:pos] + added + out[pos:]


def with_holdings_first(groups):
    """'내 보유' 그룹이 늘 맨 앞에 오게 해요. 예전에 저장한 목록처럼 없으면 빈 그룹으로 만들어요."""
    holdings = next((g for g in groups if g["name"] == HOLDINGS), {"name": HOLDINGS, "items": []})
    return [holdings] + [g for g in groups if g["name"] != HOLDINGS]


def migrate_v1(pairs):
    """예전 관심종목(국내주식 이름·코드 목록)을 기본 그룹의 '국내주식' 자리에 넣어요."""
    groups = default_groups()
    stocks = []
    for pair in pairs if isinstance(pairs, list) else []:
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            it = clean_item({"name": pair[0], "kind": "kr", "sym": str(pair[1])})
            if it and all(item_key(it) != item_key(s) for s in stocks):
                stocks.append(it)
    for g in groups:
        if g["name"] == "국내주식":
            g["items"] = stocks
    return groups


def all_items(groups):
    return [it for g in groups for it in g["items"]]


def find_item(groups, key):
    return next((it for it in all_items(groups) if item_key(it) == key), None)


def first_stock(groups):
    """처음 보여 줄 종목: 내 보유의 국내 종목 → 다른 그룹의 국내 주식(업종 ETF 말고) → 아무 국내 종목 순서."""
    items = all_items(groups)
    held = [it for g in groups if g["name"] == HOLDINGS for it in g["items"] if it["kind"] == "kr"]
    kr = [it for it in items if it["kind"] == "kr"]
    stocks = [it for it in kr if it["sym"] not in KR_ETF_CODES]
    return (held or stocks or kr or items or [None])[0]


def default_group_name(item, names):
    """새 종목을 넣을 그룹 기본값: 국내주식 → 국내주식, 미국 → 해외주식, 환율 → 외환, 선물·금리 → 선물·금리."""
    if item["kind"] == "kr":
        wanted = "국내주식"
    elif item["kind"] == "us":
        wanted = "해외주식"
    elif item["sym"].endswith("=X"):
        wanted = "외환"
    elif item["sym"].endswith("=F") or item["sym"] in RATE_SYMBOLS:
        wanted = "선물·금리"
    else:
        wanted = "지수"
    return wanted if wanted in names else names[0]


def init_state():
    """처음 열었을 때 관심종목 목록, 지금 볼 종목, 화면을 정해요."""
    ss = st.session_state
    if "groups" not in ss:
        ss.groups = default_groups()
    if "current" not in ss:
        ss.current = first_stock(ss.groups)
    if "query" not in ss:
        ss.query = ""
    if "timeframe" not in ss:
        ss.timeframe = "일봉"
    if "view" not in ss:
        ss.view = VIEWS[0]


def screen_snapshot(state):
    """다시 열었을 때 돌아올 화면: 화면(관심종목·차트), 보던 종목, 봉 단위, 차트 기간. JSON 글자로 돌려줘요."""
    current = clean_item(state.get("current"))
    periods = {k: v for k, v in state.items() if isinstance(k, str) and k.startswith("period_") and isinstance(v, str)}
    snap = {
        "view": state.get("view_next") or state.get("view") or VIEWS[0],
        "current": current,
        "timeframe": state.get("timeframe") or "일봉",
        "periods": periods,
    }
    return json.dumps(snap, ensure_ascii=False, sort_keys=True)


def snapshot_updates(text):
    """저장해 둔 마지막 화면(JSON 글자)을 앱 상태로 되돌릴 값들로 바꿔요. 이상한 값은 버려요."""
    try:
        snap = json.loads(text) if text else None
    except Exception:
        snap = None
    if not isinstance(snap, dict):
        return {}
    updates = {}
    current = clean_item(snap.get("current"))
    if current:
        updates["current"] = current
    if snap.get("view") in VIEWS:
        updates["view"] = snap["view"]
    if snap.get("timeframe") in LIVE_TIMEFRAMES:
        updates["timeframe"] = snap["timeframe"]
    for key, value in (snap.get("periods") or {}).items():
        choices = MINUTE_PERIODS if key == "period_15분봉" else PERIODS
        if key in {f"period_{tf}" for tf in LIVE_TIMEFRAMES} and value in choices:
            updates[key] = value
    return updates


def sync_watchlist():
    """브라우저에 저장된 관심종목과 마지막 화면을 불러오고, 바뀐 것은 다시 저장해요."""
    ss = st.session_state
    last_out = None
    if ss.get("last_restored") and ss.get("last_seen") is not None:  # 저장된 화면을 읽은 뒤부터만 저장해요(덮어쓰지 않게)
        now = screen_snapshot(ss)
        if now != ss.last_seen:
            last_out = ss.last_seen = now
    result = watchlist_store(
        key="watchlist_store",
        data={"save": ss.pop("watchlist_save", None), "seen": ss.get("watchlist_seen"),
              "last": last_out, "last_seen": ss.get("last_seen")},
        on_stored_change=lambda: None,
        on_last_change=lambda: None,
    )
    stored = getattr(result, "stored", None)
    last = getattr(result, "last", None)
    if last is not None and ss.get("last_seen") is None:  # 브라우저가 처음 알려 준 마지막 화면
        ss.last_seen = last
        if not ss.get("user_moved"):  # 이번에 연 뒤 벌써 다른 종목을 눌렀으면 그대로 둬요
            updates = snapshot_updates(last)
            for key, value in updates.items():
                ss[key] = value
            ss.screen_restored = "current" in updates
        ss.last_restored = True
    if not stored or stored == ss.get("watchlist_applied"):
        return
    ss.watchlist_applied = stored
    ss.watchlist_seen = stored
    try:
        raw = json.loads(stored)
    except Exception:
        return
    migrated = isinstance(raw, dict) and "v1" in raw
    if migrated:
        groups = migrate_v1(raw["v1"])
    else:
        groups = clean_groups(raw.get("groups") if isinstance(raw, dict) else None)
        try:
            version = int(raw.get("v") or 1)
        except (TypeError, ValueError, AttributeError):
            version = 1
        if groups is not None and version < WATCHLIST_VERSION:
            groups = upgrade_groups(groups)  # 새로 생긴 ETF 그룹을 넣어요
            migrated = True
    if groups is None:
        return
    groups = with_holdings_first(groups)
    first_time = not ss.get("watchlist_restored")
    ss.watchlist_restored = True
    ss.groups = groups
    if migrated:
        save_watchlist()  # 새 형식으로 다시 저장해 둬요
    if first_time and not ss.get("user_moved") and not ss.get("screen_restored"):
        ss.current = first_stock(groups)


def remember_screen():
    """차트 부분만 다시 그려질 때(봉 단위·기간을 바꿀 때)도 지금 화면을 브라우저에 저장해요."""
    ss = st.session_state
    if not ss.get("last_restored") or ss.get("last_seen") is None:  # 저장된 화면을 아직 못 읽었으면 덮어쓰지 않아요
        return
    now = screen_snapshot(ss)
    if now != ss.get("last_seen"):
        ss.last_seen = now
    screen_saver(key="screen_saver", data={"last": now})


def save_watchlist():
    ss = st.session_state
    ss.watchlist_save = json.dumps({"groups": ss.groups, "v": WATCHLIST_VERSION}, ensure_ascii=False)
    ss.watchlist_seen = ss.watchlist_save
    ss.watchlist_restored = True


def open_chart(item):
    """그 종목 차트 화면으로 넘어가요."""
    ss = st.session_state
    ss.current = dict(item)
    ss.user_moved = True
    ss.view = VIEWS[1]
    ss.query = ""


def add_item(item):
    """지금 종목을 고른 그룹에 넣어요(이미 있으면 그대로 둬요)."""
    ss = st.session_state
    ss.user_moved = True
    groups = [dict(g, items=list(g["items"])) for g in ss.groups] or [{"name": "관심종목", "items": []}]
    if find_item(groups, item_key(item)) is None:
        target = ss.get("add_group")
        group = next((g for g in groups if g["name"] == target), groups[0])
        group["items"].append({"name": item["name"], "kind": item["kind"], "sym": item["sym"]})
    ss.groups = groups
    save_watchlist()


def remove_item(key):
    ss = st.session_state
    ss.user_moved = True
    ss.groups = [dict(g, items=[it for it in g["items"] if item_key(it) != key]) for g in ss.groups]
    save_watchlist()


def in_holdings(groups, key):
    return any(g["name"] == HOLDINGS and any(item_key(it) == key for it in g["items"]) for g in groups)


def add_holding(item):
    """지금 종목을 '내 보유'로 옮겨요. 다른 그룹에 있었으면 거기서는 빠져요(한 종목은 한 곳에만)."""
    ss = st.session_state
    ss.user_moved = True
    key = item_key(item)
    entry = dict(find_item(ss.groups, key) or {"name": item["name"], "kind": item["kind"], "sym": item["sym"]})
    groups = [dict(g, items=[it for it in g["items"] if item_key(it) != key]) for g in with_holdings_first(ss.groups)]
    groups[0]["items"].append(entry)
    ss.groups = groups
    save_watchlist()
    st.toast(f"내 보유에 넣었어요 · {item['name']}", icon="💼")


def remove_holding(item):
    """'내 보유'에서 빼서 원래 그룹(국내주식·해외주식 등)으로 돌려놔요. 관심종목에서는 안 빠져요."""
    ss = st.session_state
    ss.user_moved = True
    key = item_key(item)
    groups = [dict(g, items=list(g["items"])) for g in with_holdings_first(ss.groups)]
    entry = next((it for it in groups[0]["items"] if item_key(it) == key), None)
    if entry is None:
        return
    groups[0]["items"] = [it for it in groups[0]["items"] if item_key(it) != key]
    others = [g["name"] for g in groups[1:]]
    if others:
        target = default_group_name(entry, others)
        next(g for g in groups if g["name"] == target)["items"].append(entry)
    ss.groups = groups
    save_watchlist()
    st.toast(f"내 보유에서 뺐어요 · {item['name']}", icon="💼")


US_TICKER = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")  # NVDA, BRK.B
YAHOO_SYMBOL = re.compile(r"^[\^A-Z0-9][A-Z0-9.\-=\^]{0,15}$")  # ^GSPC, KRW=X, GC=F, BTC-USD


def korean_matches(query, quiet=False):
    """상장 종목 목록에서 이름으로 찾아요. [(종목, 표시 글자, 이름이 똑같은지)]"""
    try:
        lst = load_listing()
    except Exception:
        if not quiet:
            st.warning("지금은 종목명 검색이 안 돼요. 6자리 종목코드로 입력해 주세요.")
        return []
    matches = lst[lst["Name"].str.contains(query, case=False, regex=False, na=False)]
    if matches.empty:
        return []
    # 이름이 정확히 같은 종목을 맨 앞에, 나머지는 시가총액 큰 순서로 (예: 'LG' → LG, 그다음 LG가 들어간 종목들)
    exact = matches["Name"].str.upper() == query.upper()
    matches = pd.concat([matches[exact], matches[~exact].sort_values("Marcap", ascending=False)]).head(30)
    flags = (matches["Name"].str.upper() == query.upper()).tolist()
    return [
        ({"name": r.Name, "kind": "kr", "sym": r.Code, "market": r.Market}, f"{r.Name} ({r.Code})", flag)
        for r, flag in zip(matches.itertuples(), flags)
    ]


def search_any(query):
    """검색어로 종목을 찾아요. 국내는 이름·6자리 코드, 해외는 티커·야후 심볼. 고른 종목 또는 None."""
    q = query.strip()
    up = q.upper()
    if CODE_PATTERN.match(up):
        name, market = up, None
        try:
            lst = load_listing()
            hit = lst[lst["Code"] == up]
            if len(hit):
                name, market = hit["Name"].iloc[0], hit["Market"].iloc[0]
        except Exception:
            pass  # 목록을 못 받아도 코드만으로 시세는 볼 수 있어요
        return {"name": name, "kind": "kr", "sym": up, "market": market}

    kr = korean_matches(q, quiet=q.isascii())
    options = [(it, label) for it, label, exact in kr if exact]
    if q.isascii():
        if US_TICKER.match(up):
            options.append(({"name": up, "kind": "us", "sym": up}, f"{up} · 미국 주식·ETF (실시간)"))
        if YAHOO_SYMBOL.match(up):
            options.append(({"name": up, "kind": "yahoo", "sym": up}, f"{up} · 야후 심볼 (지수·환율·선물, 지연)"))
    options += [(it, label) for it, label, exact in kr if not exact]
    if not options:
        st.warning(f"'{q}'(으)로 찾은 종목이 없어요. 국내는 이름이나 6자리 코드, 해외는 티커(예: NVDA)로 입력해 주세요.")
        return None
    if len(options) == 1:
        return options[0][0]
    labels = [label for _, label in options]
    chosen = st.selectbox(f"'{q}' 검색 결과", labels)
    return options[labels.index(chosen)][0]


def in_background(fn, *args):
    """fn(*args)를 옆에서 따로 돌려요(그동안 다른 시세를 받을 수 있게). 결과는 .result()로 받아요."""
    ctx = get_script_run_ctx()

    def run():
        if ctx is not None:
            add_script_run_ctx(threading.current_thread(), ctx)
        return fn(*args)

    pool = ThreadPoolExecutor(max_workers=1)
    future = pool.submit(run)
    pool.shutdown(wait=False)
    return future


@st.cache_resource(show_spinner=False)
def quote_board():
    """관심종목 실시간 시세를 앱 전체가 같이 쓰는 칠판이에요. 종목마다 마지막으로 받은 시세와 받은 시각을 적어 둬요.
    표는 칠판에 적힌 값을 바로 보여 주고, 오래된 값은 뒤에서 새로 받아 와요(표가 시세를 기다리지 않게)."""
    return {"lock": threading.Lock(), "quotes": {}, "busy": set()}


def board_put(got):
    """받은 시세를 칠판에 적어요. 잠깐 못 받은 종목은(10분 안에 받은 값이 있으면) 예전 값을 그대로 둬요."""
    board = quote_board()
    now = time.time()
    with board["lock"]:
        for key, q in got.items():
            old = board["quotes"].get(key)
            if "error" in q and old and "error" not in old[1] and now - old[0] < 600:
                continue
            board["quotes"][key] = (now, q)


def board_refresh(specs, bucket):
    """뒤에서 시세를 새로 받아 칠판에 적어요. 같은 일이 이미 돌고 있으면 또 하지 않아요."""
    board = quote_board()
    with board["lock"]:
        if specs in board["busy"]:
            return
        board["busy"].add(specs)

    def work():
        try:
            board_put(kis_quotes(specs, bucket, background=True))
        except Exception:
            pass
        finally:
            with board["lock"]:
                board["busy"].discard(specs)

    in_background(work)


def board_quotes(specs, seconds, bucket):
    """칠판에서 시세를 꺼내요. {키: (받은 시각, 시세)}
    처음 보는 종목만 기다려서 받고, seconds보다 오래된 값은 일단 그대로 보여 준 뒤 뒤에서 새로 받아요."""
    board = quote_board()
    with board["lock"]:
        have = {f"{k}:{s}": board["quotes"].get(f"{k}:{s}") for k, s in specs}
    missing = tuple(spec for spec in specs if have[f"{spec[0]}:{spec[1]}"] is None)
    if missing:
        try:
            got = kis_quotes(missing, bucket)
        except Exception as e:
            got = {f"{k}:{s}": {"error": str(e)} for k, s in missing}
        board_put(got)
        with board["lock"]:
            have.update({f"{k}:{s}": board["quotes"].get(f"{k}:{s}") for k, s in missing})
    now = time.time()
    if any(v is not None and now - v[0] >= seconds for v in have.values()):
        board_refresh(specs, bucket)
    return have


def board_behind(items, live):
    """표에 보일 실시간 시세 중 칠판에 없거나 오래된 게 있는지(뒤에서 새로 받는 중이면 표를 곧 다시 그려야 해요)."""
    if not live:
        return False
    board = quote_board()
    now = time.time()
    seconds = {market: quote_bucket(market)[0] for market in ("kr", "us")}
    with board["lock"]:
        if board["busy"]:
            return True
        for it in items:
            if it["kind"] not in REALTIME_KINDS:
                continue
            entry = board["quotes"].get(item_key(it))
            if entry is None or now - entry[0] >= seconds["us" if it["kind"] == "us" else "kr"]:
                return True
    return False


def watchlist_quotes(items, live):
    """표에 넣을 시세. 실시간(한국투자증권)을 먼저, 안 되면 지연 시세(야후·일봉)로 채워요.
    (시세, 못 받은 종목의 이유, 실시간 대신 지연 시세로 채운 종목의 이유)"""
    quotes, errors, realtime_errors = {}, {}, {}
    realtime = sorted({(it["kind"], it["sym"]) for it in items if live and it["kind"] in REALTIME_KINDS})
    # 야후 시세(지수·환율·선물·금리)는 한국투자증권 시세를 받는 동안 옆에서 같이 받아요.
    plain = tuple(sorted({it["sym"] for it in items if it["kind"] == "yahoo" or (it["kind"] == "us" and not live)}))
    plain_future = in_background(yahoo_quotes, plain) if plain else None
    for market in ("kr", "us"):  # 국내·미국은 장 시간이 달라서 따로 받아요(쉬는 시장은 가끔만 새로)
        specs = tuple(spec for spec in realtime if (spec[0] == "us") == (market == "us"))
        if not specs:
            continue
        seconds, bucket = quote_bucket(market)
        for key, entry in board_quotes(specs, seconds, bucket).items():
            at, q = entry if entry else (time.time(), {"error": "시세를 받지 못했어요"})
            if "error" in q:
                errors[key] = realtime_errors[key] = q["error"]
            else:
                quotes[key] = {**q, "delayed": False, "at": at}

    got = {}
    if plain_future is not None:
        try:
            got.update(plain_future.result())
        except Exception as e:
            got.update({s: {"error": f"yfinance: {e}"} for s in plain})
    rest = tuple(sorted({it["sym"] for it in items if it["kind"] == "us" and item_key(it) not in quotes} - set(got)))
    if rest:  # 실시간을 못 받은 미국 종목은 야후 지연 시세로 채워요
        try:
            got.update(yahoo_quotes(rest))
        except Exception as e:
            got.update({s: {"error": f"yfinance: {e}"} for s in rest})
    if got:
        for it in items:
            key = item_key(it)
            if it["kind"] not in ("yahoo", "us") or key in quotes:
                continue
            q = got.get(it["sym"]) or {"error": "시세가 없어요"}
            if "error" in q:
                errors[key] = errors.get(key, q["error"]) if it["kind"] == "us" else q["error"]
            else:
                quotes[key] = {**q, "delayed": True}
                errors.pop(key, None)

    for it in items:  # 국내주식·지수인데 실시간이 없으면 일봉 마지막 값으로
        key = item_key(it)
        if key in quotes or it["kind"] not in ("kr", "kr_index"):
            continue
        try:
            daily, _ = load_history(it)
            quotes[key] = {**daily_quote(daily), "delayed": True}
            errors.pop(key, None)
        except Exception as e:
            errors.setdefault(key, str(e))
    notes = {key: err for key, err in realtime_errors.items() if key in quotes}
    return quotes, errors, notes


def table_data(groups, quotes, current):
    """표에 그릴 글자들을 미리 만들어요(숫자 모양은 파이썬에서 정해요)."""
    out = []
    for g in groups:
        rows = []
        for it in g["items"]:
            key = item_key(it)
            row = {"key": key, "name": it["name"], "price": "—", "chg": "", "pct": "", "vol": "", "dir": 0, "delayed": False}
            q = quotes.get(key)
            if q and q.get("price") is not None and pd.notna(q["price"]):
                d = price_decimals(it, q["price"])
                chg, pct = q.get("change", np.nan), q.get("pct", np.nan)
                row.update(
                    price=fmt_num(q["price"], d),
                    chg="" if pd.isna(chg) else fmt_num(chg, d, signed=True),
                    pct="" if pd.isna(pct) else f"{pct:+.2f}%",
                    vol="" if it["kind"] == "kr_index" else fmt_volume(q.get("volume")),
                    dir=0 if pd.isna(chg) else int(np.sign(chg)),
                    delayed=bool(q.get("delayed")),
                )
            rows.append(row)
        hint = "종목 차트에서 💼 내 보유에 추가를 누르면 여기에 모여요" if g["name"] == HOLDINGS else "비어 있어요"
        out.append({"name": g["name"], "rows": rows, "hint": hint})
    return {"groups": out, "current": current}


def debug_on():
    """주소 끝에 ?debug=1 을 붙였을 때만 속도 기록을 보여 줘요(평소에는 안 보여요)."""
    try:
        return st.query_params.get("debug") == "1"
    except Exception:
        return False


def kis_debug_text():
    lim = kis_limiter()
    calls = lim.get("calls", 0)
    avg = lim.get("secs", 0.0) / calls * 1000 if calls else 0.0
    text = (f"한국투자증권 호출 {calls}번 · 평균 {avg:.0f}ms · 한도 걸림 {lim.get('limited', 0)}번 · "
            f"연결 문제 {lim.get('problems', 0)}번 · 간격 {lim['gap'] * 1000:.0f}ms")
    if lim.get("last_problem"):
        text += f" · 마지막 문제: {lim['last_problem']}"
    return text


def quotes_stamp(quotes, now=None):
    """표 아래 'HH:MM:SS 기준' 시각: 지금 열려 있는 시장의 실시간 시세 중 가장 오래 전에 받은 시각.
    닫힌 시장 값은 마감 가격이라 안 바뀌니 빼고, 열린 시장이 없으면 지금 시각이에요."""
    now = now or datetime.now(KST)
    open_kinds = set()
    if market_hours(now):
        open_kinds |= {"kr", "kr_index"}
    if us_regular_session(now) or us_daytime_session(now):
        open_kinds.add("us")
    times = [q["at"] for key, q in quotes.items() if q.get("at") and key.split(":", 1)[0] in open_kinds]
    if not times:
        return now.strftime("%H:%M:%S")
    return datetime.fromtimestamp(min(times), KST).strftime("%H:%M:%S")


def pick_from_table():
    """표에서 종목을 누르면 바로 불려요. 시세를 다시 받기 전에 차트로 넘어갈 준비를 해 둬요."""
    ss = st.session_state
    try:
        picked = ss["watch_table"]["pick"]
    except Exception:
        return  # 못 읽으면 표를 그린 뒤 예전 방식으로 처리해요
    item = find_item(ss.groups, picked) if picked else None
    if item:
        ss.current = dict(item)
        ss.user_moved = True
        ss.view_next = VIEWS[1]
        ss.picked_now = True


def watchlist_table(live):
    """관심종목 표. 거래 시간에는 이 부분만 몇 초마다 새로 그려요."""
    ss = st.session_state
    if ss.pop("picked_now", False):  # 종목을 눌렀으면 시세를 또 받지 않고 바로 차트로
        st.rerun(scope="app")
    items = all_items(ss.groups)
    if not items:
        st.info("관심종목이 비어 있어요. 위에서 종목을 검색해 차트를 연 뒤 ⭐ 버튼으로 넣어 보세요.")
        return
    started = time.monotonic()
    quotes, errors, notes = watchlist_quotes(items, live)
    took = time.monotonic() - started
    current = item_key(ss.current) if ss.current else None
    result = watch_table(data=table_data(ss.groups, quotes, current), key="watch_table", on_pick_change=pick_from_table)
    picked = getattr(result, "pick", None)
    if picked:
        item = find_item(ss.groups, picked)
        if item:
            ss.current = dict(item)
            ss.user_moved = True
            ss.view_next = VIEWS[1]
            st.rerun(scope="app")
    note = "종목을 누르면 차트로 넘어가요 · 그룹 이름을 누르면 접혀요"
    if not live:
        note += " · 한국투자증권 키가 없어서 모두 지연 시세예요"
    stamp = quotes_stamp(quotes)
    st.caption(f"{stamp} 기준 · {note}")
    if debug_on():
        st.caption(f"[속도] 표 시세 {took:.2f}초 · {kis_debug_text()}")
    names = {item_key(it): it["name"] for it in items}
    if errors:
        with st.expander(f"시세를 못 받은 종목 {len(errors)}개"):
            for key, err in errors.items():
                st.caption(f"{names.get(key, key)}: {err}")
    if notes:
        with st.expander(f"실시간 대신 지연 시세로 보여 준 종목 {len(notes)}개"):
            for key, err in notes.items():
                st.caption(f"{names.get(key, key)}: {err}")


def watchlist_view(live):
    """관심종목 화면: 검색창 + 그룹별 표."""
    st.text_input(
        "종목 검색",
        key="query",
        placeholder="종목 검색 (예: 현대차, 005380, NVDA, ^GSPC)",
        label_visibility="collapsed",
        help="국내 주식은 이름이나 6자리 코드, 미국 주식·ETF는 티커, 지수·환율·선물은 야후 심볼"
        "(예: ^GSPC, KRW=X, GC=F)로 찾아요.",
    )
    query = st.session_state.query.strip()
    if query:
        found = search_any(query)
        if found:
            st.button(f"📈 {found['name']} 차트 보기", on_click=open_chart, args=(found,), type="primary")
    # 장중이거나, 오래된 시세를 뒤에서 새로 받는 중이면 표를 몇 초마다 다시 그려서 새 값을 보여 줘요.
    busy = any_market_hours() or board_behind(all_items(st.session_state.groups), live)
    refresh = TABLE_REFRESH_SECONDS if busy else None
    st.fragment(watchlist_table, run_every=refresh)(live)
    st.caption(
        "실시간: 국내주식·코스피·코스닥·미국 주식·ETF(한국투자증권) · "
        "'지연' 표시: 야후 파이낸스(지수·환율·선물·금리, 최대 15분쯤 늦어요)"
    )


def show_price(item, daily, price=None):
    """종목 이름 아래 가격 한 줄."""
    if price:
        close = price["price"]
        base = price.get("base") or daily["Close"].iloc[-2]
        label = f"실시간 · {price['time']}"
    else:
        close, base = daily["Close"].iloc[-1], daily["Close"].iloc[-2]
        label = f"{daily.index[-1]:%Y-%m-%d} 기준" + (" · 지연 시세" if item["kind"] == "yahoo" else "")
    change = close - base
    pct = change / base * 100
    unit = "원" if item["kind"] == "kr" else ""
    st.metric(
        label,
        price_text(item, close),
        delta=f"{fmt_num(change, price_decimals(item, close), signed=True)}{unit} ({pct:+.2f}%)",
        delta_color="red" if change > 0 else "blue" if change < 0 else "gray",
        delta_arrow="up" if change > 0 else "down" if change < 0 else "off",
    )


def show_cards(item, ind, timeframe, source, peak_label, peak, peak_day, dd_now):
    """차트 아래 네 가지 체크 카드: MACD, MACD OSC, 거래량, 고점 대비."""
    unit = BAR_UNIT[timeframe]
    last, prev = ind.iloc[-1], ind.iloc[-2]
    st.caption(f"{timeframe} 기준 지표 · 데이터: {source}")
    c1, c2 = st.columns(2)
    c3, c4 = st.columns(2)
    with c1:
        macd_pct = last["MACD"] / last["Close"] * 100
        st.metric(
            "MACD",
            fmt(last["MACD"]),
            delta="0선 위 · 상승 흐름 구간" if last["MACD"] > 0 else "0선 아래 · 하락 흐름 구간",
            delta_color="red" if last["MACD"] > 0 else "blue",
            delta_arrow="off",
            border=True,
        )
        st.caption(f"단기 EMA가 장기 EMA보다 주가의 {abs(macd_pct):.2f}%만큼 {'위' if macd_pct > 0 else '아래'}")
    with c2:
        st.metric(
            "MACD OSC",
            fmt(last["OSC"], signed=True),
            delta=osc_state(last["OSC"], prev["OSC"]),
            delta_color="red" if last["OSC"] > 0 else "blue",
            delta_arrow="off",
            border=True,
        )
        st.caption(last_cross(ind))
    with c3:
        if ind["Volume"].tail(60).sum() > 0:
            avg = last["VolPrev20"]
            ratio = last["Volume"] / avg if avg and avg > 0 else np.nan
            st.metric(
                "거래량 (마지막 봉)",
                f"{last['Volume']:,.0f}",
                delta="평균 계산 불가" if pd.isna(ratio) else f"직전 20{unit} 평균의 {ratio:.1f}배",
                delta_color="orange" if (not pd.isna(ratio) and ratio >= 1.5) else "gray",
                delta_arrow="off",
                border=True,
            )
            st.caption("장중에는 아직 다 쌓이지 않아 낮게 보일 수 있어요")
        else:
            st.metric("거래량 (마지막 봉)", "-", delta="거래량 정보 없음", delta_color="gray", delta_arrow="off", border=True)
            st.caption("지수·환율·금리는 거래량을 주지 않는 경우가 많아요")
    with c4:
        st.metric(
            f"고점 대비 ({peak_label})",
            f"{dd_now:.1f}%",
            delta=f"최고가 {price_text(item, peak)}",
            delta_color="gray",
            delta_arrow="off",
            border=True,
        )
        st.caption(f"최고가 날짜 {peak_day:%Y-%m-%d}")


def warm_live_price(item):
    """차트를 열 때 일봉을 받는 동안 옆에서 실시간 가격을 미리 받아 둬요(아래 show_body가 바로 꺼내 써요)."""
    kind, sym = item["kind"], item["sym"]
    try:
        if kind == "kr":
            price = kis_price(sym)
            kis_daily_recent(sym, price["market"])
        elif kind == "kr_index":
            kis_index_price(sym)
        elif kind == "us":
            kis_us_price(sym)
    except Exception:
        pass  # 실패하면 show_body에서 다시 받고 안내해요


def show_body(item, daily, source, live, peak_label, params, interactive, cloud=True):
    """가격 → 봉 단위 → 차트 → 체크 카드 순서로 보여 줘요. 실시간 모드의 거래 시간에는 이 부분만 몇 초마다 새로 그려요."""
    fast, slow, signal = params
    kind, sym = item["kind"], item["sym"]
    price = None
    if live and kind in REALTIME_KINDS:
        try:
            if kind == "kr":
                price = kis_price(sym)
                daily = merge_live_daily(daily, kis_daily_recent(sym, price["market"]))
            elif kind == "kr_index":
                price = kis_index_price(sym)
            else:
                price = kis_us_price(sym)
            source = "한국투자증권 실시간 + " + source
        except Exception as e:
            st.warning(f"실시간 시세를 받지 못해 일봉 데이터로 보여줘요. ({e})")
            price = None
    if len(daily) < 3:
        st.warning("데이터가 너무 적어서 지표를 계산할 수 없어요.")
        return
    show_price(item, daily, price)

    # 봉 단위는 가격 바로 아래에 둬요. 여기서 바꾸면 이 부분만 다시 그려서 금방 바뀌어요.
    timeframes = LIVE_TIMEFRAMES if (live and kind == "kr") else TIMEFRAMES
    if st.session_state.get("timeframe") not in timeframes:
        st.session_state.timeframe = "일봉"
    timeframe = st.segmented_control(
        "봉 단위", timeframes, required=True, key="timeframe", persist_state="session"
    ) or "일봉"
    if timeframe == "15분봉" and price is None:
        st.info("15분봉은 실시간 시세가 연결됐을 때만 볼 수 있어서 일봉으로 보여줘요.")
        timeframe = "일봉"

    if timeframe == "15분봉":
        try:
            bars = to_minutes(kis_recent_minutes(sym, price["market"]), 15)
        except Exception as e:
            st.warning(f"15분봉을 받지 못했어요. ({e})")
            return
        if len(bars) < 3:
            st.info("15분봉 데이터가 아직 충분하지 않아요.")
            return
        ind = add_indicators(bars, fast, slow, signal)
    else:
        ind = add_indicators(to_timeframe(daily, timeframe), fast, slow, signal)
    if len(ind) < 3:
        st.warning("데이터가 너무 적어서 지표를 계산할 수 없어요.")
        return
    if len(ind) < slow + signal:
        st.info("데이터가 짧아서 MACD가 아직 부정확할 수 있어요.")

    dd, peak, peak_day = drawdown_from_peak(daily, PEAK_WINDOWS[peak_label])
    if timeframe == "15분봉":
        running_peak = np.maximum(peak, ind["High"].cummax())
        ind["DD"] = (ind["Close"] / running_peak - 1.0) * 100
    else:
        ind["DD"] = dd.reindex(ind.index)

    if timeframe == "15분봉":
        period = st.segmented_control(
            "차트 기간", list(MINUTE_PERIODS), default=DEFAULT_PERIOD[timeframe], required=True,
            key="period_15분봉", persist_state="session",
        ) or DEFAULT_PERIOD[timeframe]
        days = pd.Index(ind.index.normalize().unique())[-MINUTE_PERIODS[period]:]
        view = ind[ind.index.normalize().isin(days)]
    else:
        period = st.segmented_control(
            "차트 기간", list(PERIODS), default=DEFAULT_PERIOD[timeframe], required=True,
            key=f"period_{timeframe}", persist_state="session",
        ) or DEFAULT_PERIOD[timeframe]
        since = ind.index[-1] - pd.DateOffset(months=PERIODS[period])
        view = ind[ind.index > since]
    if len(view) < 2:
        view = ind.tail(2)
    remember_screen()  # 방금 고른 봉 단위·기간도 다시 열 때 그대로 나오게

    decimals = price_decimals(item, float(view["Close"].iloc[-1]))
    fig = build_figure(view, timeframe, params, interactive, decimals=decimals, cloud=cloud)
    st.plotly_chart(fig, config={"displayModeBar": interactive, "scrollZoom": interactive, "displaylogo": False})

    show_cards(item, ind, timeframe, source, peak_label, peak, peak_day, float(dd.iloc[-1]))
    st.caption(
        "지표는 과거 가격으로 계산한 참고값이에요. 매매 판단과 책임은 본인에게 있어요.  \n"
        "데이터 출처에 따라 증권사 앱 시세(특히 NXT 시간외까지 합친 통합시세)와 값이 조금 다를 수 있고, "
        "장중에는 오늘 봉이 아직 완성되지 않은 상태예요."
    )


def title_of(item):
    if item["kind"] in ("kr", "yahoo") and item["name"] != item["sym"]:
        return f"{item['name']} ({item['sym']})"
    return item["name"]


def star_buttons(item):
    """종목 이름 아래 버튼 줄: 💼 내 보유에 추가·빼기 + 관심종목에 있으면 ☆ 빼기, 없으면 ⭐ 그룹 골라 추가."""
    ss = st.session_state
    key = item_key(item)
    with st.container(horizontal=True, gap="small"):
        if in_holdings(ss.groups, key):
            st.button("💼 내 보유에서 빼기", on_click=remove_holding, args=(item,), key="holding_remove",
                      help="팔았을 때 눌러요. 관심종목의 원래 그룹(국내주식·해외주식 등)으로 돌아가요.")
        else:
            st.button("💼 내 보유에 추가", on_click=add_holding, args=(item,), key="holding_add", type="primary",
                      help="관심종목 맨 위 '내 보유' 그룹에 넣어요.")
        if find_item(ss.groups, key):
            st.button("☆ 관심종목에서 빼기", on_click=remove_item, args=(key,), key="watchlist_remove")
            return
        names = [g["name"] for g in ss.groups] or ["관심종목"]
        others = [n for n in names if n != HOLDINGS] or names  # 기본으로 고를 그룹은 '내 보유' 말고
        with st.popover("⭐ 관심종목에 추가"):
            st.selectbox("넣을 그룹", names, index=names.index(default_group_name(item, others)), key="add_group")
            st.button("추가", on_click=add_item, args=(item,), key="watchlist_add", type="primary")


def chart_view(live):
    """차트 화면: 종목 이름·가격·봉 단위·차트·카드. 설정은 맨 아래."""
    ss = st.session_state
    item = ss.current
    if not item:
        st.info("관심종목 화면에서 종목을 골라 주세요.")
        return

    # 종목 이름·가격·차트·카드가 들어갈 자리를 먼저 잡아 두고, 설정은 그 아래(맨 밑)에 둬요.
    main_area = st.container()
    with st.expander("설정"):
        peak_label = st.selectbox(
            "고점 기준 기간", list(PEAK_WINDOWS), index=len(PEAK_WINDOWS) - 1, key="peak_label", persist_state="session"
        )
        c1, c2, c3 = st.columns(3)
        fast = int(c1.number_input("MACD 단기", min_value=2, max_value=60, value=MACD_FAST, key="macd_fast", persist_state="session"))
        slow = int(c2.number_input("MACD 장기", min_value=3, max_value=120, value=MACD_SLOW, key="macd_slow", persist_state="session"))
        signal = int(c3.number_input("시그널", min_value=2, max_value=60, value=MACD_SIGNAL, key="macd_signal", persist_state="session"))
        cloud = st.toggle(
            "일목구름 보기",
            value=True,
            key="show_cloud",
            persist_state="session",
            help="가격 차트에 일목균형표 구름(선행스팬1·2 사이)을 그려요. 빨강은 양운, 파랑은 음운이고 26봉 앞까지 미리 그려져요.",
        )
        interactive = st.toggle(
            "차트 확대·이동 켜기",
            value=False,
            key="interactive",
            persist_state="session",
            help="켜면 드래그로 차트를 옮기고 확대할 수 있어요. 폰에서는 꺼 두는 게 화면을 내리기 편해요.",
        )
        if st.button("시세 다시 받기"):
            for cached in (load_prices, load_prices_long, yahoo_history, kr_index_history, yahoo_quotes, kis_quotes,
                           kis_price, kis_index_price, kis_us_price, kis_daily_recent, kis_today_minutes):
                cached.clear()

    with main_area:
        if fast >= slow:
            st.warning("MACD 단기 기간은 장기 기간보다 짧아야 해서 기본값(12, 26)으로 계산했어요.")
            fast, slow = MACD_FAST, MACD_SLOW

        if live and item["kind"] in REALTIME_KINDS:
            in_background(warm_live_price, item)  # 일봉을 받는 동안 실시간 가격도 같이 받아 둬요
        started = time.monotonic()
        with st.spinner("시세 불러오는 중..."):
            try:
                daily, source = load_history(item, live=live)
            except Exception as e:
                st.subheader(title_of(item))
                st.error(f"{item['name']}({item['sym']}) 시세를 받아오지 못했어요. 코드나 티커를 확인하거나 잠시 뒤 다시 열어 주세요.")
                with st.expander("자세한 오류 내용"):
                    st.code(str(e))
                star_buttons(item)
                return

        st.subheader(title_of(item))
        star_buttons(item)
        if debug_on():
            st.caption(f"[속도] 일봉 {time.monotonic() - started:.2f}초 · {kis_debug_text()}")
        open_now = market_hours() if item["kind"] in ("kr", "kr_index") else any_market_hours()
        refresh = REFRESH_SECONDS if live and item["kind"] in REALTIME_KINDS and open_now else None
        if refresh:
            st.caption(f"🔴 실시간 · {refresh}초마다 저절로 새로 받아요")
        body = st.fragment(show_body, run_every=refresh)
        body(item, daily, source, live, peak_label, (fast, slow, signal), interactive, cloud)


def wait_for_saved_screen():
    """막 열었을 때: 브라우저에 저장된 관심종목·마지막 화면이 올 때까지(보통 1초 안) 시세를 받지 않고 기다려요.
    기본 화면 시세부터 받기 시작하면 그게 끝날 때까지 저장된 화면으로 못 넘어가서 그만큼 늦게 열려요.
    브라우저가 저장소를 막아서 답이 안 오면 2초 뒤 기본 화면으로 열어요."""
    ss = st.session_state
    if "wait_started" not in ss:
        ss.wait_started = time.time()
    started = ss.wait_started

    def give_up_later():
        if not st.session_state.get("last_restored") and time.time() - started >= 2:
            st.session_state.last_restored = True
            st.rerun(scope="app")

    st.caption("불러오는 중…")
    st.fragment(give_up_later, run_every=1)()


def main():
    st.set_page_config(page_title="내 매수 체크 차트", page_icon="📈", layout="centered")
    st.markdown("### 📈 내 매수 체크 차트")  # 폰에서 한 줄에 들어가는 크기
    init_state()
    sync_watchlist()
    if not st.session_state.get("last_restored"):
        wait_for_saved_screen()
        return
    live = kis_config() is not None

    ss = st.session_state
    if "view_next" in ss:  # 표에서 종목을 눌렀을 때 차트 화면으로
        ss.view = ss.pop("view_next")
        ss.pop("picked_now", None)
    view = st.segmented_control("화면", VIEWS, key="view", required=True, label_visibility="collapsed") or VIEWS[0]
    if view == VIEWS[1]:
        chart_view(live)
    else:
        watchlist_view(live)


if __name__ == "__main__":
    main()
