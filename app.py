import datetime as dt
import io
import sqlite3
import xml.etree.ElementTree as ET
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st
import yfinance as yf
from streamlit_autorefresh import st_autorefresh

APP_TITLE = "GoldLive Luxe"
DB_PATH = Path(__file__).with_name("goldlive.db")

ASSETS = {
    "XAUINR": {"name": "Gold Spot", "unit": "INR/oz"},
    "XAGINR": {"name": "Silver Spot", "unit": "INR/oz"},
    "XPTINR": {"name": "Platinum Spot", "unit": "INR/oz"},
    "USDINR": {"name": "USDINR", "unit": "FX"},
}
STOOQ_MAP = {
    "XAUINR": "xauinr",
    "XAGINR": "xaginr",
    "XPTINR": "xptinr",
    "USDINR": "usdinr",
}

DEFAULT_WATCHLIST = ["XAUINR", "XAGINR", "XPTINR", "USDINR"]


st.set_page_config(page_title=APP_TITLE, page_icon="\U0001F48D", layout="wide")
st_autorefresh(interval=3_600_000, key="hourly_refresh")


@st.cache_resource
def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS watchlist (
            symbol TEXT PRIMARY KEY
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS price_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            snapshot_hour TEXT NOT NULL,
            symbol TEXT NOT NULL,
            price REAL NOT NULL,
            UNIQUE(snapshot_hour, symbol)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            direction TEXT NOT NULL,
            target_price REAL NOT NULL,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            triggered_at TEXT
        )
        """
    )

    watch_rows = conn.execute("SELECT symbol FROM watchlist").fetchall()
    current = [r[0] for r in watch_rows]
    valid = [s for s in current if s in ASSETS]
    if not valid:
        conn.execute("DELETE FROM watchlist")
        conn.executemany("INSERT INTO watchlist(symbol) VALUES(?)", [(s,) for s in DEFAULT_WATCHLIST])
        conn.commit()
    return conn


@st.cache_data(ttl=1800)
def fetch_quotes(symbols: list[str]) -> pd.DataFrame:
    rows = []
    data = yf.download(
        tickers=" ".join(symbols),
        period="5d",
        interval="1h",
        group_by="ticker",
        auto_adjust=False,
        progress=False,
        threads=False,
    )

    if data is None or data.empty:
        raise ValueError("No market data received right now.")

    for symbol in symbols:
        if isinstance(data.columns, pd.MultiIndex):
            if symbol not in data.columns.get_level_values(0):
                continue
            symbol_data = data[symbol].copy()
        else:
            # When only one symbol is requested, columns are flat.
            symbol_data = data.copy()

        if "Close" not in symbol_data.columns:
            continue

        close = symbol_data["Close"].dropna()
        if close.empty:
            continue

        latest = float(close.iloc[-1])
        prev = float(close.iloc[-2]) if len(close) > 1 else latest
        delta = latest - prev
        delta_pct = (delta / prev * 100) if prev else 0.0
        last_index = close.index[-1]
        if isinstance(last_index, pd.Timestamp):
            if last_index.tzinfo is None:
                last_ts = last_index.tz_localize("UTC").to_pydatetime()
            else:
                last_ts = last_index.tz_convert("UTC").to_pydatetime()
        else:
            last_ts = dt.datetime.now(dt.timezone.utc)

        rows.append(
            {
                "symbol": symbol,
                "name": ASSETS.get(symbol, {}).get("name", symbol),
                "unit": ASSETS.get(symbol, {}).get("unit", ""),
                "price": latest,
                "delta": delta,
                "delta_pct": delta_pct,
                "last_ts": last_ts,
                "source": "Live",
            }
        )

    if not rows:
        raise ValueError("No market data received right now.")
    return pd.DataFrame(rows)


@st.cache_data(ttl=1800)
def fetch_quotes_stooq(symbols: list[str]) -> pd.DataFrame:
    rows = []
    for symbol in symbols:
        stooq_symbol = STOOQ_MAP.get(symbol)
        if not stooq_symbol:
            continue

        url = f"https://stooq.com/q/d/l/?s={stooq_symbol}&i=d"
        hist = pd.read_csv(url)
        if hist.empty:
            continue

        hist = hist.dropna(subset=["Close"])
        if hist.empty:
            continue

        latest = float(hist["Close"].iloc[-1])
        prev = float(hist["Close"].iloc[-2]) if len(hist) > 1 else latest
        delta = latest - prev
        delta_pct = (delta / prev * 100) if prev else 0.0
        last_ts = pd.to_datetime(hist["Date"].iloc[-1]).tz_localize("UTC").to_pydatetime()

        rows.append(
            {
                "symbol": symbol,
                "name": ASSETS.get(symbol, {}).get("name", symbol),
                "unit": ASSETS.get(symbol, {}).get("unit", ""),
                "price": latest,
                "delta": delta,
                "delta_pct": delta_pct,
                "last_ts": last_ts,
                "source": "Stooq",
            }
        )

    if not rows:
        raise ValueError("No market data received from Stooq.")
    return pd.DataFrame(rows)


@st.cache_data(ttl=900)
def fetch_chart(symbol: str) -> pd.DataFrame:
    data = yf.Ticker(symbol).history(period="1mo", interval="1h")
    if data.empty:
        data = yf.Ticker(symbol).history(period="6mo", interval="1d")
    if data.empty:
        raise ValueError("Chart data is not available now.")
    chart = data.reset_index()[["Datetime" if "Datetime" in data.reset_index().columns else "Date", "Open", "High", "Low", "Close", "Volume"]]
    col = chart.columns[0]
    chart = chart.rename(columns={col: "timestamp"})
    return chart


@st.cache_data(ttl=1800)
def fetch_chart_stooq(symbol: str) -> pd.DataFrame:
    stooq_symbol = STOOQ_MAP.get(symbol)
    if not stooq_symbol:
        raise ValueError("Chart symbol is not mapped for Stooq.")
    chart = pd.read_csv(f"https://stooq.com/q/d/l/?s={stooq_symbol}&i=d")
    if chart.empty:
        raise ValueError("Stooq chart data is not available now.")
    chart = chart.rename(columns={"Date": "timestamp"})
    chart["timestamp"] = pd.to_datetime(chart["timestamp"], utc=True)
    if "Volume" not in chart.columns:
        chart["Volume"] = 0
    return chart[["timestamp", "Open", "High", "Low", "Close", "Volume"]]


@st.cache_data(ttl=3600)
def fetch_gold_news_google() -> list[dict]:
    rss_url = "https://news.google.com/rss/search?q=gold+price+market&hl=en-IN&gl=IN&ceid=IN:en"
    text = requests.get(rss_url, timeout=20).text
    root = ET.fromstring(text)
    news_items = root.findall("./channel/item")
    result = []
    for item in news_items[:12]:
        title = item.findtext("title", default="No title")
        link = item.findtext("link", default="")
        pub_date = item.findtext("pubDate", default="")
        source = item.find("source")
        publisher = source.text if source is not None else "Google News"

        published_at = pub_date
        if pub_date:
            try:
                ts = pd.to_datetime(pub_date, utc=True)
                published_at = ts.tz_convert("Asia/Kolkata").strftime("%d %b %Y, %I:%M %p IST")
            except Exception:
                pass

        result.append(
            {
                "title": title,
                "link": link,
                "publisher": publisher,
                "published_at": published_at,
            }
        )
    return result


def get_latest_saved_quotes(conn: sqlite3.Connection, symbols: list[str]) -> pd.DataFrame:
    if not symbols:
        return pd.DataFrame()

    placeholders = ",".join(["?"] * len(symbols))
    rows = conn.execute(
        f"""
        SELECT p1.snapshot_hour, p1.symbol, p1.price
        FROM price_history p1
        JOIN (
            SELECT symbol, MAX(snapshot_hour) AS mx
            FROM price_history
            GROUP BY symbol
        ) latest
          ON p1.symbol = latest.symbol AND p1.snapshot_hour = latest.mx
        WHERE p1.symbol IN ({placeholders})
        """,
        symbols,
    ).fetchall()

    if not rows:
        return pd.DataFrame()

    output = []
    for snapshot_hour, symbol, price in rows:
        ts = pd.to_datetime(snapshot_hour, utc=True)
        output.append(
            {
                "symbol": symbol,
                "name": ASSETS.get(symbol, {}).get("name", symbol),
                "unit": ASSETS.get(symbol, {}).get("unit", ""),
                "price": float(price),
                "delta": 0.0,
                "delta_pct": 0.0,
                "last_ts": ts.to_pydatetime(),
                "source": "Cached",
            }
        )
    return pd.DataFrame(output)


def get_symbol_saved_history(conn: sqlite3.Connection, symbol: str) -> pd.DataFrame:
    rows = conn.execute(
        """
        SELECT snapshot_hour, price
        FROM price_history
        WHERE symbol = ?
        ORDER BY snapshot_hour ASC
        """,
        (symbol,),
    ).fetchall()
    if not rows:
        return pd.DataFrame(columns=["snapshot_hour", "price"])
    df = pd.DataFrame(rows, columns=["snapshot_hour", "price"])
    df["snapshot_hour"] = pd.to_datetime(df["snapshot_hour"], utc=True).dt.tz_convert("Asia/Kolkata")
    return df


def oz_to_10g(price_per_oz: float) -> float:
    # 1 troy ounce = 31.1034768 grams
    return float(price_per_oz) / 31.1034768 * 10


def oz_to_1g(price_per_oz: float) -> float:
    # 1 troy ounce = 31.1034768 grams
    return float(price_per_oz) / 31.1034768


def save_hourly_snapshot(conn: sqlite3.Connection, quotes_df: pd.DataFrame) -> None:
    current_hour = dt.datetime.now(dt.timezone.utc).replace(minute=0, second=0, microsecond=0).isoformat()
    payload = [(current_hour, row["symbol"], float(row["price"])) for _, row in quotes_df.iterrows()]
    conn.executemany(
        "INSERT OR IGNORE INTO price_history(snapshot_hour, symbol, price) VALUES (?, ?, ?)",
        payload,
    )
    conn.commit()


def get_watchlist(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute("SELECT symbol FROM watchlist ORDER BY symbol").fetchall()
    return [r[0] for r in rows]


def add_watch_symbol(conn: sqlite3.Connection, symbol: str) -> None:
    conn.execute("INSERT OR IGNORE INTO watchlist(symbol) VALUES(?)", (symbol,))
    conn.commit()


def remove_watch_symbol(conn: sqlite3.Connection, symbol: str) -> None:
    conn.execute("DELETE FROM watchlist WHERE symbol = ?", (symbol,))
    conn.commit()


def create_alert(conn: sqlite3.Connection, symbol: str, direction: str, target_price: float) -> None:
    conn.execute(
        """
        INSERT INTO alerts(symbol, direction, target_price, created_at)
        VALUES (?, ?, ?, ?)
        """,
        (symbol, direction, target_price, dt.datetime.now(dt.timezone.utc).isoformat()),
    )
    conn.commit()


def evaluate_alerts(conn: sqlite3.Connection, quotes_df: pd.DataFrame) -> list[str]:
    active = conn.execute(
        "SELECT id, symbol, direction, target_price FROM alerts WHERE active = 1"
    ).fetchall()
    price_map = {r["symbol"]: float(r["price"]) for _, r in quotes_df.iterrows()}
    triggered_messages = []

    for alert_id, symbol, direction, target in active:
        live_price = price_map.get(symbol)
        if live_price is None:
            continue

        hit = (direction == "Above" and live_price >= target) or (direction == "Below" and live_price <= target)
        if hit:
            triggered_messages.append(
                f"Alert hit: {ASSETS.get(symbol, {}).get('name', symbol)} is {live_price:,.2f} ({direction} {target:,.2f})"
            )
            conn.execute(
                "UPDATE alerts SET active = 0, triggered_at = ? WHERE id = ?",
                (dt.datetime.now(dt.timezone.utc).isoformat(), alert_id),
            )
    conn.commit()
    return triggered_messages


def get_alerts_df(conn: sqlite3.Connection) -> pd.DataFrame:
    rows = conn.execute(
        """
        SELECT id, symbol, direction, target_price, active, created_at, triggered_at
        FROM alerts
        ORDER BY id DESC
        """
    ).fetchall()
    if not rows:
        return pd.DataFrame(columns=["id", "symbol", "direction", "target_price", "active", "created_at", "triggered_at"])

    df = pd.DataFrame(rows, columns=["id", "symbol", "direction", "target_price", "active", "created_at", "triggered_at"])
    df["asset"] = df["symbol"].map(lambda s: ASSETS.get(s, {}).get("name", s))
    df["status"] = df["active"].map({1: "Active", 0: "Completed"})
    return df[["id", "asset", "symbol", "direction", "target_price", "status", "created_at", "triggered_at"]]


def get_history_df(conn: sqlite3.Connection) -> pd.DataFrame:
    rows = conn.execute(
        """
        SELECT snapshot_hour, symbol, price
        FROM price_history
        ORDER BY snapshot_hour DESC
        """
    ).fetchall()
    if not rows:
        return pd.DataFrame(columns=["snapshot_hour", "symbol", "price"])
    hist = pd.DataFrame(rows, columns=["snapshot_hour", "symbol", "price"])
    hist["asset"] = hist["symbol"].map(lambda s: ASSETS.get(s, {}).get("name", s))
    return hist[["snapshot_hour", "asset", "symbol", "price"]]


def build_excel(quotes_df: pd.DataFrame, history_df: pd.DataFrame, alerts_df: pd.DataFrame) -> bytes:
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        quotes_df.to_excel(writer, index=False, sheet_name="Live_Quotes")
        history_df.to_excel(writer, index=False, sheet_name="Hourly_History")
        alerts_df.to_excel(writer, index=False, sheet_name="Alerts")
    return output.getvalue()


st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Cinzel:wght@500;600;700&family=Manrope:wght@400;500;700&display=swap');

    .stApp {
        background:
            radial-gradient(circle at 10% 12%, rgba(239, 195, 101, 0.16), transparent 30%),
            radial-gradient(circle at 90% 18%, rgba(197, 135, 58, 0.14), transparent 34%),
            linear-gradient(130deg, #0c0a07 0%, #15110a 45%, #1e170d 100%);
        color: #f7ecd4;
        font-family: 'Manrope', sans-serif;
    }

    .block-container { max-width: 1250px; }

    .hero {
        border: 1px solid rgba(231, 187, 98, 0.45);
        border-radius: 18px;
        padding: 22px;
        background: linear-gradient(125deg, rgba(56, 41, 20, 0.55), rgba(22, 17, 10, 0.9));
        box-shadow: inset 0 0 40px rgba(226, 178, 85, 0.08), 0 14px 34px rgba(0, 0, 0, 0.33);
        margin-bottom: 16px;
    }

    .hero h1 {
        font-family: 'Cinzel', serif;
        color: #f2cd87;
        margin: 0;
        font-size: 2.2rem;
    }

    .hero p { color: #dbc294; margin-top: 6px; margin-bottom: 0; }

    [data-testid='stMetric'] {
        border: 1px solid rgba(239, 195, 101, 0.28);
        border-radius: 12px;
        background: rgba(232, 193, 114, 0.08);
    }

    [data-testid='stMetricLabel'] { color: #dbc294; }
    [data-testid='stMetricValue'] { color: #f2cd87; font-family: 'Cinzel', serif; }
    </style>
    """,
    unsafe_allow_html=True,
)

conn = get_conn()

with st.sidebar:
    st.header("Branding")
    brand_name = st.text_input("Brand Name", value="Principal Precious Metals Desk")
    brand_tagline = st.text_input("Tagline", value="Live metals intelligence, updated hourly")

    st.header("Data Source")
    st.info("Indian market feed mode is active (Stooq INR symbols + local cache backup).")

    st.header("Watchlist")
    current_watchlist = get_watchlist(conn)
    available_to_add = [s for s in ASSETS.keys() if s not in current_watchlist]
    if available_to_add:
        add_symbol = st.selectbox("Add symbol", available_to_add)
        if st.button("Add To Watchlist", use_container_width=True):
            add_watch_symbol(conn, add_symbol)
            st.cache_data.clear()
            st.rerun()
    else:
        st.info("All symbols are already in watchlist.")

    if current_watchlist:
        remove_symbol = st.selectbox("Remove symbol", current_watchlist)
        if st.button("Remove From Watchlist", use_container_width=True):
            remove_watch_symbol(conn, remove_symbol)
            st.cache_data.clear()
            st.rerun()
    else:
        st.info("Watchlist is empty.")

st.markdown(
    f"""
    <div class='hero'>
        <h1>{brand_name}</h1>
        <p>{brand_tagline}</p>
    </div>
    """,
    unsafe_allow_html=True,
)

try:
    watchlist_symbols = get_watchlist(conn)
    provider_used = "Stooq INR"
    quotes_error = ""
    try:
        quotes_df = fetch_quotes_stooq(watchlist_symbols)
    except Exception as live_exc:
        quotes_error = str(live_exc)
        quotes_df = get_latest_saved_quotes(conn, watchlist_symbols)
        if quotes_df.empty:
            raise

    save_hourly_snapshot(conn, quotes_df)
    triggered = evaluate_alerts(conn, quotes_df)

    if quotes_error:
        st.warning("Live feed temporarily unavailable. Showing latest saved Indian market snapshot.")
        st.caption(f"Source message: {quotes_error}")

    st.caption(f"Current provider: {provider_used}")

    if triggered:
        for msg in triggered:
            st.warning(msg)

    tabs = st.tabs(["Live Board", "Chart Studio", "Alerts", "News & Export"])

    with tabs[0]:
        st.subheader("Live Indian Market Board")
        metals_df = quotes_df[quotes_df["symbol"].isin(["XAUINR", "XAGINR", "XPTINR"])].copy()
        fx_df = quotes_df[quotes_df["symbol"] == "USDINR"].copy()

        cols = st.columns(max(1, len(metals_df)))
        for i, (_, row) in enumerate(metals_df.iterrows()):
            price_10g = oz_to_10g(row["price"])
            delta_10g = oz_to_10g(row["delta"])
            cols[i].metric(
                f"{row['name']} (INR/10g)",
                f"INR {price_10g:,.2f}",
                f"INR {delta_10g:+,.2f} ({row['delta_pct']:+.2f}%)",
            )

        if not fx_df.empty:
            fx_row = fx_df.iloc[0]
            st.caption(f"USDINR: {fx_row['price']:,.4f} ({fx_row['delta']:+.4f}, {fx_row['delta_pct']:+.2f}%)")

        board_df = metals_df.copy()
        board_df["Price (INR/10g)"] = board_df["price"].apply(lambda x: round(oz_to_10g(x), 2))
        board_df["Price (INR/gram)"] = board_df["price"].apply(lambda x: round(oz_to_1g(x), 2))
        board_df["Change (INR/10g)"] = board_df["delta"].apply(lambda x: round(oz_to_10g(x), 2))
        board_df["last_ts"] = pd.to_datetime(board_df["last_ts"], utc=True).dt.tz_convert("Asia/Kolkata").dt.strftime("%d %b %Y %I:%M %p")
        board_df = board_df[["name", "symbol", "Price (INR/10g)", "Price (INR/gram)", "Change (INR/10g)", "delta_pct", "last_ts"]]
        board_df.columns = ["Asset", "Symbol", "Live Price (INR/10g)", "Live Price (INR/gram)", "Change (INR/10g)", "Change %", "Last Update (IST)"]
        st.dataframe(board_df, use_container_width=True)

    with tabs[1]:
        st.subheader("Price Chart")
        symbol = st.selectbox("Choose asset", watchlist_symbols, key="chart_symbol")
        try:
            chart = fetch_chart_stooq(symbol)
            chart["timestamp"] = pd.to_datetime(chart["timestamp"], utc=True).dt.tz_convert("Asia/Kolkata")
        except Exception:
            chart = get_symbol_saved_history(conn, symbol).rename(columns={"snapshot_hour": "timestamp"})
            if chart.empty:
                raise ValueError("Chart data is not available now.")
            chart["Open"] = chart["price"]
            chart["High"] = chart["price"]
            chart["Low"] = chart["price"]
            chart["Close"] = chart["price"]
            chart["Volume"] = 0

        fig = go.Figure()
        fig.add_trace(
            go.Candlestick(
                x=chart["timestamp"],
                open=chart["Open"],
                high=chart["High"],
                low=chart["Low"],
                close=chart["Close"],
                name=ASSETS.get(symbol, {}).get("name", symbol),
            )
        )
        fig.update_layout(
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(0,0,0,0)",
            font=dict(color="#f7ecd4"),
            xaxis=dict(showgrid=False),
            yaxis=dict(showgrid=True, gridcolor="rgba(231, 187, 98, 0.15)"),
            height=520,
            margin=dict(l=20, r=20, t=20, b=20),
        )
        st.plotly_chart(fig, use_container_width=True)

    with tabs[2]:
        st.subheader("Price Alerts")
        c1, c2, c3 = st.columns(3)
        with c1:
            alert_symbol = st.selectbox("Symbol", watchlist_symbols, key="alert_symbol")
        with c2:
            direction = st.selectbox("Trigger", ["Above", "Below"])
        with c3:
            default_target = 460000.0 if alert_symbol == "XAUINR" else (7400.0 if alert_symbol == "XAGINR" else (196000.0 if alert_symbol == "XPTINR" else 92.0))
            step_size = 10.0 if alert_symbol != "USDINR" else 0.05
            target_price = st.number_input("Target Price", min_value=0.0, value=default_target, step=step_size)

        if st.button("Create Alert"):
            create_alert(conn, alert_symbol, direction, float(target_price))
            st.success("Alert created.")

        alerts_df = get_alerts_df(conn)
        st.dataframe(alerts_df, use_container_width=True)

    with tabs[3]:
        st.subheader("Gold News")
        news = fetch_gold_news_google()
        if news:
            for item in news:
                st.markdown(f"**{item['title']}**")
                st.caption(f"{item['publisher']} | {item['published_at']}")
                if item["link"]:
                    st.markdown(f"[Read full article]({item['link']})")
                st.markdown("---")
        else:
            st.info("No news available right now.")

        history_df = get_history_df(conn)
        export_df = quotes_df.copy()
        export_df["last_ts"] = pd.to_datetime(export_df["last_ts"], utc=True).dt.tz_convert("Asia/Kolkata").dt.strftime("%Y-%m-%d %H:%M:%S")

        excel_bytes = build_excel(export_df, history_df, get_alerts_df(conn))
        st.download_button(
            label="Download Full Report (Excel)",
            data=excel_bytes,
            file_name=f"goldlive_report_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

    st.caption(
        "Data source: Stooq INR symbols (XAUINR, XAGINR, XPTINR, USDINR) and Google News. App refreshes every hour and stores local snapshots."
    )

except Exception as exc:
    st.error("Market data is not available at this moment.")
    st.info("Please refresh after 1-2 minutes.")
    st.caption(f"Detail: {exc}")
