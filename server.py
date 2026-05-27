"""
server.py — Web 服务器入口（升级版）
同时运行：FastAPI Web + X 追踪 + Telegram 追踪 + Claude 深度分析 + 股价刷新 + 定时综合建议

用法：
    python server.py                 # 全功能启动（默认 http://localhost:8000）
    python server.py --no-tracker    # 只 Web，不抓取
    python server.py --port 9000
"""

import asyncio
import argparse
import json
import logging
import os
import sys
from pathlib import Path

if sys.platform == "win32":
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
    os.environ.setdefault("PYTHONUTF8", "1")

import yaml
import uvicorn

sys.path.insert(0, str(Path(__file__).parent))
from tracker.database           import Database
from tracker.analyzer           import InvestmentAnalyzer
from tracker.deep_analyzer      import DeepAnalyzer
from tracker.stock_tracker      import StockTracker
from tracker.x_tracker          import XTracker
from tracker.telegram_tracker   import TelegramTracker
from web.app                    import create_app, manager, TelegramController
from web.settings_manager       import SettingsManager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("tracker.log", encoding="utf-8"),
    ],
)
logger = logging.getLogger("server")


def load_config(path="config.yaml") -> dict:
    with open(Path(__file__).parent / path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


# ── 广播包装层：新观点存入后实时推送给浏览器 ──────────────

class BroadcastDB:
    def __init__(self, db: Database, deep_analyzer: DeepAnalyzer):
        self._db   = db
        self._deep = deep_analyzer

    def __getattr__(self, name):
        return getattr(self._db, name)

    def save_opinion(self, *args, **kwargs):
        saved = self._db.save_opinion(*args, **kwargs)
        if saved:
            asyncio.create_task(self._on_new_opinion())
        return saved

    async def _on_new_opinion(self):
        try:
            recent = self._db.get_recent(hours=1, limit=1)
            if not recent:
                return
            op = recent[0]
            op_id = op["id"]

            # 深度分析（异步，完成后再广播）
            if self._deep and self._deep.enabled:
                loop = asyncio.get_event_loop()
                analysis = await loop.run_in_executor(
                    None, self._deep.analyze_opinion, op_id
                )
                # 把分析结果合并进 op
                if analysis:
                    op.update({
                        "investment_thesis": analysis.get("investment_thesis"),
                        "reasoning_points":  analysis.get("reasoning_points", []),
                        "strategy_type":     analysis.get("strategy_type"),
                        "time_horizon":      analysis.get("time_horizon"),
                        "key_catalysts":     analysis.get("key_catalysts", []),
                        "risk_factors":      analysis.get("risk_factors", []),
                    })

            # 反序列化 JSON 字段
            for f in ("tags", "assets"):
                v = op.get(f)
                if isinstance(v, str):
                    try:
                        op[f] = json.loads(v)
                    except Exception:
                        op[f] = []

            await manager.broadcast({"type": "new_opinion", "item": op})
        except Exception as e:
            logger.debug("broadcast error: %s", e)


# ── 定时任务：每小时生成 AI 综合建议 ────────────────────

async def recommendations_loop(deep_analyzer: DeepAnalyzer, interval: int = 3600):
    """每隔 interval 秒生成一次综合投资建议"""
    await asyncio.sleep(30)   # 启动后稍等，让数据先进来
    while True:
        try:
            if deep_analyzer.enabled:
                logger.info("Generating periodic recommendations…")
                loop = asyncio.get_event_loop()
                await loop.run_in_executor(
                    None, deep_analyzer.generate_recommendations, 24
                )
        except Exception as e:
            logger.error("recommendations_loop error: %s", e)
        await asyncio.sleep(interval)


# ── 主入口 ────────────────────────────────────────────

async def main(port: int, no_tracker: bool, config_file: str):
    config = load_config(config_file)
    raw_db = Database(config["database"]["path"])

    # 分析引擎
    analyzer      = InvestmentAnalyzer(config)
    deep_analyzer = DeepAnalyzer(config, raw_db)
    stock_tracker = StockTracker(raw_db)

    # 广播包装
    broadcast_db  = BroadcastDB(raw_db, deep_analyzer)

    # Settings manager
    sm = SettingsManager()

    # Telegram 控制器（Web UI 启动/停止）
    tg_ctrl = TelegramController()

    # tracker 注册表（用于 UI 热更新）
    tracker_registry: dict = {}

    # FastAPI
    app = create_app(
        raw_db,
        config,
        deep_analyzer=deep_analyzer,
        stock_tracker=stock_tracker,
        settings_manager=sm,
        tracker_registry=tracker_registry,
        analyzer=analyzer,
        tg_controller=tg_ctrl,
        broadcast_db=broadcast_db,
    )

    tasks = []

    if not no_tracker:
        x_tracker  = XTracker(config, analyzer, broadcast_db)
        tg_tracker = TelegramTracker(config, analyzer, broadcast_db)
        tracker_registry["x"]  = x_tracker
        tracker_registry["tg"] = tg_tracker
        tasks += [
            asyncio.create_task(x_tracker.run(),  name="x"),
            asyncio.create_task(tg_tracker.run(), name="tg"),
        ]

    # 股价刷新 + 定时建议
    tasks += [
        asyncio.create_task(stock_tracker.run(), name="stock_price"),
        asyncio.create_task(recommendations_loop(deep_analyzer), name="recs"),
    ]

    # 启动时补分析历史观点
    if deep_analyzer.enabled:
        asyncio.create_task(deep_analyzer.backfill_analyses(hours=24, max_count=30))

    uv_config = uvicorn.Config(app, host="0.0.0.0", port=port, log_level="warning", loop="asyncio")
    server    = uvicorn.Server(uv_config)
    tasks.append(asyncio.create_task(server.serve(), name="web"))

    logger.info("=" * 58)
    logger.info("  🌐  http://localhost:%d", port)
    logger.info("  AI 深度分析 : %s", "✅ 已启用" if deep_analyzer.enabled else "❌ 未启用（在 config.yaml 中配置）")
    logger.info("  股价追踪    : ✅ yfinance")
    if not no_tracker:
        logger.info("  X 账号     : %d 个", len(config["twitter"].get("accounts",[])))
        logger.info("  Telegram  : %d 个频道", len(config["telegram"].get("channels",[])))
    else:
        logger.info("  模式       : 只读（--no-tracker）")
    logger.info("=" * 58)

    try:
        await asyncio.gather(*tasks)
    except (KeyboardInterrupt, asyncio.CancelledError):
        logger.info("Shutting down…")
        server.should_exit = True


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--port",       type=int, default=8000)
    p.add_argument("--no-tracker", action="store_true")
    p.add_argument("--config",     default="config.yaml")
    args = p.parse_args()
    asyncio.run(main(args.port, args.no_tracker, args.config))
