"""
x_tracker.py — X (Twitter) 投资观点追踪器
使用 Tweepy v4 + Twitter API v2 (Bearer Token)

免费账户限制：
  - 每月 500k reads（Basic $100/mo 无此限制）
  - 每次最多拉取 100 条
  - 建议 poll_interval >= 300 秒

账号追踪流程：
  1. 首次运行：拉取最近 10 条推文
  2. 后续运行：从上次记录的最新 tweet_id 起拉取新内容（since_id）
"""

import asyncio
import logging
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger(__name__)

try:
    import tweepy
    TWEEPY_OK = True
except ImportError:
    TWEEPY_OK = False
    logger.warning("tweepy not installed. X tracking will be skipped.")


class XTracker:
    SOURCE = "twitter"

    def __init__(self, config: dict, analyzer, db):
        self.cfg = config.get("twitter", {})
        self.analyzer = analyzer
        self.db = db
        self.accounts = self.cfg.get("accounts", [])
        self.poll_interval = self.cfg.get("poll_interval_seconds", 300)
        self._client: Optional["tweepy.Client"] = None
        self._user_cache: dict[str, str] = {}   # username -> user_id
        self._running = False

    # ── 初始化 ──────────────────────────────────────────

    def _init_client(self) -> bool:
        if not TWEEPY_OK:
            return False
        bearer = self.cfg.get("bearer_token", "")
        if not bearer or bearer.startswith("YOUR_"):
            logger.warning("Twitter bearer_token not configured — X tracking disabled")
            return False
        try:
            self._client = tweepy.Client(
                bearer_token=bearer,
                wait_on_rate_limit=True,
            )
            logger.info("Twitter client initialized")
            return True
        except Exception as e:
            logger.error("Twitter client init failed: %s", e)
            return False

    # ── 用户 ID 查询 ──────────────────────────────────────

    def _get_user_id(self, username: str) -> Optional[str]:
        if username in self._user_cache:
            return self._user_cache[username]
        try:
            resp = self._client.get_user(username=username)
            if resp.data:
                uid = str(resp.data.id)
                self._user_cache[username] = uid
                return uid
        except Exception as e:
            logger.error("get_user_id(%s) failed: %s", username, e)
        return None

    # ── 单账号抓取 ──────────────────────────────────────

    def _fetch_account(self, account: dict) -> int:
        username = account["username"]
        label    = account.get("label", username)
        tags     = account.get("tags", [])
        new_count = 0

        user_id = self._get_user_id(username)
        if not user_id:
            return 0

        since_id = self.db.get_last_id(self.SOURCE, username)

        try:
            kwargs = dict(
                id=user_id,
                max_results=100,
                tweet_fields=["created_at", "text", "id"],
                expansions=[],
                exclude=["retweets", "replies"],
            )
            if since_id:
                kwargs["since_id"] = since_id

            resp = self._client.get_users_tweets(**kwargs)
            if not resp.data:
                return 0

            tweets = resp.data
            newest_id = str(tweets[0].id)

            for tweet in tweets:
                text = tweet.text
                if not self.analyzer.is_investment_related(text):
                    continue

                analysis = self.analyzer.analyze(text)
                published_at = tweet.created_at or datetime.now(timezone.utc)
                if isinstance(published_at, str):
                    published_at = datetime.fromisoformat(published_at.replace("Z", "+00:00"))

                url = f"https://x.com/{username}/status/{tweet.id}"
                saved = self.db.save_opinion(
                    source=self.SOURCE,
                    source_id=str(tweet.id),
                    author=username,
                    author_label=label,
                    content=text,
                    published_at=published_at.replace(tzinfo=None),
                    url=url,
                    tags=tags,
                    analysis=analysis,
                )
                if saved:
                    new_count += 1
                    logger.info(
                        "[X] @%s | %s | %s",
                        username,
                        analysis.get("sentiment", "?"),
                        text[:80].replace("\n", " "),
                    )

            self.db.update_fetch_state(self.SOURCE, username, newest_id)

        except Exception as e:
            logger.error("fetch_account(%s) error: %s", username, e)
            self.db.increment_error_count(self.SOURCE, username)

        return new_count

    # ── 主循环 ──────────────────────────────────────────

    async def run(self):
        if not self._init_client():
            logger.info("X tracker not started (no valid credentials)")
            return

        self._running = True
        logger.info("X tracker started, tracking %d accounts", len(self.accounts))

        while self._running:
            total_new = 0
            for account in self.accounts:
                try:
                    n = self._fetch_account(account)
                    total_new += n
                except Exception as e:
                    logger.error("Unexpected error for @%s: %s", account.get("username"), e)
                await asyncio.sleep(1)  # 相邻账号请求之间稍作等待

            if total_new:
                logger.info("X: fetched %d new opinions this round", total_new)

            await asyncio.sleep(self.poll_interval)

    def stop(self):
        self._running = False
