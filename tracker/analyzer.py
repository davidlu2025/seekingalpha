"""
analyzer.py — 投资观点过滤 & AI 分析
1. 基于关键词快速过滤，判断是否为投资相关内容
2. (可选) 调用 Claude API 做情感分析 / 资产提取
"""

import re
import json
import logging
from typing import Optional

logger = logging.getLogger(__name__)


class InvestmentAnalyzer:
    def __init__(self, config: dict):
        self.cfg = config
        filter_cfg = config.get("filters", {})
        ai_cfg = config.get("ai_analysis", {})

        # 关键词列表（小写）
        self.invest_kw = [k.lower() for k in filter_cfg.get("investment_keywords", [])]
        self.block_kw  = [k.lower() for k in filter_cfg.get("block_keywords", [])]
        self.min_len   = filter_cfg.get("min_length", 20)

        # AI 分析
        self.ai_enabled = ai_cfg.get("enabled", False)
        self._client = None
        if self.ai_enabled:
            self._init_ai(ai_cfg)

    # ── AI 初始化 ──────────────────────────────────────

    def _init_ai(self, ai_cfg: dict):
        try:
            import anthropic
            api_key = ai_cfg.get("anthropic_api_key", "")
            self._client = anthropic.Anthropic(api_key=api_key)
            self._model = ai_cfg.get("model", "claude-haiku-4-5-20251001")
            self._prompt_tmpl = ai_cfg.get("prompt_template", "")
            logger.info("AI analysis enabled with model %s", self._model)
        except ImportError:
            logger.warning("anthropic package not installed; AI analysis disabled")
            self.ai_enabled = False

    # ── 关键词过滤 ──────────────────────────────────────

    def is_investment_related(self, text: str) -> bool:
        """快速判断文本是否包含投资观点关键词"""
        if len(text.strip()) < self.min_len:
            return False

        lower = text.lower()

        # 屏蔽词检查
        for bk in self.block_kw:
            if bk in lower:
                return False

        # 投资关键词检查
        for kw in self.invest_kw:
            if kw in lower:
                return True

        # 股票代码模式：$TSLA, $BTC, $AAPL 等
        if re.search(r'\$[A-Z]{1,5}\b', text):
            return True

        # 百分比 + 涨跌词
        if re.search(r'\d+\.?\d*\s*%', text) and re.search(
            r'(up|down|gain|loss|rise|fall|drop|涨|跌|升|降)', text, re.I
        ):
            return True

        return False

    # ── AI 分析 ─────────────────────────────────────────

    def analyze(self, text: str) -> Optional[dict]:
        """
        返回结构化分析结果：
        {
            "sentiment": "看多"|"看空"|"中性",
            "assets": ["TSLA", "BTC"],
            "key_opinion": "一句话摘要",
            "confidence": "高"|"中"|"低"
        }
        若 AI 未启用则返回基于规则的简单结果。
        """
        if self.ai_enabled and self._client:
            return self._ai_analyze(text)
        else:
            return self._rule_analyze(text)

    def _ai_analyze(self, text: str) -> dict:
        prompt = self._prompt_tmpl.format(text=text[:2000])  # 截断避免超 token
        try:
            resp = self._client.messages.create(
                model=self._model,
                max_tokens=512,
                messages=[{"role": "user", "content": prompt}],
            )
            raw = resp.content[0].text.strip()
            # 提取 JSON（可能被 ``` 包裹）
            m = re.search(r'\{.*\}', raw, re.DOTALL)
            if m:
                result = json.loads(m.group())
                result["_ai"] = True
                return result
        except Exception as e:
            logger.warning("AI analysis failed: %s", e)
        return self._rule_analyze(text)

    def _rule_analyze(self, text: str) -> dict:
        """基于规则的简单情感判断"""
        lower = text.lower()

        bullish = sum(1 for w in [
            "buy","long","bullish","看多","做多","买入","多","涨","底部","抄底",
            "accumulate","breakout","rally","上涨","强势","支撑"
        ] if w in lower)

        bearish = sum(1 for w in [
            "sell","short","bearish","看空","做空","卖出","空","跌","顶部","逃顶",
            "resistance","breakdown","dump","下跌","弱势","压力","清仓","减仓"
        ] if w in lower)

        if bullish > bearish:
            sentiment = "看多"
        elif bearish > bullish:
            sentiment = "看空"
        else:
            sentiment = "中性"

        # 资产提取：股票代码 $XXXX
        assets = re.findall(r'\$([A-Z]{1,5})\b', text)
        # 加密货币名称
        crypto_map = {
            "bitcoin": "BTC", "btc": "BTC", "ethereum": "ETH", "eth": "ETH",
            "sol": "SOL", "solana": "SOL", "bnb": "BNB", "xrp": "XRP",
            "doge": "DOGE", "dogecoin": "DOGE",
        }
        for word, symbol in crypto_map.items():
            if re.search(r'\b' + word + r'\b', lower):
                if symbol not in assets:
                    assets.append(symbol)

        return {
            "sentiment": sentiment,
            "assets": list(set(assets)),
            "key_opinion": text[:100].replace("\n", " ") + ("…" if len(text) > 100 else ""),
            "confidence": "低",  # 规则方法置信度标记为低
            "_ai": False,
        }
