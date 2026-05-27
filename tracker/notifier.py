"""
notifier.py — 通知模块
支持：控制台彩色打印 / JSONL 文件 / Telegram Bot 推送 / 桌面通知
"""

import json
import logging
import asyncio
from datetime import datetime
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# ANSI 颜色（Windows 10+ 及 macOS/Linux 均支持）
RESET  = "\033[0m"
BOLD   = "\033[1m"
GREEN  = "\033[92m"
RED    = "\033[91m"
YELLOW = "\033[93m"
CYAN   = "\033[96m"
GRAY   = "\033[90m"
WHITE  = "\033[97m"

SENTIMENT_COLOR = {
    "看多": GREEN,
    "看空": RED,
    "中性": YELLOW,
}

SOURCE_COLOR = {
    "twitter":  CYAN,
    "telegram": f"\033[94m",  # blue
}


class Notifier:
    def __init__(self, config: dict):
        notif_cfg = config.get("notifications", {})
        self.console     = notif_cfg.get("console", True)
        self.save_file   = notif_cfg.get("save_to_file", True)
        self.output_file = notif_cfg.get("output_file", "opinions.jsonl")
        self.desktop     = notif_cfg.get("desktop", False)
        tg_bot_cfg       = notif_cfg.get("telegram_bot", {})
        self.tg_bot_enabled = tg_bot_cfg.get("enabled", False)
        self.tg_bot_token   = tg_bot_cfg.get("bot_token", "")
        self.tg_chat_id     = tg_bot_cfg.get("chat_id", "")
        self._tg_session: Optional[object] = None

    # ── 主推送方法 ────────────────────────────────────

    def notify(self, opinion: dict):
        if self.console:
            self._print_console(opinion)
        if self.save_file:
            self._write_file(opinion)
        if self.desktop:
            self._desktop_notify(opinion)
        if self.tg_bot_enabled:
            asyncio.create_task(self._tg_bot_push(opinion))

    # ── 控制台彩色输出 ─────────────────────────────────

    def _print_console(self, op: dict):
        src   = op.get("source", "")
        sc    = SOURCE_COLOR.get(src, WHITE)
        sent  = op.get("sentiment") or "?"
        scc   = SENTIMENT_COLOR.get(sent, WHITE)
        author = op.get("author_label") or op.get("author", "?")
        ts_raw = op.get("published_at", "")
        try:
            ts = datetime.fromisoformat(str(ts_raw)).strftime("%m-%d %H:%M")
        except Exception:
            ts = str(ts_raw)[:16]
        text   = (op.get("content") or "")[:200].replace("\n", " ")
        assets = op.get("assets") or []
        if isinstance(assets, str):
            try:
                assets = json.loads(assets)
            except Exception:
                assets = []
        url    = op.get("url", "")

        asset_str = ("  " + BOLD + " ".join(f"${a}" for a in assets) + RESET) if assets else ""

        print(
            f"\n{sc}[{src.upper()}]{RESET} "
            f"{GRAY}{ts}{RESET} "
            f"{BOLD}{author}{RESET}"
            f"{asset_str}\n"
            f"  {scc}{BOLD}{sent}{RESET}  {text}\n"
            f"  {GRAY}{url}{RESET}"
        )

    # ── JSONL 文件写入 ─────────────────────────────────

    def _write_file(self, op: dict):
        try:
            line = json.dumps(op, ensure_ascii=False, default=str)
            with open(self.output_file, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception as e:
            logger.error("File write error: %s", e)

    # ── 桌面通知 ──────────────────────────────────────

    def _desktop_notify(self, op: dict):
        try:
            from plyer import notification
            author = op.get("author_label") or op.get("author", "?")
            sent   = op.get("sentiment") or ""
            text   = (op.get("content") or "")[:100]
            notification.notify(
                title=f"[{op.get('source','').upper()}] {author} {sent}",
                message=text,
                app_name="Investment Tracker",
                timeout=8,
            )
        except Exception as e:
            logger.debug("Desktop notify error: %s", e)

    # ── Telegram Bot 推送 ─────────────────────────────

    async def _tg_bot_push(self, op: dict):
        try:
            import httpx
            author = op.get("author_label") or op.get("author", "?")
            sent   = op.get("sentiment") or "?"
            src    = op.get("source", "").upper()
            text   = (op.get("content") or "")[:300]
            url    = op.get("url", "")
            assets = op.get("assets") or []
            if isinstance(assets, str):
                try:
                    assets = json.loads(assets)
                except Exception:
                    assets = []

            emoji = {"看多": "🟢", "看空": "🔴", "中性": "🟡"}.get(sent, "⚪")
            asset_str = " ".join(f"#{a}" for a in assets)
            msg = (
                f"{emoji} *{src} · {author}*\n"
                f"情感：{sent}  {asset_str}\n\n"
                f"{text}\n"
                f"[查看原文]({url})" if url else ""
            )

            async with httpx.AsyncClient() as client:
                await client.post(
                    f"https://api.telegram.org/bot{self.tg_bot_token}/sendMessage",
                    json={
                        "chat_id": self.tg_chat_id,
                        "text": msg,
                        "parse_mode": "Markdown",
                        "disable_web_page_preview": True,
                    },
                    timeout=10,
                )
        except Exception as e:
            logger.error("TG bot push error: %s", e)
