"""
telegram_tracker.py — Telegram 频道/群组追踪器（升级版）

新增：
  - filter_users：在群组/频道中只追踪特定发言人
  - 热重载：tracker 运行期间也能响应新增频道配置
"""

import asyncio
import logging
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger(__name__)

try:
    from telethon import TelegramClient, events
    from telethon.tl.types import Message, PeerUser, User
    TELETHON_OK = True
except ImportError:
    TELETHON_OK = False
    logger.warning("telethon not installed. Telegram tracking disabled.")


class TelegramTracker:
    SOURCE = "telegram"

    def __init__(self, config: dict, analyzer, db):
        self.cfg       = config.get("telegram", {})
        self.analyzer  = analyzer
        self.db        = db
        self.channels  = self.cfg.get("channels", [])
        self.live_mode = self.cfg.get("live_mode", True)
        self._client: Optional["TelegramClient"] = None
        self._running  = False
        # username -> set of normalized usernames/ids to watch (empty = all)
        self._user_filters: dict[str, set] = {}
        self._build_user_filters()

    # ── 用户过滤缓存 ──────────────────────────────────────

    def _build_user_filters(self):
        self._user_filters = {}
        for ch in self.channels:
            fu = ch.get("filter_users") or []
            if fu:
                # 统一小写，去掉 @
                self._user_filters[ch["username"]] = {
                    u.lstrip("@").lower() for u in fu
                }

    def reload_config(self, config: dict):
        """Web UI 修改配置后热重载（不重启 client）"""
        self.cfg      = config.get("telegram", {})
        self.channels = self.cfg.get("channels", [])
        self._build_user_filters()
        logger.info("TelegramTracker config reloaded (%d channels)", len(self.channels))

    # ── 初始化客户端 ──────────────────────────────────────

    def _make_client(self) -> Optional["TelegramClient"]:
        api_id   = self.cfg.get("api_id", 0)
        api_hash = self.cfg.get("api_hash", "")
        session  = self.cfg.get("session_name", "investment_tracker")

        if not api_id or not api_hash or str(api_hash).startswith("YOUR_"):
            logger.warning("Telegram api_id/api_hash not configured — skipping")
            return None

        return TelegramClient(session, int(api_id), api_hash)

    # ── 用户过滤检查 ──────────────────────────────────────

    async def _passes_user_filter(self, channel_username: str, msg) -> bool:
        """返回 True 表示消息应该被处理"""
        filters = self._user_filters.get(channel_username)
        if not filters:
            return True   # 没有过滤规则 = 追踪所有人

        try:
            sender = await msg.get_sender()
            if sender is None:
                return False
            # 匹配 username
            if hasattr(sender, "username") and sender.username:
                if sender.username.lower() in filters:
                    return True
            # 匹配显示名（first_name + last_name）
            full_name = " ".join(filter(None, [
                getattr(sender, "first_name", "") or "",
                getattr(sender, "last_name",  "") or "",
            ])).lower()
            if full_name and full_name in filters:
                return True
            # 匹配 user_id（字符串）
            if str(sender.id) in filters:
                return True
        except Exception as e:
            logger.debug("user filter check failed: %s", e)

        return False

    # ── 消息处理 ──────────────────────────────────────────

    def _process_message(self, msg_id, text, channel_username,
                          channel_label, tags, timestamp, sender_name=None) -> bool:
        if not text or not self.analyzer.is_investment_related(text):
            return False

        analysis = self.analyzer.analyze(text)

        # 如果知道发送者，在 author 字段中体现
        author       = channel_username
        author_label = channel_label
        if sender_name:
            author_label = f"{channel_label} / {sender_name}"

        url = (
            f"https://t.me/{channel_username}/{msg_id}"
            if not channel_username.startswith("joinchat") else ""
        )
        saved = self.db.save_opinion(
            source=self.SOURCE,
            source_id=f"{channel_username}_{msg_id}",
            author=author,
            author_label=author_label,
            content=text,
            published_at=timestamp,
            url=url,
            tags=tags,
            analysis=analysis,
        )
        if saved:
            logger.info("[TG] %s | %s | %s",
                        author_label,
                        analysis.get("sentiment","?"),
                        text[:80].replace("\n"," "))
        return saved

    # ── 历史拉取 ──────────────────────────────────────────

    async def _fetch_channel_history(self, channel_cfg: dict):
        username = channel_cfg["username"]
        label    = channel_cfg.get("label", username)
        tags     = channel_cfg.get("tags", [])
        new_cnt  = 0

        try:
            entity   = await self._client.get_entity(username)
            min_id   = int(self.db.get_last_id(self.SOURCE, username) or 0)
            messages = await self._client.get_messages(entity, limit=200, min_id=min_id)
            if not messages:
                return

            newest_id = str(messages[0].id)
            for msg in messages:
                text = msg.text or ""
                if not text:
                    continue

                # 用户过滤
                if not await self._passes_user_filter(username, msg):
                    continue

                ts = msg.date
                if ts and ts.tzinfo:
                    ts = ts.replace(tzinfo=None)

                # 获取发送者名字
                sender_name = None
                try:
                    sender = await msg.get_sender()
                    if sender:
                        sender_name = " ".join(filter(None,[
                            getattr(sender,"first_name","") or "",
                            getattr(sender,"last_name","")  or "",
                        ])) or getattr(sender,"username",None)
                except Exception:
                    pass

                saved = self._process_message(
                    msg.id, text, username, label, tags,
                    ts or datetime.utcnow(), sender_name,
                )
                if saved:
                    new_cnt += 1

            self.db.update_fetch_state(self.SOURCE, username, newest_id)
            if new_cnt:
                logger.info("[TG] %s: %d new opinions fetched", label, new_cnt)

        except Exception as e:
            logger.error("fetch_history(%s) error: %s", username, e)
            self.db.increment_error_count(self.SOURCE, username)

    # ── 实时监听 ──────────────────────────────────────────

    def _register_live_handlers(self):
        channel_map = {ch["username"]: ch for ch in self.channels}

        @self._client.on(events.NewMessage())
        async def handler(event):
            try:
                msg  = event.message
                if not msg.text:
                    return

                chat     = await event.get_chat()
                username = getattr(chat, "username", None) or str(chat.id)

                if username not in channel_map:
                    chat_id_str = str(chat.id)
                    if chat_id_str not in channel_map:
                        return
                    cfg = channel_map[chat_id_str]
                else:
                    cfg = channel_map[username]

                label = cfg.get("label", username)
                tags  = cfg.get("tags", [])

                # 用户过滤
                if not await self._passes_user_filter(username, msg):
                    return

                ts = msg.date
                if ts and ts.tzinfo:
                    ts = ts.replace(tzinfo=None)

                sender_name = None
                try:
                    sender = await msg.get_sender()
                    if sender:
                        sender_name = " ".join(filter(None,[
                            getattr(sender,"first_name","") or "",
                            getattr(sender,"last_name","")  or "",
                        ])) or getattr(sender,"username",None)
                except Exception:
                    pass

                self._process_message(
                    msg.id, msg.text, username, label, tags,
                    ts or datetime.utcnow(), sender_name,
                )
                self.db.update_fetch_state(self.SOURCE, username, str(msg.id))

            except Exception as e:
                logger.error("Live handler error: %s", e)

        logger.info("Telegram live listener ready (%d channels, filters: %s)",
                    len(self.channels),
                    {k: list(v) for k, v in self._user_filters.items()})

    # ── 主入口 ────────────────────────────────────────────

    async def run(self):
        if not TELETHON_OK:
            return

        client = self._make_client()
        if not client:
            return

        self._client  = client
        self._running = True
        phone = self.cfg.get("phone_number", "")

        try:
            await client.start(phone=phone)
            logger.info("Telegram connected as %s", await client.get_me())

            if self.live_mode:
                for ch in self.channels:
                    await self._fetch_channel_history(ch)
                self._register_live_handlers()
                await client.run_until_disconnected()
            else:
                poll = self.cfg.get("poll_interval_seconds", 120)
                while self._running:
                    for ch in self.channels:
                        await self._fetch_channel_history(ch)
                        await asyncio.sleep(2)
                    await asyncio.sleep(poll)

        except Exception as e:
            logger.error("Telegram tracker error: %s", e)
        finally:
            await client.disconnect()

    async def run_with_client(self, client):
        """使用已认证的 client 开始追踪（跳过 start() 认证步骤）"""
        if not TELETHON_OK:
            raise RuntimeError("telethon not installed")
        self._client  = client
        self._running = True
        try:
            if self.live_mode:
                for ch in self.channels:
                    await self._fetch_channel_history(ch)
                self._register_live_handlers()
                await client.run_until_disconnected()
            else:
                poll = self.cfg.get("poll_interval_seconds", 120)
                while self._running:
                    for ch in self.channels:
                        await self._fetch_channel_history(ch)
                        await asyncio.sleep(2)
                    await asyncio.sleep(poll)
        except asyncio.CancelledError:
            pass
        finally:
            self._running = False

    def stop(self):
        self._running = False
        if self._client:
            asyncio.create_task(self._client.disconnect())
