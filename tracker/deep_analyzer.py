"""
deep_analyzer.py — 多提供商 AI 深度分析引擎

支持：Anthropic (Claude) / OpenAI / DeepSeek / Qwen / Grok
可在 Web UI Settings 页面动态切换，无需重启服务
"""

import json
import logging
import re
from datetime import datetime
from typing import Optional

logger = logging.getLogger(__name__)

# ══════════════════════════════════════════════════════════
# 提示词
# ══════════════════════════════════════════════════════════

DEEP_ANALYSIS_PROMPT = """你是一位专业的投资研究分析师。请深度分析以下来自投资人/分析师的观点，提取结构化信息。

作者：{author}
平台：{source}
发布时间：{time}
内容：
{content}

请用中文返回以下 JSON 格式（只返回 JSON，不要任何其他文字）：
{{
  "investment_thesis": "核心投资逻辑，2-3句完整总结，说明为什么看好/看空",
  "reasoning_points": [
    "具体逻辑点1（数据/事实支撑）",
    "具体逻辑点2",
    "具体逻辑点3（如有）"
  ],
  "strategy_type": "以下之一：价值投资/成长投资/动量交易/事件驱动/宏观对冲/行业主题/技术分析/套利",
  "time_horizon": "以下之一：短期(<1月)/中期(1-6月)/长期(>6月)/不明确",
  "key_catalysts": ["催化剂1", "催化剂2"],
  "risk_factors": ["风险1", "风险2"],
  "sector_focus": ["行业1", "行业2"],
  "market_view": "对当前大盘/宏观环境的看法，没有则填null",
  "mentioned_assets": [
    {{
      "ticker": "股票代码或名称",
      "action": "看多/看空/持有/关注/目标价",
      "target_price": null,
      "reasoning": "针对该标的的具体逻辑"
    }}
  ],
  "sentiment": "看多/看空/中性",
  "confidence": "高/中/低",
  "key_metrics_mentioned": ["提到的具体指标，如PE、营收增速等"]
}}"""

AUTHOR_PROFILE_PROMPT = """你是一位专业投资研究员，请根据以下分析师/投资人的历史观点，总结其投资画像。

作者：{author}
历史观点摘要（最近 {count} 条）：
{opinions_summary}

请用中文返回以下 JSON（只返回 JSON）：
{{
  "strategy_summary": "2-3句话总结该作者的整体投资风格和方法论",
  "strategy_type": "主要策略类型",
  "preferred_sectors": ["偏好行业1", "偏好行业2"],
  "key_themes": ["长期关注主题1", "主题2"],
  "typical_horizon": "惯常持仓周期",
  "stock_selection_criteria": ["选股标准1", "选股标准2", "选股标准3"],
  "risk_tolerance": "高/中/低",
  "notable_patterns": ["值得注意的规律1", "规律2"]
}}"""

RECOMMENDATION_PROMPT = """你是一位顶级投资策略师。基于以下来自多位分析师的近期投资观点，结合当前市场背景，生成综合投资建议。

当前日期：{date}
分析时间段：过去 {hours} 小时
观点数量：{count} 条

=== 主要观点摘要 ===
{opinions_digest}

=== 股票提及统计 ===
{stocks_summary}

=== 当前市场背景 ===
{market_context}

请用中文返回以下 JSON（只返回 JSON）：
{{
  "market_context": "用2-3句话描述当前市场环境和主要驱动因素",
  "consensus_view": "分析师整体共识：多头/空头倾向，主要共识点",
  "top_bullish": [
    {{"ticker": "代码", "mention_count": 3, "reasons": ["理由1", "理由2"], "risk": "主要风险"}}
  ],
  "top_bearish": [
    {{"ticker": "代码", "mention_count": 2, "reasons": ["看空理由"], "risk": "做空风险"}}
  ],
  "dominant_strategy": "当前分析师主流策略",
  "key_themes": ["热点主题1", "主题2", "主题3"],
  "risk_warnings": ["需要警惕的风险1", "风险2", "风险3"],
  "next_steps": [
    {{"action": "具体行动建议1", "rationale": "理由", "timeframe": "时间窗口"}},
    {{"action": "建议2", "rationale": "理由", "timeframe": "时间窗口"}},
    {{"action": "建议3", "rationale": "理由", "timeframe": "时间窗口"}}
  ],
  "summary": "300-500字的整体分析报告，包括：当前市场形势、分析师共识、主要机会与风险、综合操作建议"
}}"""


# ══════════════════════════════════════════════════════════
# 统一 LLM 客户端（支持多提供商）
# ══════════════════════════════════════════════════════════

# DeepSeek / Qwen / Grok 均使用 OpenAI 兼容接口
OPENAI_COMPAT = {
    "deepseek": "https://api.deepseek.com/v1",
    "qwen":     "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "grok":     "https://api.x.ai/v1",
}


class LLMClient:
    """统一封装多个 AI 提供商的调用接口"""

    def __init__(self, provider: str, model: str, api_key: str):
        self.provider = provider
        self.model    = model
        self._client  = None
        self._setup(provider, api_key)

    def _setup(self, provider: str, api_key: str):
        if not api_key or api_key.startswith("YOUR_") or "•" in api_key:
            logger.warning("No valid API key for provider: %s", provider)
            return

        try:
            if provider == "anthropic":
                import anthropic
                self._client = anthropic.Anthropic(api_key=api_key)
                self._type   = "anthropic"

            elif provider in OPENAI_COMPAT or provider == "openai":
                import openai
                base_url = OPENAI_COMPAT.get(provider)
                self._client = openai.OpenAI(api_key=api_key, base_url=base_url)
                self._type   = "openai_compat"

            else:
                logger.error("Unknown provider: %s", provider)
                return

            logger.info("LLM client ready: %s / %s", provider, self.model)

        except ImportError as e:
            pkg = "anthropic" if provider == "anthropic" else "openai"
            logger.warning("Missing package for %s: pip install %s (%s)", provider, pkg, e)
        except Exception as e:
            logger.error("LLM client init failed for %s: %s", provider, e)

    def available(self) -> bool:
        return self._client is not None

    def call(self, prompt: str, max_tokens: int = 1200) -> Optional[str]:
        if not self._client:
            return None
        try:
            if self._type == "anthropic":
                resp = self._client.messages.create(
                    model=self.model,
                    max_tokens=max_tokens,
                    messages=[{"role": "user", "content": prompt}],
                )
                return resp.content[0].text

            elif self._type == "openai_compat":
                resp = self._client.chat.completions.create(
                    model=self.model,
                    max_tokens=max_tokens,
                    messages=[{"role": "user", "content": prompt}],
                    response_format={"type": "json_object"} if self._json_mode_ok() else None,
                )
                return resp.choices[0].message.content

        except Exception as e:
            logger.error("LLM call failed (%s/%s): %s", self.provider, self.model, e)
            return None

    def _json_mode_ok(self) -> bool:
        """部分模型（如 o3-mini）不支持 json_object 强制格式"""
        return self.model not in ("o3-mini", "deepseek-reasoner")


def _parse_json(raw: str) -> Optional[dict]:
    """从 LLM 输出中健壮地提取 JSON"""
    if not raw:
        return None
    raw = raw.strip()
    # 去掉 markdown 代码块
    raw = re.sub(r"^```(?:json)?\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw.strip())
    # 尝试直接解析
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    # 找最外层 {...}
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    if m:
        try:
            return json.loads(m.group())
        except Exception:
            pass
    logger.warning("Could not parse JSON from LLM response: %s", raw[:200])
    return None


# ══════════════════════════════════════════════════════════
# DeepAnalyzer
# ══════════════════════════════════════════════════════════

class DeepAnalyzer:

    def __init__(self, config: dict, db):
        self.config = config
        self.db     = db
        self._llm: Optional[LLMClient] = None
        self.enabled = False
        self._init_from_config(config)

    def _init_from_config(self, config: dict):
        ai = config.get("ai_analysis", {})
        if not ai.get("enabled", False):
            self.enabled = False
            return

        provider  = ai.get("provider", "anthropic")
        model     = ai.get("model", "")
        api_keys  = ai.get("api_keys", {})

        # 兼容旧的 anthropic_api_key 字段
        if not api_keys.get("anthropic") and ai.get("anthropic_api_key"):
            api_keys["anthropic"] = ai["anthropic_api_key"]

        api_key = api_keys.get(provider, "")
        if not api_key:
            logger.warning("No API key for provider '%s' — deep analysis disabled", provider)
            self.enabled = False
            return

        self._llm   = LLMClient(provider, model, api_key)
        self.enabled = self._llm.available()
        if self.enabled:
            logger.info("DeepAnalyzer enabled: %s / %s", provider, model)

    def reload(self, config: dict):
        """热重载（Web UI 修改配置后调用）"""
        self.config = config
        self._llm   = None
        self.enabled = False
        self._init_from_config(config)

    # ── 1. 单条深度分析 ────────────────────────────────────

    def analyze_opinion(self, opinion_id: int) -> Optional[dict]:
        if not self.enabled:
            return None
        if not self.db.needs_deep_analysis(opinion_id):
            return self.db.get_deep_analysis(opinion_id)

        op = self.db.get_opinion_by_id(opinion_id)
        if not op:
            return None

        try:
            ts = datetime.fromisoformat(str(op["published_at"])).strftime("%Y-%m-%d %H:%M")
        except Exception:
            ts = str(op.get("published_at", ""))

        prompt = DEEP_ANALYSIS_PROMPT.format(
            author=op.get("author_label") or op.get("author", "Unknown"),
            source=op.get("source", ""),
            time=ts,
            content=op["content"][:3000],
        )

        raw    = self._llm.call(prompt, max_tokens=1200)
        result = _parse_json(raw)
        if not result:
            return None

        result["_model"]    = self._llm.model
        result["_provider"] = self._llm.provider
        self.db.save_deep_analysis(opinion_id, result)

        # 股票提及入库
        mention_date = None
        try:
            mention_date = datetime.fromisoformat(str(op["published_at"]))
        except Exception:
            mention_date = datetime.utcnow()

        for asset in result.get("mentioned_assets", []):
            ticker = asset.get("ticker", "").upper().strip("$").strip()
            if ticker:
                self.db.save_stock_mention(
                    opinion_id=opinion_id,
                    ticker=ticker,
                    action=asset.get("action"),
                    target_price=asset.get("target_price"),
                    mention_date=mention_date,
                )

        logger.info("Deep analysis #%d — %s/%s — %s",
                    opinion_id, self._llm.provider, self._llm.model,
                    result.get("strategy_type", "?"))
        return result

    # ── 2. 作者画像 ────────────────────────────────────────

    def update_author_profile(self, author: str):
        if not self.enabled:
            return
        opinions = self.db.get_by_author(author, limit=30)
        if len(opinions) < 3:
            return

        author_label = opinions[0].get("author_label") or author
        items = []
        bull = bear = neu = 0
        for op in opinions:
            da = self.db.get_deep_analysis(op["id"])
            st = op.get("sentiment", "")
            if st == "看多":   bull += 1
            elif st == "看空": bear += 1
            else:              neu  += 1
            thesis = (da or {}).get("investment_thesis") or op["content"][:80]
            items.append(f"- [{st}] {thesis[:120]}")

        prompt = AUTHOR_PROFILE_PROMPT.format(
            author=author_label, count=len(opinions),
            opinions_summary="\n".join(items[:20]),
        )
        result = _parse_json(self._llm.call(prompt, max_tokens=600))
        if not result:
            return

        self.db.save_author_profile(author, {
            **result,
            "author_label":   author_label,
            "total_opinions": len(opinions),
            "bullish_count":  bull,
            "bearish_count":  bear,
            "neutral_count":  neu,
        })
        logger.info("Author profile updated: %s", author)

    # ── 3. 综合建议 ────────────────────────────────────────

    def generate_recommendations(self, hours: int = 24) -> Optional[dict]:
        if not self.enabled:
            return None

        opinions = self.db.get_opinions_with_analysis(hours=hours, limit=80)
        if len(opinions) < 3:
            return None

        stock_rows = self.db.get_stock_summary(hours=hours)
        bulls  = [o for o in opinions if o.get("sentiment") == "看多"][:15]
        bears  = [o for o in opinions if o.get("sentiment") == "看空"][:10]
        others = [o for o in opinions if o.get("sentiment") not in ("看多","看空")][:5]

        def fmt(op):
            author  = op.get("author_label") or op.get("author","?")
            thesis  = op.get("investment_thesis") or op["content"][:100]
            cats    = op.get("key_catalysts") or []
            risks   = op.get("risk_factors") or []
            return (
                f"[{op.get('sentiment','?')}] {author}: {thesis}"
                + (f" | 催化剂: {', '.join(cats[:2])}" if cats else "")
                + (f" | 风险: {risks[0]}" if risks else "")
            )

        stocks_lines = [
            f"{s['ticker']}: 提及{s['mention_count']}次, "
            f"看多{s.get('bull_count',0)}/看空{s.get('bear_count',0)}, "
            + (f"均涨跌:{s['avg_perf']:+.1f}%" if s.get('avg_perf') is not None else "")
            for s in stock_rows[:15]
        ]

        prompt = RECOMMENDATION_PROMPT.format(
            date=datetime.utcnow().strftime("%Y-%m-%d"),
            hours=hours, count=len(opinions),
            opinions_digest="\n".join(fmt(o) for o in bulls+bears+others),
            stocks_summary="\n".join(stocks_lines) or "暂无",
            market_context=(
                f"当前日期 {datetime.utcnow().strftime('%Y-%m-%d')}，"
                "请根据你的知识库描述当前全球宏观经济和主要市场状况。"
            ),
        )

        result = _parse_json(self._llm.call(prompt, max_tokens=2000))
        if not result:
            return None

        result["hours_analyzed"] = hours
        result["opinion_count"]  = len(opinions)
        result["_provider"]      = self._llm.provider
        result["_model"]         = self._llm.model
        self.db.save_recommendation(result)
        logger.info("Recommendations generated (%s/%s, %d opinions)",
                    self._llm.provider, self._llm.model, len(opinions))
        return result

    # ── 批量补分析 ─────────────────────────────────────────

    async def backfill_analyses(self, hours: int = 24, max_count: int = 50):
        import asyncio
        if not self.enabled:
            return
        recent  = self.db.get_recent(hours=hours, limit=200)
        pending = [o for o in recent if self.db.needs_deep_analysis(o["id"])][:max_count]
        logger.info("Backfilling %d analyses (%s/%s)…", len(pending),
                    self._llm.provider if self._llm else "?",
                    self._llm.model    if self._llm else "?")
        for op in pending:
            self.analyze_opinion(op["id"])
            await asyncio.sleep(0.5)
