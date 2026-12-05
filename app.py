"""내 매수 체크 차트 (Streamlit 앱)

종목을 고르면 한 화면에 아래 다섯 가지를 보여줘요.
1) 캔들 + 이동평균(5·20·60·120)
2) 거래량
3) MACD · 시그널
4) MACD OSC
5) 고점 대비 하락률
맨 위에는 매수 전에 보는 네 가지(MACD, OSC, 거래량, 고점 대비)를 카드로 요약해요.

데이터: FinanceDataReader(네이버 금융 일봉). 실패하면 yfinance(야후 파이낸스)로 한 번 더 시도해요.
지표는 과거 가격으로 계산한 참고값이에요. 매매 판단과 책임은 본인에게 있어요.
"""

import json
import re
from datetime import date, timedelta

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

# 관심종목: 여기만 고치면 위쪽 버튼 목록이 바뀌어요. 형식은 "이름": "종목코드"
WATCHLIST = {
    "SK하이닉스": "000660",
    "삼성전자": "005930",
}

# 지표 기본값 (증권사 MTS 기본값과 같아요)
MACD_FAST, MACD_SLOW, MACD_SIGNAL = 12, 26, 9
MA_WINDOWS = (5, 20, 60, 120)

# 색 (한국식: 상승 빨강, 하락 파랑)
UP, DOWN = "#E5383B", "#2D6BD8"
MA_COLORS = ("#F59E0B", "#38BDF8", "#22A35A", "#9CA3AF")
MACD_COLOR, SIGNAL_COLOR, DD_COLOR = "#F28C28", "#2E9E5B", "#7C5CFA"

TIMEFRAMES = ["일봉", "주봉", "월봉"]
BAR_UNIT = {"일봉": "일", "주봉": "주", "월봉": "개월"}
PERIODS = {"3개월": 3, "6개월": 6, "1년": 12, "2년": 24, "3년": 36}
DEFAULT_PERIOD = {"일봉": "6개월", "주봉": "2년", "월봉": "3년"}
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


def add_indicators(df, fast=MACD_FAST, slow=MACD_SLOW, signal=MACD_SIGNAL):
    """이동평균, MACD, 시그널, OSC, 거래량 평균, 골든·데드크로스 표시를 붙여요."""
    out = df.copy()
    close = out["Close"]
    for n in MA_WINDOWS:
        out[f"MA{n}"] = close.rolling(n).mean()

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
    """큰 값은 정수로, 작은 값은 소수 둘째 자리까지 보여줘요."""
    if pd.isna(x):
        return "-"
    spec = ",.0f" if abs(x) >= 100 else ",.2f"
    return format(x, ("+" if signed else "") + spec)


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
def build_figure(view, timeframe, params, interactive=False):
    """가격·거래량·MACD·OSC·고점 대비 하락률 5단 차트를 만들어요."""
    fast, slow, signal = params
    unit = BAR_UNIT[timeframe]
    x = view.index.strftime("%Y.%m" if timeframe == "월봉" else "%y.%m.%d")

    ma_legend = " ".join(f"<span style='color:{c}'>{n}</span>" for n, c in zip(MA_WINDOWS, MA_COLORS))
    titles = (
        f"가격 · 이동평균 {ma_legend}",
        f"거래량 · <span style='color:#888'>20{unit} 평균선</span>",
        f"<span style='color:{MACD_COLOR}'>MACD({fast},{slow})</span> · "
        f"<span style='color:{SIGNAL_COLOR}'>Signal({signal})</span> · ▲골든 ▼데드",
        "MACD OSC (MACD − Signal)",
        "고점 대비 하락률 (%)",
    )
    fig = make_subplots(
        rows=5, cols=1, shared_xaxes=True, vertical_spacing=0.045,
        row_heights=[0.36, 0.13, 0.18, 0.15, 0.18], subplot_titles=titles,
    )

    # ① 캔들 + 이동평균
    candle_text = [
        f"시 {o:,.0f}<br>고 {h:,.0f}<br>저 {lo:,.0f}<br>종 {c:,.0f}"
        for o, h, lo, c in zip(view["Open"], view["High"], view["Low"], view["Close"])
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
        height=1000, showlegend=False, hovermode="x unified", bargap=0.15,
        margin=dict(l=4, r=4, t=40, b=4), dragmode="pan" if interactive else False,
    )
    fig.update_xaxes(type="category", nticks=6, showgrid=False, rangeslider_visible=False, tickangle=0)
    fig.update_yaxes(side="right", tickformat=",", hoverformat=",.0f")
    fig.update_yaxes(tickformat="~s", row=2, col=1)
    fig.update_yaxes(hoverformat=",.2f", row=3, col=1)
    fig.update_yaxes(hoverformat=",.2f", row=4, col=1)
    fig.update_yaxes(ticksuffix="%", tickformat=".0f", hoverformat=".1f", row=5, col=1)
    fig.update_annotations(font_size=12, x=0, xanchor="left")
    return fig


# [화면 구성]
# 관심종목은 이 기기의 브라우저(localStorage)에 저장해요. 앱을 닫았다 열어도 그대로 남아 있어요.
STORE_JS = """
export default function(component) {
    const { data, setStateValue } = component;
    const KEY = 'my-buy-check-watchlist-v1';
    let stored = null;
    try {
        if (data && typeof data.save === 'string') {
            window.localStorage.setItem(KEY, data.save);
        }
        stored = window.localStorage.getItem(KEY);
    } catch (e) {
        return;
    }
    if (stored !== null && stored !== (data ? data.seen : null)) {
        setStateValue('stored', stored);
    }
}
"""
watchlist_store = st.components.v2.component("watchlist_store", js=STORE_JS)


def init_state():
    """처음 열었을 때 관심종목 목록과 지금 볼 종목을 정해요."""
    ss = st.session_state
    if "watchlist" not in ss:
        ss.watchlist = dict(WATCHLIST)
    if "current" not in ss:
        first = next(iter(ss.watchlist.items()), None)
        ss.current = {"code": first[1], "name": first[0], "market": None} if first else None
    if "pick" not in ss:
        ss.pick = ss.current["name"] if ss.current else None
    if "query" not in ss:
        ss.query = ""


def sync_watchlist():
    """브라우저에 저장된 관심종목을 불러오고, 바뀐 목록은 다시 저장해요."""
    ss = st.session_state
    result = watchlist_store(
        key="watchlist_store",
        data={"save": ss.pop("watchlist_save", None), "seen": ss.get("watchlist_seen")},
        on_stored_change=lambda: None,
    )
    stored = getattr(result, "stored", None)
    if not stored or stored == ss.get("watchlist_applied"):
        return
    ss.watchlist_applied = stored
    ss.watchlist_seen = stored
    try:
        restored = {str(n): str(c) for n, c in json.loads(stored)}
    except Exception:
        return
    first_time = not ss.get("watchlist_restored")
    ss.watchlist_restored = True
    ss.watchlist = restored
    # 앱을 처음 열었을 때만, 아직 아무것도 누르지 않았다면 저장된 첫 종목부터 보여줘요
    if first_time and restored and not ss.get("user_moved") and not ss.query.strip():
        name, code = next(iter(restored.items()))
        ss.current = {"code": code, "name": name, "market": None}
        ss.pick = name


def save_watchlist():
    ss = st.session_state
    ss.watchlist_save = json.dumps(list(ss.watchlist.items()), ensure_ascii=False)
    ss.watchlist_seen = ss.watchlist_save
    ss.watchlist_restored = True


def on_pick():
    """관심종목 버튼을 누르면 검색어를 지우고 그 종목으로 바로 바꿔요."""
    ss = st.session_state
    ss.user_moved = True
    name = ss.pick
    if name is None:  # 이미 고른 버튼을 다시 눌러 선택이 풀리면 원래대로 되돌려요
        cur = ss.current
        ss.pick = cur["name"] if cur and cur["name"] in ss.watchlist else None
        return
    ss.current = {"code": ss.watchlist[name], "name": name, "market": None}
    ss.query = ""


def on_query():
    st.session_state.user_moved = True
    if st.session_state.query.strip():
        st.session_state.pick = None  # 검색한 종목을 보는 동안에는 관심종목 선택 표시를 꺼요


def add_current():
    ss = st.session_state
    ss.user_moved = True
    cur = ss.current
    ss.watchlist = {**ss.watchlist, cur["name"]: cur["code"]}
    save_watchlist()
    ss.query = ""
    ss.pick = cur["name"]


def remove_current():
    ss = st.session_state
    ss.user_moved = True
    cur = ss.current
    ss.watchlist = {n: c for n, c in ss.watchlist.items() if c != cur["code"]}
    save_watchlist()
    ss.pick = None


def search_stock(query):
    """검색어(이름 또는 코드)를 (코드, 이름, 시장)으로 바꿔요. 못 찾으면 None을 돌려줘요."""
    watchlist = st.session_state.watchlist
    code_like = query.upper()
    if CODE_PATTERN.match(code_like):
        name = next((n for n, c in watchlist.items() if c == code_like), code_like)
        market = None
        try:
            lst = load_listing()
            hit = lst[lst["Code"] == code_like]
            if len(hit):
                name, market = hit["Name"].iloc[0], hit["Market"].iloc[0]
        except Exception:
            pass  # 목록을 못 받아도 코드만으로 시세는 볼 수 있어요
        return code_like, name, market

    if query in watchlist:
        return watchlist[query], query, None

    try:
        lst = load_listing()
    except Exception:
        st.warning("지금은 종목명 검색이 안 돼요. 6자리 종목코드로 입력해 주세요.")
        return None

    matches = lst[lst["Name"].str.contains(query, case=False, regex=False, na=False)]
    if matches.empty:
        st.warning(f"'{query}'(으)로 찾은 종목이 없어요. 이름을 확인하거나 6자리 코드로 입력해 주세요.")
        return None
    # 이름이 정확히 같은 종목을 맨 앞에, 나머지는 시가총액 큰 순서로 (예: 'LG' → LG, 그다음 LG가 들어간 종목들)
    exact = matches["Name"].str.upper() == query.upper()
    matches = pd.concat([matches[exact], matches[~exact].sort_values("Marcap", ascending=False)]).head(30)
    if len(matches) == 1:
        row = matches.iloc[0]
        return row["Code"], row["Name"], row["Market"]
    labels = [f"{r.Name} ({r.Code})" for r in matches.itertuples()]
    chosen = st.selectbox(f"'{query}' 검색 결과", labels)
    row = matches.iloc[labels.index(chosen)]
    return row["Code"], row["Name"], row["Market"]


def pick_stock():
    """관심종목 버튼 + 검색창. 지금 볼 종목 (코드, 이름, 시장)을 돌려줘요."""
    ss = st.session_state
    names = list(ss.watchlist)
    if ss.pick not in names:
        ss.pick = None
    if names:
        st.pills("관심종목", names, key="pick", on_change=on_pick)
    else:
        st.caption("관심종목이 비어 있어요. 종목을 검색한 뒤 '관심종목에 추가'를 눌러 보세요.")
    st.text_input(
        "다른 종목 검색",
        key="query",
        on_change=on_query,
        placeholder="종목명 또는 6자리 코드 (예: 현대차, 005380)",
        help="검색한 종목은 '관심종목에 추가' 버튼으로 목록에 넣을 수 있어요.",
    )

    query = ss.query.strip()
    if query:
        found = search_stock(query)
        if found is None:
            return None
        code, name, market = found
        ss.current = {"code": code, "name": name, "market": market}
    if not ss.current:
        st.info("관심종목을 고르거나 종목을 검색해 주세요.")
        return None
    return ss.current["code"], ss.current["name"], ss.current["market"]


def show_summary(name, code, daily, ind, timeframe, source, peak_label, peak, peak_day, dd_now):
    """맨 위 요약: 가격 + 네 가지 체크 카드."""
    unit = BAR_UNIT[timeframe]
    last, prev = ind.iloc[-1], ind.iloc[-2]
    close, prev_close = daily["Close"].iloc[-1], daily["Close"].iloc[-2]
    change = close - prev_close
    pct = change / prev_close * 100

    st.subheader(f"{name} ({code})")
    if code in st.session_state.watchlist.values():
        st.button("☆ 관심종목에서 빼기", on_click=remove_current, key="watchlist_remove")
    else:
        st.button("⭐ 관심종목에 추가", on_click=add_current, key="watchlist_add", type="primary")
    st.metric(
        f"{daily.index[-1]:%Y-%m-%d} 기준",
        f"{close:,.0f}원",
        delta=f"{change:+,.0f}원 ({pct:+.2f}%)",
        delta_color="red" if change > 0 else "blue" if change < 0 else "gray",
        delta_arrow="up" if change > 0 else "down" if change < 0 else "off",
    )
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
    with c4:
        st.metric(
            f"고점 대비 ({peak_label})",
            f"{dd_now:.1f}%",
            delta=f"최고가 {peak:,.0f}원",
            delta_color="gray",
            delta_arrow="off",
            border=True,
        )
        st.caption(f"최고가 날짜 {peak_day:%Y-%m-%d}")


def main():
    st.set_page_config(page_title="내 매수 체크 차트", page_icon="📈", layout="centered")
    st.markdown("### 📈 내 매수 체크 차트")  # 폰에서 한 줄에 들어가는 크기
    init_state()
    sync_watchlist()

    target = pick_stock()
    if target is None:
        return
    code, name, market = target

    timeframe = st.segmented_control("봉 단위", TIMEFRAMES, default="일봉", required=True, key="timeframe") or "일봉"

    with st.expander("설정"):
        peak_label = st.selectbox("고점 기준 기간", list(PEAK_WINDOWS), index=len(PEAK_WINDOWS) - 1)
        c1, c2, c3 = st.columns(3)
        fast = int(c1.number_input("MACD 단기", min_value=2, max_value=60, value=MACD_FAST))
        slow = int(c2.number_input("MACD 장기", min_value=3, max_value=120, value=MACD_SLOW))
        signal = int(c3.number_input("시그널", min_value=2, max_value=60, value=MACD_SIGNAL))
        interactive = st.toggle(
            "차트 확대·이동 켜기",
            value=False,
            help="켜면 드래그로 차트를 옮기고 확대할 수 있어요. 폰에서는 꺼 두는 게 화면을 내리기 편해요.",
        )
        if st.button("시세 다시 받기"):
            load_prices.clear()
    if fast >= slow:
        st.warning("MACD 단기 기간은 장기 기간보다 짧아야 해서 기본값(12, 26)으로 계산했어요.")
        fast, slow = MACD_FAST, MACD_SLOW

    with st.spinner("시세 불러오는 중..."):
        try:
            daily, source = load_prices(code, market)
        except Exception as e:
            st.error(f"{name}({code}) 시세를 받아오지 못했어요. 코드를 확인하거나 잠시 뒤 다시 열어 주세요.")
            with st.expander("자세한 오류 내용"):
                st.code(str(e))
            return

    ind = add_indicators(to_timeframe(daily, timeframe), fast, slow, signal)
    if len(ind) < 3 or len(daily) < 3:
        st.warning("데이터가 너무 적어서 지표를 계산할 수 없어요.")
        return
    if len(ind) < slow + signal:
        st.info("상장한 지 얼마 안 된 종목이라 MACD가 아직 부정확할 수 있어요.")

    dd, peak, peak_day = drawdown_from_peak(daily, PEAK_WINDOWS[peak_label])
    ind["DD"] = dd.reindex(ind.index)

    show_summary(name, code, daily, ind, timeframe, source, peak_label, peak, peak_day, float(dd.iloc[-1]))

    period = st.segmented_control(
        "차트 기간", list(PERIODS), default=DEFAULT_PERIOD[timeframe], required=True, key=f"period_{timeframe}"
    ) or DEFAULT_PERIOD[timeframe]
    since = ind.index[-1] - pd.DateOffset(months=PERIODS[period])
    view = ind[ind.index > since]
    if len(view) < 2:
        view = ind.tail(2)

    fig = build_figure(view, timeframe, (fast, slow, signal), interactive)
    st.plotly_chart(fig, config={"displayModeBar": interactive, "scrollZoom": interactive, "displaylogo": False})

    st.caption(
        "지표는 과거 가격으로 계산한 참고값이에요. 매매 판단과 책임은 본인에게 있어요.  \n"
        "데이터 출처에 따라 증권사 앱 시세(특히 NXT 시간외까지 합친 통합시세)와 값이 조금 다를 수 있고, "
        "장중에는 오늘 봉이 아직 완성되지 않은 상태예요."
    )

    # 다른 관심종목 시세를 미리 받아 둬서, 버튼을 누르면 바로 바뀌게 해요
    for other in st.session_state.watchlist.values():
        if other != code:
            try:
                load_prices(other)
            except Exception:
                pass


if __name__ == "__main__":
    main()
