"""
stock_tracker.py — 股票/加密货币实时价格追踪
使用 yfinance（免费，无需 API Key）
定时刷新所有被提及股票的最新价格，计算自提及以来的涨跌幅
"""

import asyncio
import logging
from datetime import datetime
from typing import Optional

logger = logging.getLogger(__name__)

try:
    import yfinance as yf
    YF_OK = True
except ImportError:
    YF_OK = False
    logger.warning("yfinance not installed. Stock price tracking disabled.")

# 加密货币映射（Telegram/Twitter 常用别名 → yfinance ticker）
CRYPTO_MAP = {
    "BTC":      "BTC-USD",
    "BITCOIN":  "BTC-USD",
    "ETH":      "ETH-USD",
    "ETHEREUM": "ETH-USD",
    "SOL":      "SOL-USD",
    "SOLANA":   "SOL-USD",
    "BNB":      "BNB-USD",
    "XRP":      "XRP-USD",
    "DOGE":     "DOGE-USD",
    "ADA":      "ADA-USD",
    "AVAX":     "AVAX-USD",
    "DOT":      "DOT-USD",
    "MATIC":    "MATIC-USD",
    "LINK":     "LINK-USD",
    "UNI":      "UNI-USD",
    "ATOM":     "ATOM-USD",
    "LTC":      "LTC-USD",
    "BCH":      "BCH-USD",
    "NEAR":     "NEAR-USD",
    "ARB":      "ARB-USD",
    "OP":       "OP-USD",
    "SUI":      "SUI-USD",
    "APT":      "APT-USD",
}

# 无效/跳过的 ticker（常见误识别）
SKIP_TICKERS = {
    "A", "I", "IT", "AT", "IN", "ON", "BY", "SO", "OR",
    "IS", "TO", "BE", "AI",  # AI 在此跳过，因为 yfinance 上没有
    "USD", "EUR", "CNY",
}


class StockTracker:
    REFRESH_INTERVAL = 600   # 每 10 分钟刷新一次价格

    def __init__(self, db):
        self.db = db
        self._running = False
        self._price_cache: dict[str, tuple[float, datetime]] = {}  # ticker -> (price, ts)

    # ── 单只股票价格 ──────────────────────────────────────

    def get_price(self, ticker: str) -> Optional[float]:
        """获取当前价格（带本地缓存，同一 ticker 5 分钟内不重复请求）"""
        if not YF_OK:
            return None

        ticker = ticker.upper()
        if ticker in SKIP_TICKERS:
            return None

        # 缓存检查（5 分钟）
        if ticker in self._price_cache:
            price, ts = self._price_cache[ticker]
            if (datetime.utcnow() - ts).seconds < 300:
                return price

        # 映射加密货币
        yf_ticker = CRYPTO_MAP.get(ticker, ticker)

        try:
            info = yf.Ticker(yf_ticker).fast_info
            price = float(info.get("last_price") or info.get("regularMarketPrice") or 0)
            if price <= 0:
                return None
            self._price_cache[ticker] = (price, datetime.utcnow())
            return price
        except Exception as e:
            logger.debug("get_price(%s) error: %s", yf_ticker, e)
            return None

    def get_price_history(self, ticker: str, period: str = "1mo") -> Optional[dict]:
        """获取历史 OHLCV 数据，用于前端图表"""
        if not YF_OK:
            return None
        yf_ticker = CRYPTO_MAP.get(ticker.upper(), ticker.upper())
        try:
            hist = yf.Ticker(yf_ticker).history(period=period)
            if hist.empty:
                return None
            return {
                "dates":  [str(d.date()) for d in hist.index],
                "closes": [round(float(v), 4) for v in hist["Close"]],
                "opens":  [round(float(v), 4) for v in hist["Open"]],
                "highs":  [round(float(v), 4) for v in hist["High"]],
                "lows":   [round(float(v), 4) for v in hist["Low"]],
                "volumes":[int(v) for v in hist["Volume"]],
            }
        except Exception as e:
            logger.debug("get_price_history(%s) error: %s", ticker, e)
            return None

    def get_ticker_info(self, ticker: str) -> dict:
        """获取基本面数据"""
        if not YF_OK:
            return {}
        yf_ticker = CRYPTO_MAP.get(ticker.upper(), ticker.upper())
        try:
            t = yf.Ticker(yf_ticker)
            info = t.info
            fast = t.fast_info
            return {
                "name":         info.get("longName") or info.get("shortName", ticker),
                "current_price": float(fast.get("last_price") or 0) or None,
                "market_cap":    info.get("marketCap"),
                "pe_ratio":      info.get("trailingPE"),
                "52w_high":      float(fast.get("year_high") or 0) or None,
                "52w_low":       float(fast.get("year_low") or 0) or None,
                "sector":        info.get("sector"),
                "industry":      info.get("industry"),
                "currency":      info.get("currency", "USD"),
                "exchange":      info.get("exchange"),
            }
        except Exception as e:
            logger.debug("get_ticker_info(%s) error: %s", ticker, e)
            return {}

    # ── 批量刷新所有被提及股票的价格 ─────────────────────

    def refresh_all_prices(self):
        """刷新数据库中所有被追踪股票的最新价格"""
        if not YF_OK:
            return

        tracked = self.db.get_tracked_stocks(hours=168)   # 最近 7 天
        tickers = list({r["ticker"] for r in tracked})

        if not tickers:
            return

        logger.info("Refreshing prices for %d tickers: %s", len(tickers), tickers[:10])

        for ticker in tickers:
            price = self.get_price(ticker)
            if price is not None:
                self.db.update_stock_price(ticker, price)
                logger.debug("  %s = %.4f", ticker, price)

        # 同时为新提及的股票记录入场价
        for row in tracked:
            if row.get("price_at_mention") is None:
                price = self.get_price(row["ticker"])
                if price:
                    # 补录入场价
                    conn = self.db._get_conn()
                    conn.execute("""
                        UPDATE stock_mentions SET price_at_mention=?
                        WHERE ticker=? AND price_at_mention IS NULL
                    """, (price, row["ticker"].upper()))
                    conn.commit()

    # ── 后台定时刷新循环 ──────────────────────────────────

    async def run(self):
        if not YF_OK:
            logger.info("Stock tracker skipped (yfinance not installed)")
            return

        self._running = True
        logger.info("Stock price tracker started (refresh every %ds)", self.REFRESH_INTERVAL)

        while self._running:
            try:
                self.refresh_all_prices()
            except Exception as e:
                logger.error("Stock refresh error: %s", e)
            await asyncio.sleep(self.REFRESH_INTERVAL)

    def stop(self):
        self._running = False
