"""
settings_manager.py — 配置文件读写层
支持从 Web UI 安全地读取和更新 config.yaml
"""

import copy
import logging
import re
from pathlib import Path
from typing import Any
import yaml

logger = logging.getLogger(__name__)

CONFIG_PATH = Path(__file__).parent.parent / "config.yaml"
MASK = "••••••••"

# ── 所有支持的 AI 提供商及其最新模型（截至 2026年5月） ────────────────
PROVIDERS = {

    # ── Anthropic Claude ──────────────────────────────────────────────
    # 来源: https://platform.claude.com/docs/en/about-claude/models/overview
    # Claude 3.x / 3.5 系列已于 2026年2月前全部退役
    "anthropic": {
        "name": "Claude (Anthropic)",
        "icon": "🟣",
        "key_env": "ANTHROPIC_API_KEY",
        "key_placeholder": "sk-ant-api03-...",
        "models": [
            {
                "id":   "claude-haiku-4-5-20251001",
                "name": "Claude Haiku 4.5",
                "desc": "最快最省钱，适合大批量过滤分析 | $0.8/M in",
            },
            {
                "id":   "claude-sonnet-4-6",
                "name": "Claude Sonnet 4.6  ⭐",
                "desc": "速度与智能最佳平衡，支持 Extended Thinking | $3/M in",
            },
            {
                "id":   "claude-opus-4-7",
                "name": "Claude Opus 4.7",
                "desc": "当前最强 Claude，agentic 推理大幅提升 | $15/M in",
            },
        ],
    },

    # ── OpenAI ───────────────────────────────────────────────────────
    # 来源: https://developers.openai.com/api/docs/models
    # GPT-4o / o3 / o4-mini 已成历史；2026年主线为 GPT-5 系列
    "openai": {
        "name": "OpenAI",
        "icon": "🟢",
        "key_env": "OPENAI_API_KEY",
        "key_placeholder": "sk-...",
        "models": [
            {
                "id":   "gpt-5.4-nano",
                "name": "GPT-5.4 Nano",
                "desc": "最低延迟最低成本，适合高频轻量任务",
            },
            {
                "id":   "gpt-5.4-mini",
                "name": "GPT-5.4 Mini",
                "desc": "均衡性价比，适合摘要与情感分析 ⭐",
            },
            {
                "id":   "gpt-5.4",
                "name": "GPT-5.4",
                "desc": "前沿推理+代码，集成最新 agentic 能力 | 2026-03-05",
            },
            {
                "id":   "gpt-5.5",
                "name": "GPT-5.5  🔥",
                "desc": "最新旗舰（2026-04-23），复杂专业分析首选 | $5/M in",
            },
        ],
    },

    # ── DeepSeek ─────────────────────────────────────────────────────
    # 来源: https://api-docs.deepseek.com/quick_start/pricing
    # 注意：deepseek-chat / deepseek-reasoner 将于 2026-07-24 废弃
    #       请迁移至 deepseek-v4-flash / deepseek-v4-pro
    "deepseek": {
        "name": "DeepSeek",
        "icon": "🔵",
        "key_env": "DEEPSEEK_API_KEY",
        "key_placeholder": "sk-...",
        "base_url": "https://api.deepseek.com/v1",
        "models": [
            {
                "id":   "deepseek-v4-flash",
                "name": "DeepSeek V4 Flash  ⭐",
                "desc": "284B MoE (13B active)，高速低价，中文极佳 | 替代旧 deepseek-chat",
            },
            {
                "id":   "deepseek-v4-pro",
                "name": "DeepSeek V4 Pro  🔥",
                "desc": "1.6T MoE (49B active)，1M上下文，最强推理+Agent | 替代旧 deepseek-reasoner",
            },
            {
                "id":   "deepseek-v3",
                "name": "DeepSeek V3  (legacy)",
                "desc": "671B MoE (37B active)，仍可用但非最新",
            },
        ],
    },

    # ── Qwen (阿里云通义千问) ───────────────────────────────────────
    # 来源: https://www.alibabacloud.com/help/en/model-studio/models
    # 通过 DashScope OpenAI 兼容端点访问
    "qwen": {
        "name": "Qwen (阿里云)",
        "icon": "🟠",
        "key_env": "DASHSCOPE_API_KEY",
        "key_placeholder": "sk-...",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "models": [
            {
                "id":   "qwen3.5-flash",
                "name": "Qwen3.5 Flash",
                "desc": "最快最省，适合高频关键词过滤",
            },
            {
                "id":   "qwen-plus-latest",
                "name": "Qwen Plus (latest)",
                "desc": "常青指针，始终指向最新 Plus 版本 ⭐",
            },
            {
                "id":   "qwen3.5-plus",
                "name": "Qwen3.5 Plus",
                "desc": "均衡性能，中英文皆优，2026-02-15 快照",
            },
            {
                "id":   "qwen3-max",
                "name": "Qwen3 Max",
                "desc": "上代旗舰，1M context，成熟稳定",
            },
            {
                "id":   "qwen3.7-max",
                "name": "Qwen3.7 Max  🔥",
                "desc": "2026-05-20 最新旗舰，1M context + Extended Thinking | $2.5/M in",
            },
        ],
    },

    # ── Grok (xAI) ───────────────────────────────────────────────────
    # 来源: https://docs.x.ai/developers/models
    # OpenAI 兼容端点：https://api.x.ai/v1
    "grok": {
        "name": "Grok (xAI)",
        "icon": "⚫",
        "key_env": "XAI_API_KEY",
        "key_placeholder": "xai-...",
        "base_url": "https://api.x.ai/v1",
        "models": [
            {
                "id":   "grok-4.1-fast",
                "name": "Grok 4.1 Fast",
                "desc": "2M context，超低价，适合实时批量追踪 | $0.20/M in",
            },
            {
                "id":   "grok-4.20",
                "name": "Grok 4.20 (Reasoning)",
                "desc": "带 Extended Thinking，市场最低幻觉率 ⭐",
            },
            {
                "id":   "grok-4.3",
                "name": "Grok 4.3  🔥",
                "desc": "2026-04-30 最新旗舰，1M context，Agent 工具调用最强 | $1.25/M in",
            },
        ],
    },
}


class SettingsManager:
    def __init__(self, config_path: Path = CONFIG_PATH):
        self.path = config_path

    # ── 读取 ──────────────────────────────────────────

    def load(self) -> dict:
        with open(self.path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}

    def save(self, cfg: dict):
        with open(self.path, "w", encoding="utf-8") as f:
            yaml.dump(cfg, f, allow_unicode=True, sort_keys=False, default_flow_style=False)
        logger.info("Config saved to %s", self.path)

    # ── 公开给 API 的脱敏版本 ──────────────────────────

    def get_public(self) -> dict:
        """返回脱敏后的配置（API Key 用 •• 替换，只显示尾4位）"""
        cfg = self.load()
        result = {
            "ai_analysis": {
                "enabled":  cfg.get("ai_analysis", {}).get("enabled", False),
                "provider": cfg.get("ai_analysis", {}).get("provider", "anthropic"),
                "model":    cfg.get("ai_analysis", {}).get("model", ""),
                "api_keys": {},
            },
            "twitter": {
                "has_bearer_token": bool(
                    cfg.get("twitter", {}).get("bearer_token", "").replace("YOUR_BEARER_TOKEN","")
                ),
                "bearer_token_tail": self._tail(cfg.get("twitter",{}).get("bearer_token","")),
                "accounts": cfg.get("twitter", {}).get("accounts", []),
                "poll_interval_seconds": cfg.get("twitter",{}).get("poll_interval_seconds", 300),
            },
            "telegram": {
                "api_id":         cfg.get("telegram", {}).get("api_id", ""),
                "has_api_hash":   bool(cfg.get("telegram", {}).get("api_hash", "").replace("YOUR_API_HASH","")),
                "api_hash_tail":  self._tail(cfg.get("telegram",{}).get("api_hash","")),
                "phone_number":   cfg.get("telegram", {}).get("phone_number", ""),
                "live_mode":      cfg.get("telegram", {}).get("live_mode", True),
                "channels":       cfg.get("telegram", {}).get("channels", []),
            },
            "providers": PROVIDERS,
        }

        # 脱敏 API keys（各 provider）
        api_keys_cfg = cfg.get("ai_analysis", {}).get("api_keys", {})
        for prov in PROVIDERS:
            raw = api_keys_cfg.get(prov, "")
            result["ai_analysis"]["api_keys"][prov] = self._tail(raw) if raw else ""

        return result

    # ── 更新 AI 设置 ──────────────────────────────────

    def update_ai(self, provider: str, model: str, api_key: str = None, enabled: bool = None):
        cfg = self.load()
        ai = cfg.setdefault("ai_analysis", {})
        ai["provider"] = provider
        ai["model"]    = model
        if enabled is not None:
            ai["enabled"] = enabled

        if api_key and not self._is_masked(api_key):
            ai.setdefault("api_keys", {})[provider] = api_key
            # 同时更新顶层 anthropic_api_key（向后兼容）
            if provider == "anthropic":
                ai["anthropic_api_key"] = api_key

        self.save(cfg)

    # ── 更新 Twitter 设置 ──────────────────────────────

    def update_twitter_key(self, bearer_token: str):
        if self._is_masked(bearer_token):
            return
        cfg = self.load()
        cfg.setdefault("twitter", {})["bearer_token"] = bearer_token
        self.save(cfg)

    def add_twitter_account(self, username: str, label: str = "", tags: list = None):
        username = username.lstrip("@").strip()
        cfg = self.load()
        accounts = cfg.setdefault("twitter", {}).setdefault("accounts", [])
        # 去重
        if any(a["username"] == username for a in accounts):
            return False
        accounts.append({
            "username": username,
            "label": label or username,
            "tags": tags or [],
        })
        self.save(cfg)
        return True

    def remove_twitter_account(self, username: str):
        cfg = self.load()
        accounts = cfg.get("twitter", {}).get("accounts", [])
        cfg["twitter"]["accounts"] = [a for a in accounts if a["username"] != username]
        self.save(cfg)

    # ── 更新 Telegram 设置 ────────────────────────────

    def update_telegram_credentials(self, api_id: int = None, api_hash: str = None, phone: str = None):
        cfg = self.load()
        tg = cfg.setdefault("telegram", {})
        if api_id:   tg["api_id"]       = int(api_id)
        if api_hash and not self._is_masked(api_hash):
            tg["api_hash"] = api_hash
        if phone:    tg["phone_number"] = phone
        self.save(cfg)

    def add_telegram_channel(self, username: str, label: str = "",
                              filter_users: list = None, tags: list = None):
        username = username.strip().lstrip("@")
        cfg = self.load()
        channels = cfg.setdefault("telegram", {}).setdefault("channels", [])
        if any(c["username"] == username for c in channels):
            return False
        channels.append({
            "username":     username,
            "label":        label or username,
            "filter_users": filter_users or [],   # 空 = 追踪所有人
            "tags":         tags or [],
        })
        self.save(cfg)
        return True

    def remove_telegram_channel(self, username: str):
        cfg = self.load()
        channels = cfg.get("telegram", {}).get("channels", [])
        cfg["telegram"]["channels"] = [c for c in channels if c["username"] != username]
        self.save(cfg)

    def update_channel_filter_users(self, username: str, filter_users: list):
        cfg = self.load()
        for ch in cfg.get("telegram", {}).get("channels", []):
            if ch["username"] == username:
                ch["filter_users"] = filter_users
                break
        self.save(cfg)

    # ── 工具 ──────────────────────────────────────────

    @staticmethod
    def _tail(s: str) -> str:
        """显示 key 的末4位，其余替换为 ••"""
        s = str(s or "")
        if not s or s.startswith("YOUR_"):
            return ""
        if len(s) <= 8:
            return MASK
        return MASK + s[-4:]

    @staticmethod
    def _is_masked(s: str) -> bool:
        return "•" in s
