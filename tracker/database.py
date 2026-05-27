"""
database.py — SQLite 持久化层（升级版）
新增：深度分析表、股票追踪表、作者画像表、AI 建议表
"""

import sqlite3
import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


class Database:
    def __init__(self, db_path: str = "investment_opinions.db"):
        self.db_path = Path(db_path)
        self._conn: Optional[sqlite3.Connection] = None
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(
                str(self.db_path),
                check_same_thread=False,
                detect_types=sqlite3.PARSE_DECLTYPES | sqlite3.PARSE_COLNAMES,
            )
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
        return self._conn

    def close(self):
        if self._conn:
            self._conn.close()
            self._conn = None

    def _init_db(self):
        conn = self._get_conn()
        conn.executescript("""
            -- ── 原始观点表 ──────────────────────────────────
            CREATE TABLE IF NOT EXISTS opinions (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                source       TEXT    NOT NULL,
                source_id    TEXT    NOT NULL,
                author       TEXT    NOT NULL,
                author_label TEXT,
                content      TEXT    NOT NULL,
                url          TEXT,
                tags         TEXT,
                published_at TIMESTAMP NOT NULL,
                fetched_at   TIMESTAMP NOT NULL DEFAULT (datetime('now')),
                sentiment    TEXT,
                assets       TEXT,
                key_opinion  TEXT,
                confidence   TEXT,
                raw_analysis TEXT,
                UNIQUE(source, source_id)
            );
            CREATE INDEX IF NOT EXISTS idx_op_pub  ON opinions (published_at DESC);
            CREATE INDEX IF NOT EXISTS idx_op_auth ON opinions (author);
            CREATE INDEX IF NOT EXISTS idx_op_sent ON opinions (sentiment);

            -- ── 深度分析表（每条观点对应一条）────────────────
            CREATE TABLE IF NOT EXISTS deep_analyses (
                opinion_id        INTEGER PRIMARY KEY REFERENCES opinions(id) ON DELETE CASCADE,
                investment_thesis TEXT,          -- 核心投资逻辑摘要
                reasoning         TEXT,          -- JSON 数组：逻辑要点列表
                strategy_type     TEXT,          -- 价值/成长/动量/事件驱动/宏观/技术
                time_horizon      TEXT,          -- 短期/中期/长期/不明确
                key_catalysts     TEXT,          -- JSON 数组：主要催化剂
                risk_factors      TEXT,          -- JSON 数组：风险点
                market_view       TEXT,          -- 对大市的看法
                sector_focus      TEXT,          -- JSON 数组：行业
                analyzed_at       TIMESTAMP NOT NULL DEFAULT (datetime('now')),
                model_used        TEXT,
                raw_json          TEXT
            );

            -- ── 股票提及 & 表现追踪表 ─────────────────────────
            CREATE TABLE IF NOT EXISTS stock_mentions (
                id               INTEGER PRIMARY KEY AUTOINCREMENT,
                opinion_id       INTEGER REFERENCES opinions(id) ON DELETE CASCADE,
                ticker           TEXT NOT NULL,
                action           TEXT,           -- 看多/看空/持有/关注/目标价
                target_price     REAL,
                price_at_mention REAL,           -- 提及时价格
                price_current    REAL,           -- 最新价格（定时刷新）
                currency         TEXT DEFAULT 'USD',
                performance_pct  REAL,           -- (current-mention)/mention*100
                mention_date     TIMESTAMP,
                price_updated_at TIMESTAMP,
                UNIQUE(opinion_id, ticker)
            );
            CREATE INDEX IF NOT EXISTS idx_sm_ticker ON stock_mentions (ticker);

            -- ── 作者画像表 ────────────────────────────────────
            CREATE TABLE IF NOT EXISTS author_profiles (
                author            TEXT PRIMARY KEY,
                author_label      TEXT,
                strategy_summary  TEXT,          -- AI 总结的投资风格
                strategy_type     TEXT,          -- 主要策略类型
                preferred_sectors TEXT,          -- JSON 数组
                key_themes        TEXT,          -- JSON 数组：长期关注主题
                typical_horizon   TEXT,          -- 惯常持仓周期
                total_opinions    INTEGER DEFAULT 0,
                bullish_count     INTEGER DEFAULT 0,
                bearish_count     INTEGER DEFAULT 0,
                neutral_count     INTEGER DEFAULT 0,
                tracked_stocks    TEXT,          -- JSON 数组：追踪过的股票
                notable_calls     TEXT,          -- JSON 数组：重要观点摘录
                updated_at        TIMESTAMP
            );

            -- ── AI 综合建议表 ─────────────────────────────────
            CREATE TABLE IF NOT EXISTS recommendations (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                generated_at    TIMESTAMP NOT NULL DEFAULT (datetime('now')),
                hours_analyzed  INTEGER,
                opinion_count   INTEGER,
                market_context  TEXT,            -- 当前市场环境描述
                consensus_view  TEXT,            -- 分析师共识
                top_bullish     TEXT,            -- JSON：最多人看多的标的
                top_bearish     TEXT,            -- JSON：最多人看空的标的
                dominant_strategy TEXT,          -- 当前主流策略
                key_themes      TEXT,            -- JSON：当前热点主题
                risk_warnings   TEXT,            -- JSON：主要风险提示
                next_steps      TEXT,            -- JSON：具体行动建议
                summary         TEXT,            -- 整体总结（中文长文）
                raw_json        TEXT
            );

            -- ── 抓取状态表 ────────────────────────────────────
            CREATE TABLE IF NOT EXISTS fetch_state (
                source       TEXT NOT NULL,
                account      TEXT NOT NULL,
                last_id      TEXT,
                last_fetched TIMESTAMP,
                error_count  INTEGER DEFAULT 0,
                PRIMARY KEY (source, account)
            );

            -- ── 历史抓取记录表（避免重复搜索）────────────────
            CREATE TABLE IF NOT EXISTS fetch_history (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                source       TEXT NOT NULL,          -- 'telegram' / 'twitter'
                channel      TEXT NOT NULL,          -- 频道用户名或ID
                filter_user  TEXT DEFAULT '',        -- 指定用户（空=全部）
                date_from    DATE NOT NULL,
                date_to      DATE NOT NULL,
                fetched_at   TIMESTAMP NOT NULL DEFAULT (datetime('now')),
                msg_count    INTEGER DEFAULT 0,      -- 实际存入的消息数
                UNIQUE(source, channel, filter_user, date_from, date_to)
            );
            CREATE INDEX IF NOT EXISTS idx_fh_channel ON fetch_history (source, channel);
        """)
        conn.commit()
        logger.info("Database initialized at %s", self.db_path)

    # ════════════════════════════════════════════════════
    # 观点 CRUD
    # ════════════════════════════════════════════════════

    def save_opinion(self, source, source_id, author, content, published_at,
                     author_label="", url="", tags=None, analysis=None) -> bool:
        tags_json = json.dumps(tags or [], ensure_ascii=False)
        analysis  = analysis or {}
        try:
            conn = self._get_conn()
            conn.execute("""
                INSERT OR IGNORE INTO opinions
                    (source,source_id,author,author_label,content,url,tags,published_at,
                     sentiment,assets,key_opinion,confidence,raw_analysis)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (
                source, str(source_id), author, author_label, content, url, tags_json,
                published_at.isoformat(),
                analysis.get("sentiment"),
                json.dumps(analysis.get("assets", []), ensure_ascii=False),
                analysis.get("key_opinion"),
                analysis.get("confidence"),
                json.dumps(analysis, ensure_ascii=False) if analysis else None,
            ))
            conn.commit()
            return conn.execute("SELECT changes()").fetchone()[0] > 0
        except Exception as e:
            logger.error("save_opinion error: %s", e)
            return False

    def get_opinion_by_id(self, opinion_id: int) -> Optional[dict]:
        row = self._get_conn().execute(
            "SELECT * FROM opinions WHERE id=?", (opinion_id,)
        ).fetchone()
        return dict(row) if row else None

    def get_recent(self, hours=24, limit=50, source=None, sentiment=None) -> list[dict]:
        since = (datetime.utcnow() - timedelta(hours=hours)).isoformat()
        q = "SELECT * FROM opinions WHERE published_at >= ?"
        params = [since]
        if source:
            q += " AND source=?"; params.append(source)
        if sentiment:
            q += " AND sentiment=?"; params.append(sentiment)
        q += " ORDER BY published_at DESC LIMIT ?"
        params.append(limit)
        return [dict(r) for r in self._get_conn().execute(q, params).fetchall()]

    def get_by_author(self, author, limit=30) -> list[dict]:
        return [dict(r) for r in self._get_conn().execute(
            "SELECT * FROM opinions WHERE author=? ORDER BY published_at DESC LIMIT ?",
            (author, limit)
        ).fetchall()]

    def get_by_sentiment(self, sentiment, hours=24) -> list[dict]:
        since = (datetime.utcnow() - timedelta(hours=hours)).isoformat()
        return [dict(r) for r in self._get_conn().execute(
            "SELECT * FROM opinions WHERE sentiment=? AND published_at>=? ORDER BY published_at DESC",
            (sentiment, since)
        ).fetchall()]

    def search(self, keyword, limit=30) -> list[dict]:
        return [dict(r) for r in self._get_conn().execute(
            "SELECT * FROM opinions WHERE content LIKE ? ORDER BY published_at DESC LIMIT ?",
            (f"%{keyword}%", limit)
        ).fetchall()]

    def needs_deep_analysis(self, opinion_id: int) -> bool:
        row = self._get_conn().execute(
            "SELECT 1 FROM deep_analyses WHERE opinion_id=?", (opinion_id,)
        ).fetchone()
        return row is None

    # ════════════════════════════════════════════════════
    # 深度分析
    # ════════════════════════════════════════════════════

    def save_deep_analysis(self, opinion_id: int, analysis: dict) -> bool:
        try:
            conn = self._get_conn()
            conn.execute("""
                INSERT OR REPLACE INTO deep_analyses
                    (opinion_id,investment_thesis,reasoning,strategy_type,time_horizon,
                     key_catalysts,risk_factors,market_view,sector_focus,model_used,raw_json)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
            """, (
                opinion_id,
                analysis.get("investment_thesis"),
                json.dumps(analysis.get("reasoning_points", []), ensure_ascii=False),
                analysis.get("strategy_type"),
                analysis.get("time_horizon"),
                json.dumps(analysis.get("key_catalysts", []), ensure_ascii=False),
                json.dumps(analysis.get("risk_factors", []), ensure_ascii=False),
                analysis.get("market_view"),
                json.dumps(analysis.get("sector_focus", []), ensure_ascii=False),
                analysis.get("_model"),
                json.dumps(analysis, ensure_ascii=False),
            ))
            conn.commit()
            return True
        except Exception as e:
            logger.error("save_deep_analysis error: %s", e)
            return False

    def get_deep_analysis(self, opinion_id: int) -> Optional[dict]:
        row = self._get_conn().execute(
            "SELECT * FROM deep_analyses WHERE opinion_id=?", (opinion_id,)
        ).fetchone()
        if not row:
            return None
        d = dict(row)
        for f in ("reasoning", "key_catalysts", "risk_factors", "sector_focus"):
            try:
                d[f] = json.loads(d[f] or "[]")
            except Exception:
                d[f] = []
        return d

    def get_opinions_with_analysis(self, hours=24, limit=50) -> list[dict]:
        since = (datetime.utcnow() - timedelta(hours=hours)).isoformat()
        rows = self._get_conn().execute("""
            SELECT o.*, d.investment_thesis, d.reasoning, d.strategy_type,
                   d.time_horizon, d.key_catalysts, d.risk_factors, d.market_view
            FROM opinions o
            LEFT JOIN deep_analyses d ON o.id = d.opinion_id
            WHERE o.published_at >= ?
            ORDER BY o.published_at DESC
            LIMIT ?
        """, (since, limit)).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            for f in ("reasoning", "key_catalysts", "risk_factors", "assets", "tags"):
                v = d.get(f)
                if isinstance(v, str):
                    try:
                        d[f] = json.loads(v)
                    except Exception:
                        d[f] = []
            result.append(d)
        return result

    # ════════════════════════════════════════════════════
    # 股票提及 & 表现
    # ════════════════════════════════════════════════════

    def save_stock_mention(self, opinion_id: int, ticker: str, action: str = None,
                           target_price: float = None, price_at_mention: float = None,
                           mention_date: datetime = None, currency: str = "USD"):
        try:
            conn = self._get_conn()
            conn.execute("""
                INSERT OR IGNORE INTO stock_mentions
                    (opinion_id,ticker,action,target_price,price_at_mention,
                     mention_date,currency)
                VALUES (?,?,?,?,?,?,?)
            """, (
                opinion_id, ticker.upper(), action,
                target_price, price_at_mention,
                (mention_date or datetime.utcnow()).isoformat(),
                currency,
            ))
            conn.commit()
        except Exception as e:
            logger.error("save_stock_mention error: %s", e)

    def update_stock_price(self, ticker: str, current_price: float):
        conn = self._get_conn()
        conn.execute("""
            UPDATE stock_mentions
            SET price_current    = ?,
                price_updated_at = datetime('now'),
                performance_pct  = CASE
                    WHEN price_at_mention IS NOT NULL AND price_at_mention > 0
                    THEN ROUND((?-price_at_mention)/price_at_mention*100, 2)
                    ELSE NULL END
            WHERE ticker=?
        """, (current_price, current_price, ticker.upper()))
        conn.commit()

    def get_tracked_stocks(self, hours=168) -> list[dict]:
        since = (datetime.utcnow() - timedelta(hours=hours)).isoformat()
        rows = self._get_conn().execute("""
            SELECT
                sm.ticker, sm.action, sm.target_price,
                sm.price_at_mention, sm.price_current, sm.performance_pct,
                sm.currency, sm.mention_date, sm.price_updated_at,
                o.author, o.author_label, o.content, o.sentiment,
                COUNT(*) OVER (PARTITION BY sm.ticker) AS mention_count
            FROM stock_mentions sm
            JOIN opinions o ON sm.opinion_id = o.id
            WHERE sm.mention_date >= ?
            ORDER BY sm.mention_date DESC
        """, (since,)).fetchall()
        return [dict(r) for r in rows]

    def get_stock_summary(self, hours=168) -> list[dict]:
        """按股票汇总：提及次数、看多/空比例、平均表现"""
        since = (datetime.utcnow() - timedelta(hours=hours)).isoformat()
        rows = self._get_conn().execute("""
            SELECT
                sm.ticker,
                COUNT(DISTINCT sm.opinion_id) AS mention_count,
                SUM(CASE WHEN sm.action LIKE '%看多%' OR sm.action='买入' THEN 1 ELSE 0 END) AS bull_count,
                SUM(CASE WHEN sm.action LIKE '%看空%' OR sm.action='卖出' THEN 1 ELSE 0 END) AS bear_count,
                AVG(sm.performance_pct) AS avg_perf,
                MAX(sm.price_current) AS latest_price,
                MAX(sm.price_updated_at) AS last_update
            FROM stock_mentions sm
            WHERE sm.mention_date >= ?
            GROUP BY sm.ticker
            ORDER BY mention_count DESC
            LIMIT 30
        """, (since,)).fetchall()
        return [dict(r) for r in rows]

    # ════════════════════════════════════════════════════
    # 作者画像
    # ════════════════════════════════════════════════════

    def save_author_profile(self, author: str, profile: dict):
        try:
            conn = self._get_conn()
            conn.execute("""
                INSERT INTO author_profiles
                    (author,author_label,strategy_summary,strategy_type,
                     preferred_sectors,key_themes,typical_horizon,
                     total_opinions,bullish_count,bearish_count,neutral_count,
                     tracked_stocks,notable_calls,updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,datetime('now'))
                ON CONFLICT(author) DO UPDATE SET
                    author_label=excluded.author_label,
                    strategy_summary=excluded.strategy_summary,
                    strategy_type=excluded.strategy_type,
                    preferred_sectors=excluded.preferred_sectors,
                    key_themes=excluded.key_themes,
                    typical_horizon=excluded.typical_horizon,
                    total_opinions=excluded.total_opinions,
                    bullish_count=excluded.bullish_count,
                    bearish_count=excluded.bearish_count,
                    neutral_count=excluded.neutral_count,
                    tracked_stocks=excluded.tracked_stocks,
                    notable_calls=excluded.notable_calls,
                    updated_at=datetime('now')
            """, (
                author,
                profile.get("author_label", author),
                profile.get("strategy_summary"),
                profile.get("strategy_type"),
                json.dumps(profile.get("preferred_sectors", []), ensure_ascii=False),
                json.dumps(profile.get("key_themes", []), ensure_ascii=False),
                profile.get("typical_horizon"),
                profile.get("total_opinions", 0),
                profile.get("bullish_count", 0),
                profile.get("bearish_count", 0),
                profile.get("neutral_count", 0),
                json.dumps(profile.get("tracked_stocks", []), ensure_ascii=False),
                json.dumps(profile.get("notable_calls", []), ensure_ascii=False),
            ))
            conn.commit()
        except Exception as e:
            logger.error("save_author_profile error: %s", e)

    def get_author_profile(self, author: str) -> Optional[dict]:
        row = self._get_conn().execute(
            "SELECT * FROM author_profiles WHERE author=?", (author,)
        ).fetchone()
        if not row:
            return None
        d = dict(row)
        for f in ("preferred_sectors", "key_themes", "tracked_stocks", "notable_calls"):
            try:
                d[f] = json.loads(d[f] or "[]")
            except Exception:
                d[f] = []
        return d

    def get_all_author_profiles(self) -> list[dict]:
        rows = self._get_conn().execute(
            "SELECT * FROM author_profiles ORDER BY total_opinions DESC"
        ).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            for f in ("preferred_sectors", "key_themes", "tracked_stocks", "notable_calls"):
                try:
                    d[f] = json.loads(d[f] or "[]")
                except Exception:
                    d[f] = []
            result.append(d)
        return result

    # ════════════════════════════════════════════════════
    # AI 综合建议
    # ════════════════════════════════════════════════════

    def save_recommendation(self, rec: dict) -> int:
        conn = self._get_conn()
        cur = conn.execute("""
            INSERT INTO recommendations
                (hours_analyzed,opinion_count,market_context,consensus_view,
                 top_bullish,top_bearish,dominant_strategy,key_themes,
                 risk_warnings,next_steps,summary,raw_json)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            rec.get("hours_analyzed"),
            rec.get("opinion_count"),
            rec.get("market_context"),
            rec.get("consensus_view"),
            json.dumps(rec.get("top_bullish", []), ensure_ascii=False),
            json.dumps(rec.get("top_bearish", []), ensure_ascii=False),
            rec.get("dominant_strategy"),
            json.dumps(rec.get("key_themes", []), ensure_ascii=False),
            json.dumps(rec.get("risk_warnings", []), ensure_ascii=False),
            json.dumps(rec.get("next_steps", []), ensure_ascii=False),
            rec.get("summary"),
            json.dumps(rec, ensure_ascii=False),
        ))
        conn.commit()
        return cur.lastrowid

    def get_latest_recommendation(self) -> Optional[dict]:
        row = self._get_conn().execute(
            "SELECT * FROM recommendations ORDER BY generated_at DESC LIMIT 1"
        ).fetchone()
        if not row:
            return None
        d = dict(row)
        for f in ("top_bullish", "top_bearish", "key_themes", "risk_warnings", "next_steps"):
            try:
                d[f] = json.loads(d[f] or "[]")
            except Exception:
                d[f] = []
        return d

    # ════════════════════════════════════════════════════
    # 统计
    # ════════════════════════════════════════════════════

    def get_stats(self, hours=24) -> dict:
        since = (datetime.utcnow() - timedelta(hours=hours)).isoformat()
        conn  = self._get_conn()
        total = conn.execute(
            "SELECT COUNT(*) FROM opinions WHERE published_at>=?", (since,)
        ).fetchone()[0]
        by_source = dict(conn.execute(
            "SELECT source,COUNT(*) FROM opinions WHERE published_at>=? GROUP BY source", (since,)
        ).fetchall())
        sentiment_dist = dict(conn.execute(
            "SELECT COALESCE(sentiment,'未分析'),COUNT(*) FROM opinions WHERE published_at>=? GROUP BY sentiment",
            (since,)
        ).fetchall())
        top_authors = conn.execute("""
            SELECT author,author_label,COUNT(*) cnt
            FROM opinions WHERE published_at>=?
            GROUP BY author ORDER BY cnt DESC LIMIT 10
        """, (since,)).fetchall()
        analyzed = conn.execute(
            "SELECT COUNT(*) FROM deep_analyses d JOIN opinions o ON d.opinion_id=o.id WHERE o.published_at>=?",
            (since,)
        ).fetchone()[0]
        return {
            "period_hours": hours,
            "total": total,
            "analyzed": analyzed,
            "by_source": by_source,
            "sentiment": sentiment_dist,
            "top_authors": [dict(r) for r in top_authors],
        }

    # ════════════════════════════════════════════════════
    # 抓取状态
    # ════════════════════════════════════════════════════

    def get_last_id(self, source, account) -> Optional[str]:
        row = self._get_conn().execute(
            "SELECT last_id FROM fetch_state WHERE source=? AND account=?", (source, account)
        ).fetchone()
        return row["last_id"] if row else None

    def update_fetch_state(self, source, account, last_id, error_count=0):
        conn = self._get_conn()
        conn.execute("""
            INSERT INTO fetch_state (source,account,last_id,last_fetched,error_count)
            VALUES (?,?,?,datetime('now'),?)
            ON CONFLICT(source,account) DO UPDATE SET
                last_id=excluded.last_id,
                last_fetched=excluded.last_fetched,
                error_count=excluded.error_count
        """, (source, account, str(last_id), error_count))
        conn.commit()

    def increment_error_count(self, source, account):
        conn = self._get_conn()
        conn.execute("""
            INSERT INTO fetch_state (source,account,error_count) VALUES (?,?,1)
            ON CONFLICT(source,account) DO UPDATE SET error_count=error_count+1
        """, (source, account))
        conn.commit()

    # ════════════════════════════════════════════════════
    # 历史抓取记录（避免重复搜索）
    # ════════════════════════════════════════════════════

    def save_fetch_history(self, source: str, channel: str, date_from: str,
                           date_to: str, msg_count: int, filter_user: str = ""):
        """记录一次已完成的历史区间抓取"""
        conn = self._get_conn()
        conn.execute("""
            INSERT INTO fetch_history
                (source, channel, filter_user, date_from, date_to, msg_count)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(source, channel, filter_user, date_from, date_to)
            DO UPDATE SET msg_count=excluded.msg_count,
                          fetched_at=datetime('now')
        """, (source, channel, filter_user or "", date_from, date_to, msg_count))
        conn.commit()

    def get_fetch_history(self, source: str, channel: str = None) -> list:
        """查询历史抓取记录（按频道或全部）"""
        conn = self._get_conn()
        if channel:
            rows = conn.execute("""
                SELECT channel, filter_user, date_from, date_to, fetched_at, msg_count
                FROM fetch_history
                WHERE source=? AND channel=?
                ORDER BY date_from DESC
            """, (source, channel)).fetchall()
        else:
            rows = conn.execute("""
                SELECT channel, filter_user, date_from, date_to, fetched_at, msg_count
                FROM fetch_history
                WHERE source=?
                ORDER BY channel, date_from DESC
            """, (source,)).fetchall()
        return [dict(r) for r in rows]

    def clear_opinions(self) -> dict:
        """清空所有观点数据及关联表（保留 fetch_state 和 recommendations）"""
        conn = self._get_conn()
        counts = {}
        # 级联删除：deep_analyses 和 stock_mentions 有 ON DELETE CASCADE
        r = conn.execute("DELETE FROM opinions")
        counts["opinions"] = r.rowcount
        r = conn.execute("DELETE FROM fetch_history")
        counts["fetch_history"] = r.rowcount
        conn.commit()
        # 重置 autoincrement 序列（sqlite_sequence 可能不存在，忽略错误）
        try:
            conn.execute(
                "DELETE FROM sqlite_sequence WHERE name IN ('opinions','fetch_history')"
            )
            conn.commit()
        except Exception:
            pass
        logger.info("clear_opinions: %s", counts)
        return counts

    def has_fetch_overlap(self, source: str, channel: str,
                          date_from: str, date_to: str,
                          filter_user: str = "") -> list:
        """返回与给定区间有重叠的历史记录"""
        conn = self._get_conn()
        rows = conn.execute("""
            SELECT date_from, date_to, fetched_at, msg_count
            FROM fetch_history
            WHERE source=? AND channel=? AND filter_user=?
              AND date_from <= ? AND date_to >= ?
            ORDER BY date_from
        """, (source, channel, filter_user or "", date_to, date_from)).fetchall()
        return [dict(r) for r in rows]
