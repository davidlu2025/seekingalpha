"""
web/app.py — FastAPI 应用（v4：增加 Telegram 启动控制）
"""

import asyncio
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Query, BackgroundTasks, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

logger = logging.getLogger(__name__)


# ── WebSocket 连接管理 ─────────────────────────────────

class ConnectionManager:
    def __init__(self):
        self.active: list[WebSocket] = []

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self.active.append(ws)

    def disconnect(self, ws: WebSocket):
        if ws in self.active:
            self.active.remove(ws)

    async def broadcast(self, data: dict):
        if not self.active:
            return
        msg  = json.dumps(data, ensure_ascii=False, default=str)
        dead = []
        for ws in self.active:
            try:
                await ws.send_text(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)


manager = ConnectionManager()


# ── 请求体模型 ────────────────────────────────────────

class AISettingsBody(BaseModel):
    provider:  str
    model:     str
    api_key:   str = ""
    enabled:   bool = True

class TwitterKeyBody(BaseModel):
    bearer_token: str

class TwitterAccountBody(BaseModel):
    username: str
    label:    str = ""
    tags:     list[str] = []

class TelegramCredsBody(BaseModel):
    api_id:       Optional[int] = None
    api_hash:     str = ""
    phone_number: str = ""

class TelegramChannelBody(BaseModel):
    username:     str
    label:        str = ""
    filter_users: list[str] = []
    tags:         list[str] = []

class ChannelFilterBody(BaseModel):
    filter_users: list[str]

class VerifyCodeBody(BaseModel):
    code: str

class Verify2FABody(BaseModel):
    password: str

class FetchRangeBody(BaseModel):
    channel:      str
    date_from:    str            # "YYYY-MM-DD"
    date_to:      str            # "YYYY-MM-DD"
    filter_users: list[str] = [] # 空列表 = 不过滤，追踪所有人


# ── Telegram 追踪控制器 ───────────────────────────────

class TelegramController:
    """Telegram 启动/停止/认证状态机（stopped→connecting→waiting_code→running）"""

    def __init__(self):
        self.status    = "stopped"   # stopped|connecting|waiting_code|waiting_2fa|running|error
        self.error_msg = ""
        self._client   = None
        self._task     = None
        self._phone    = ""
        self._phone_hash = None
        self.tracker   = None        # TelegramTracker 实例，running 时存在
        self.fetch_status = {"running": False, "count": 0, "total_scanned": 0, "error": ""}

    def get_status(self) -> dict:
        return {"status": self.status, "error": self.error_msg}

    async def start(self, config: dict, analyzer, db) -> dict:
        if self.status in ("connecting", "waiting_code", "waiting_2fa", "running"):
            return {"ok": False, "error": f"当前状态：{self.status}，请先停止"}

        cfg      = config.get("telegram", {})
        api_id   = cfg.get("api_id", 0)
        api_hash = cfg.get("api_hash", "")
        self._phone = str(cfg.get("phone_number", ""))
        session  = cfg.get("session_name", "investment_tracker")

        if not api_id or not api_hash or str(api_hash).startswith("YOUR_"):
            return {"ok": False, "error": "请先在设置中填写 API ID 和 API Hash"}
        if not self._phone or self._phone.startswith("+1234567890"):
            return {"ok": False, "error": "请先在设置中填写正确的手机号"}

        try:
            from telethon import TelegramClient
            self.status    = "connecting"
            self.error_msg = ""
            session_path   = str(Path(__file__).parent.parent / session)
            self._client   = TelegramClient(session_path, int(api_id), api_hash)
            await self._client.connect()

            if await self._client.is_user_authorized():
                await self._begin_tracking(config, analyzer, db)
                return {"ok": True, "status": "running"}

            # 需要发送登录验证码
            sent = await self._client.send_code_request(self._phone)
            self._phone_hash = sent.phone_code_hash
            self.status = "waiting_code"
            return {"ok": True, "status": "waiting_code"}

        except Exception as e:
            self.status    = "error"
            self.error_msg = str(e)
            if self._client:
                try: await self._client.disconnect()
                except: pass
                self._client = None
            return {"ok": False, "error": str(e)}

    async def verify_code(self, code: str, config: dict, analyzer, db) -> dict:
        if self.status != "waiting_code":
            return {"ok": False, "error": "当前不在等待验证码状态"}
        try:
            from telethon.errors import SessionPasswordNeededError
            await self._client.sign_in(self._phone, code,
                                       phone_code_hash=self._phone_hash)
            await self._begin_tracking(config, analyzer, db)
            return {"ok": True, "status": "running"}
        except SessionPasswordNeededError:
            self.status = "waiting_2fa"
            return {"ok": True, "status": "waiting_2fa"}
        except Exception as e:
            self.status    = "error"
            self.error_msg = str(e)
            return {"ok": False, "error": str(e)}

    async def verify_2fa(self, password: str, config: dict, analyzer, db) -> dict:
        if self.status != "waiting_2fa":
            return {"ok": False, "error": "当前不在等待两步验证状态"}
        try:
            await self._client.sign_in(password=password)
            await self._begin_tracking(config, analyzer, db)
            return {"ok": True, "status": "running"}
        except Exception as e:
            self.status    = "error"
            self.error_msg = str(e)
            return {"ok": False, "error": str(e)}

    async def _begin_tracking(self, config: dict, analyzer, db):
        from tracker.telegram_tracker import TelegramTracker
        # 加载对话列表，让 Telethon 缓存所有群组/频道实体
        # 这样数字 ID（如 -2196089645）才能被 get_entity 正确解析
        logger.info("[TG] Loading dialogs to populate entity cache…")
        try:
            await self._client.get_dialogs(limit=200)
            logger.info("[TG] Entity cache populated.")
        except Exception as e:
            logger.warning("[TG] get_dialogs warning (non-fatal): %s", e)
        self.tracker = TelegramTracker(config, analyzer, db)
        self.status  = "running"
        self._task   = asyncio.create_task(self._run_loop(config, analyzer, db))

    async def _run_loop(self, config, analyzer, db):
        try:
            await self.tracker.run_with_client(self._client)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error("TelegramController tracker error: %s", e)
            self.error_msg = str(e)
        finally:
            if self.status == "running":
                self.status = "stopped"
            self.tracker = None

    async def _resolve_entity(self, channel: str):
        """
        将频道用户名或数字 ID 解析为 Telethon entity。
        对于基础群组（URL 形如 #-2196089645，不带 -100 前缀），
        直接构造 InputPeerChat，无需 access_hash 也无需缓存。
        """
        from telethon.tl.types import InputPeerChat, InputPeerChannel

        ch = str(channel).strip()

        if ch.lstrip("-").isdigit():
            raw_id = int(ch)
            pos_id = abs(raw_id)

            # ── 基础群组（Basic Group）：负数，不带 -100 前缀 ──
            # URL 示例：https://web.telegram.org/k/#-2196089645
            # InputPeerChat 不需要 access_hash，直接可用
            if raw_id < 0 and pos_id < 2_000_000_000:
                logger.info("[TG] Basic group detected, using InputPeerChat(%d)", pos_id)
                return InputPeerChat(chat_id=pos_id)

            # ── 超级群组 / 频道（Supergroup/Channel）：需要 access_hash ──
            # 先尝试缓存，再遍历对话
            try:
                return await self._client.get_entity(raw_id)
            except (ValueError, KeyError):
                pass

            logger.info("[TG] Cache miss for %s, scanning dialogs…", ch)
            async for dialog in self._client.iter_dialogs():
                if abs(dialog.id) == pos_id:
                    logger.info("[TG] Found in dialogs: %s", dialog.entity)
                    return dialog.entity

            raise ValueError(f"找不到群组/频道 {channel}（已扫描对话列表，未找到匹配项）")

        # ── 用户名（如 WallStreetBets）──
        return await self._client.get_entity(ch)

    def get_fetch_status(self) -> dict:
        return dict(self.fetch_status)

    async def fetch_date_range(self, channel: str, date_from_str: str, date_to_str: str,
                               config: dict, analyzer, db,
                               filter_users: list = None) -> dict:
        """在 [date_from, date_to] 区间内抓取指定频道的消息（需要 client 已连接）"""
        from datetime import timezone, timedelta, date as _date

        if filter_users is None:
            filter_users = []

        # 二次保障（API 入口已预检，此处防御性检查）
        if not self._client:
            self.fetch_status = {"running": False, "count": 0,
                                 "total_scanned": 0, "error": "Telegram 未连接"}
            return {"ok": False, "error": "Telegram 未连接"}

        # 解析日期字符串为 UTC datetime
        try:
            d_from = datetime.strptime(date_from_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            d_to   = datetime.strptime(date_to_str,   "%Y-%m-%d").replace(
                         hour=23, minute=59, second=59, tzinfo=timezone.utc)
        except ValueError as e:
            self.fetch_status = {"running": False, "count": 0,
                                 "total_scanned": 0, "error": f"日期格式错误：{e}"}
            return {"ok": False, "error": f"日期格式错误：{e}"}

        # 用于存储和查重的用户标签（逗号分隔字符串）
        filter_user_str = ",".join(filter_users) if filter_users else ""

        # 查重提示（不阻止，让用户决定是否继续，此处直接继续）
        overlap = db.has_fetch_overlap("telegram", channel, date_from_str, date_to_str, filter_user_str)

        cfg      = config.get("telegram", {})
        channels = cfg.get("channels", [])
        ch_cfg   = next((c for c in channels if c["username"] == channel),
                        {"username": channel, "label": channel, "tags": []})
        label    = ch_cfg.get("label", channel)
        tags     = ch_cfg.get("tags", [])

        # 构造临时 tracker（用于 filter + process）
        from tracker.telegram_tracker import TelegramTracker
        tmp_tracker = TelegramTracker(config, analyzer, db)
        tmp_tracker._client = self._client

        self.fetch_status = {"running": True, "count": 0, "total_scanned": 0,
                             "channel": channel, "date_from": date_from_str,
                             "date_to": date_to_str, "error": ""}
        count = 0
        scanned = 0

        # 将 filter_users 转为小写集合（精确匹配，与实时追踪逻辑一致）
        fu_set = {u.lower() for u in filter_users} if filter_users else set()

        try:
            entity = await self._resolve_entity(channel)
            logger.info("[TG fetch] channel=%s entity=%s date=[%s, %s] filter_users=%s",
                        channel, entity, date_from_str, date_to_str, filter_users)

            # 从 d_to 往前迭代，遇到 d_from 之前的消息就停止
            async for msg in self._client.iter_messages(
                entity, offset_date=d_to + timedelta(seconds=1), reverse=False
            ):
                if msg.date < d_from:
                    logger.info("[TG fetch] reached boundary msg.date=%s < d_from=%s, stop", msg.date, d_from)
                    break
                scanned += 1
                self.fetch_status["total_scanned"] = scanned

                if not msg.text:
                    continue

                # 用户过滤：检查消息发送者，与 telegram_tracker._passes_user_filter 逻辑一致
                # 精确匹配（username 或 full_name 必须完整出现在过滤集合中）
                # 不检查消息文本，只看是谁发的消息
                sender_name = None
                if fu_set:
                    try:
                        sender = await msg.get_sender()
                        if sender:
                            # 匹配用户名（精确，小写）
                            uname = (getattr(sender, "username", "") or "").lower()
                            # 匹配显示名（first_name + last_name，精确，小写）
                            fname = " ".join(filter(None, [
                                getattr(sender, "first_name", "") or "",
                                getattr(sender, "last_name",  "") or "",
                            ])).lower()
                            # 匹配数字 user_id
                            uid = str(sender.id)
                            # 三选一：用户名、全名、ID 任一精确匹配即通过
                            matched = (
                                (uname and uname in fu_set) or
                                (fname and fname in fu_set) or
                                uid in fu_set
                            )
                            if not matched:
                                continue
                            # 记录发送者姓名，供后续写入 author_label
                            sender_name = " ".join(filter(None, [
                                getattr(sender, "first_name", "") or "",
                                getattr(sender, "last_name",  "") or "",
                            ])) or getattr(sender, "username", None)
                        else:
                            # 发送者信息不可用时跳过（过滤模式下保守处理）
                            continue
                    except Exception:
                        continue
                else:
                    # 未过滤用户时，独立获取 sender_name
                    try:
                        sender = await msg.get_sender()
                        if sender:
                            sender_name = " ".join(filter(None, [
                                getattr(sender, "first_name", "") or "",
                                getattr(sender, "last_name",  "") or "",
                            ])) or getattr(sender, "username", None)
                    except Exception:
                        pass

                ts = msg.date.replace(tzinfo=None)

                saved = tmp_tracker._process_message(
                    msg.id, msg.text, channel, label, tags, ts, sender_name
                )
                if saved:
                    count += 1
                    self.fetch_status["count"] = count

            # 记录本次抓取到历史
            db.save_fetch_history("telegram", channel, date_from_str, date_to_str,
                                  count, filter_user_str)
            self.fetch_status = {"running": False, "count": count,
                                 "total_scanned": scanned, "error": "",
                                 "overlap": overlap}
            return {"ok": True, "count": count, "scanned": scanned, "overlap": overlap}

        except Exception as e:
            logger.error("fetch_date_range error: %s", e, exc_info=True)
            self.fetch_status = {"running": False, "count": count,
                                 "total_scanned": scanned, "error": str(e)}
            return {"ok": False, "error": str(e)}

    async def stop(self) -> dict:
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(self._task), timeout=3)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
        if self._client:
            try: await self._client.disconnect()
            except: pass
            self._client = None
        self.status    = "stopped"
        self.error_msg = ""
        self.tracker   = None
        self._task     = None
        return {"ok": True}

    def reload_config(self, config: dict):
        if self.tracker:
            self.tracker.reload_config(config)


# ── 工具函数 ──────────────────────────────────────────

def _deser(rows, fields=("tags","assets","reasoning","key_catalysts","risk_factors","sector_focus")):
    for r in rows:
        for f in fields:
            v = r.get(f)
            if isinstance(v, str):
                try:    r[f] = json.loads(v)
                except: r[f] = []
    return rows


# ── App 工厂 ──────────────────────────────────────────

def create_app(db, config: dict,
               deep_analyzer=None, stock_tracker=None,
               settings_manager=None, tracker_registry: dict = None,
               analyzer=None, tg_controller=None, broadcast_db=None) -> "FastAPI":
    """
    tracker_registry : {"x": XTracker}  用于在 UI 修改配置后热更新 tracker
    tg_controller    : TelegramController 实例（不传则内部新建）
    analyzer         : InvestmentAnalyzer 实例（供 Telegram 追踪使用）
    broadcast_db     : BroadcastDB 包装（优先使用，保证实时推送）
    """
    from web.settings_manager import SettingsManager, PROVIDERS
    sm = settings_manager or SettingsManager()
    _analyzer    = analyzer          # InvestmentAnalyzer
    _db          = broadcast_db or db  # 优先 broadcast_db
    tg_ctrl      = tg_controller or TelegramController()

    app = FastAPI(title="Investment Opinion Tracker", version="3.0")
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

    static_dir = Path(__file__).parent / "static"
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    # ════════════════════════════════════════════════════
    # 页面
    # ════════════════════════════════════════════════════

    @app.get("/")
    async def index():
        return FileResponse(str(static_dir / "index.html"))

    # ════════════════════════════════════════════════════
    # 数据 API
    # ════════════════════════════════════════════════════

    @app.get("/api/stats")
    async def get_stats(hours: int = Query(24)):
        return db.get_stats(hours=hours)

    @app.get("/api/opinions")
    async def get_opinions(
        hours:         int           = Query(24),
        limit:         int           = Query(30, le=100),
        offset:        int           = Query(0),
        source:        Optional[str] = Query(None),
        sentiment:     Optional[str] = Query(None),
        author:        Optional[str] = Query(None),
        keyword:       Optional[str] = Query(None),
        with_analysis: bool          = Query(True),
    ):
        if keyword:
            rows = db.search(keyword, limit=limit+offset)
        elif author:
            rows = db.get_by_author(author, limit=limit+offset)
        elif with_analysis:
            rows = db.get_opinions_with_analysis(hours=hours, limit=limit+offset)
        else:
            rows = db.get_recent(hours=hours, limit=limit+offset, source=source, sentiment=sentiment)
        if source:    rows = [r for r in rows if r.get("source")==source]
        if sentiment: rows = [r for r in rows if r.get("sentiment")==sentiment]
        _deser(rows)
        return {"total": len(rows), "items": rows[offset:offset+limit]}

    @app.get("/api/opinions/{opinion_id}/analysis")
    async def get_opinion_analysis(opinion_id: int, background_tasks: BackgroundTasks):
        da = db.get_deep_analysis(opinion_id)
        if da:
            return da
        if deep_analyzer and deep_analyzer.enabled:
            background_tasks.add_task(deep_analyzer.analyze_opinion, opinion_id)
            return {"status": "analyzing"}
        return {"status": "disabled"}

    @app.get("/api/authors")
    async def get_authors(hours: int = Query(168)):
        return db.get_stats(hours=hours).get("top_authors", [])

    @app.get("/api/authors/{author}/profile")
    async def get_author_profile(author: str, background_tasks: BackgroundTasks):
        p = db.get_author_profile(author)
        if p:
            return p
        if deep_analyzer and deep_analyzer.enabled:
            background_tasks.add_task(deep_analyzer.update_author_profile, author)
            return {"status": "generating"}
        return {"status": "no_data"}

    @app.get("/api/authors/all/profiles")
    async def get_all_profiles():
        return db.get_all_author_profiles()

    @app.get("/api/stocks/summary")
    async def get_stocks_summary(hours: int = Query(168)):
        return db.get_stock_summary(hours=hours)

    @app.get("/api/stocks/mentions")
    async def get_stock_mentions(hours: int = Query(168)):
        return db.get_tracked_stocks(hours=hours)

    @app.get("/api/stocks/{ticker}/price")
    async def get_stock_price(ticker: str):
        if not stock_tracker:
            return {"error": "unavailable"}
        price = stock_tracker.get_price(ticker)
        info  = stock_tracker.get_ticker_info(ticker)
        return {"ticker": ticker.upper(), "price": price, **info}

    @app.get("/api/stocks/{ticker}/history")
    async def get_stock_history(ticker: str, period: str = Query("1mo")):
        if not stock_tracker:
            return {"error": "unavailable"}
        return stock_tracker.get_price_history(ticker, period=period) or {"error": "no data"}

    @app.get("/api/recommendations/latest")
    async def get_recommendation():
        rec = db.get_latest_recommendation()
        return rec if rec else {"status": "no_data"}

    @app.post("/api/recommendations/generate")
    async def generate_recommendation(hours: int = Query(24), background_tasks: BackgroundTasks = None):
        if not deep_analyzer or not deep_analyzer.enabled:
            return {"status": "disabled"}
        background_tasks.add_task(deep_analyzer.generate_recommendations, hours)
        return {"status": "generating"}

    # ════════════════════════════════════════════════════
    # Settings API
    # ════════════════════════════════════════════════════

    @app.get("/api/settings")
    async def get_settings():
        return sm.get_public()

    # ── AI 模型 ──────────────────────────────────────────

    @app.post("/api/settings/ai")
    async def update_ai_settings(body: AISettingsBody):
        sm.update_ai(body.provider, body.model, body.api_key, body.enabled)
        # 热重载分析引擎
        if deep_analyzer:
            new_cfg = sm.load()
            deep_analyzer.reload(new_cfg)
        return {"ok": True, "provider": body.provider, "model": body.model,
                "enabled": deep_analyzer.enabled if deep_analyzer else False}

    @app.post("/api/settings/ai/test")
    async def test_api_key(body: AISettingsBody):
        """测试 API Key 是否有效（发送一条极短的测试消息）"""
        from tracker.deep_analyzer import LLMClient
        client = LLMClient(body.provider, body.model, body.api_key)
        if not client.available():
            return {"ok": False, "error": "无法初始化客户端，请检查 API Key 和依赖包"}
        resp = client.call("Say 'OK' in one word.", max_tokens=10)
        if resp and len(resp.strip()) > 0:
            return {"ok": True, "response": resp.strip()[:20]}
        return {"ok": False, "error": "未收到有效响应，请检查 API Key 是否正确"}

    # ── Twitter ──────────────────────────────────────────

    @app.post("/api/settings/twitter/key")
    async def update_twitter_key(body: TwitterKeyBody):
        sm.update_twitter_key(body.bearer_token)
        return {"ok": True}

    @app.post("/api/settings/twitter/accounts")
    async def add_twitter_account(body: TwitterAccountBody):
        ok = sm.add_twitter_account(body.username, body.label, body.tags)
        if not ok:
            raise HTTPException(400, f"账号 @{body.username} 已存在")
        # 热更新 tracker
        if tracker_registry and "x" in tracker_registry:
            new_cfg = sm.load()
            tracker_registry["x"].accounts = new_cfg.get("twitter", {}).get("accounts", [])
        return {"ok": True}

    @app.delete("/api/settings/twitter/accounts/{username}")
    async def remove_twitter_account(username: str):
        sm.remove_twitter_account(username)
        if tracker_registry and "x" in tracker_registry:
            new_cfg = sm.load()
            tracker_registry["x"].accounts = new_cfg.get("twitter", {}).get("accounts", [])
        return {"ok": True}

    # ── Telegram ─────────────────────────────────────────

    @app.post("/api/settings/telegram/credentials")
    async def update_telegram_creds(body: TelegramCredsBody):
        sm.update_telegram_credentials(body.api_id, body.api_hash, body.phone_number)
        return {"ok": True}

    @app.post("/api/settings/telegram/channels")
    async def add_telegram_channel(body: TelegramChannelBody):
        ok = sm.add_telegram_channel(
            body.username, body.label, body.filter_users, body.tags
        )
        if not ok:
            raise HTTPException(400, f"频道 {body.username} 已存在")
        # 热更新 tracker（重新加载用户过滤器）
        if tracker_registry and "tg" in tracker_registry:
            new_cfg = sm.load()
            tracker_registry["tg"].reload_config(new_cfg)
        return {"ok": True}

    @app.delete("/api/settings/telegram/channels/{username}")
    async def remove_telegram_channel(username: str):
        sm.remove_telegram_channel(username)
        if tracker_registry and "tg" in tracker_registry:
            new_cfg = sm.load()
            tracker_registry["tg"].reload_config(new_cfg)
        return {"ok": True}

    @app.patch("/api/settings/telegram/channels/{username}/filter")
    async def update_channel_filter(username: str, body: ChannelFilterBody):
        sm.update_channel_filter_users(username, body.filter_users)
        new_cfg = sm.load()
        tg_ctrl.reload_config(new_cfg)
        if tracker_registry and "tg" in tracker_registry:
            tracker_registry["tg"].reload_config(new_cfg)
        return {"ok": True}

    # ════════════════════════════════════════════════════
    # Telegram 追踪控制
    # ════════════════════════════════════════════════════

    @app.get("/api/telegram/status")
    async def tg_status_api():
        return tg_ctrl.get_status()

    @app.post("/api/telegram/start")
    async def tg_start_api():
        cfg = sm.load()
        result = await tg_ctrl.start(cfg, _analyzer, _db)
        return result

    @app.post("/api/telegram/verify")
    async def tg_verify_api(body: VerifyCodeBody):
        try:
            cfg = sm.load()
            result = await tg_ctrl.verify_code(body.code, cfg, _analyzer, _db)
            if result.get("status") == "running" and tg_ctrl.tracker:
                if tracker_registry is not None:
                    tracker_registry["tg"] = tg_ctrl.tracker
            return result
        except Exception as e:
            logger.error("tg_verify error: %s", e, exc_info=True)
            return {"ok": False, "error": str(e)}

    @app.post("/api/telegram/verify_2fa")
    async def tg_verify_2fa_api(body: Verify2FABody):
        try:
            cfg = sm.load()
            result = await tg_ctrl.verify_2fa(body.password, cfg, _analyzer, _db)
            if result.get("status") == "running" and tg_ctrl.tracker:
                if tracker_registry is not None:
                    tracker_registry["tg"] = tg_ctrl.tracker
            return result
        except Exception as e:
            logger.error("tg_verify_2fa error: %s", e, exc_info=True)
            return {"ok": False, "error": str(e)}

    @app.post("/api/telegram/stop")
    async def tg_stop_api():
        result = await tg_ctrl.stop()
        if tracker_registry is not None:
            tracker_registry.pop("tg", None)
        return result

    @app.post("/api/telegram/fetch_range")
    async def tg_fetch_range_api(body: "FetchRangeBody", background_tasks: BackgroundTasks):
        # 预检查：客户端必须已连接
        if not tg_ctrl._client:
            return {"ok": False, "error": "Telegram 未连接，请先点击「▶ 启动追踪」并完成登录"}
        if tg_ctrl.status != "running":
            return {"ok": False, "error": f"Telegram 当前状态为「{tg_ctrl.status}」，需要处于运行中才能获取历史消息"}
        if tg_ctrl.fetch_status.get("running"):
            return {"ok": False, "error": "已有抓取任务进行中，请等待完成"}
        if not body.channel:
            return {"ok": False, "error": "请选择要搜索的频道"}

        # 先标记运行中（避免轮询看到初始 0 就误判为完成）
        tg_ctrl.fetch_status = {
            "running": True, "count": 0, "total_scanned": 0,
            "channel": body.channel, "date_from": body.date_from,
            "date_to": body.date_to, "error": "",
        }
        cfg = sm.load()
        background_tasks.add_task(
            tg_ctrl.fetch_date_range,
            body.channel, body.date_from, body.date_to,
            cfg, _analyzer, _db, body.filter_users,
        )
        return {"ok": True, "status": "fetching"}

    @app.get("/api/telegram/fetch_status")
    async def tg_fetch_status_api():
        return tg_ctrl.get_fetch_status()

    @app.delete("/api/data/clear")
    async def clear_data_api():
        """清空所有观点数据及抓取历史记录（保留配置和追踪状态）"""
        if tg_ctrl.fetch_status.get("running"):
            return {"ok": False, "error": "历史抓取任务正在进行中，请等待完成后再清空"}
        try:
            counts = db.clear_opinions()
            return {"ok": True, "deleted": counts}
        except Exception as e:
            logger.error("clear_data_api error: %s", e, exc_info=True)
            return {"ok": False, "error": str(e)}

    @app.get("/api/telegram/fetch_history")
    async def tg_fetch_history_api(channel: Optional[str] = Query(None)):
        return db.get_fetch_history("telegram", channel)

    @app.get("/api/telegram/fetch_overlap")
    async def tg_fetch_overlap_api(
        channel:     str           = Query(...),
        date_from:   str           = Query(...),
        date_to:     str           = Query(...),
        filter_user: str           = Query(""),
    ):
        return db.has_fetch_overlap("telegram", channel, date_from, date_to, filter_user)

    # ════════════════════════════════════════════════════
    # WebSocket
    # ════════════════════════════════════════════════════

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        await manager.connect(ws)
        initial = db.get_opinions_with_analysis(hours=24, limit=20)
        _deser(initial)
        await ws.send_text(json.dumps({"type":"init","items":initial}, default=str))
        try:
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            manager.disconnect(ws)

    return app
