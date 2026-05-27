"""
main.py — Investment Opinion Tracker 主程序

用法：
    python main.py              # 启动追踪（X + Telegram）
    python main.py --dashboard  # 只显示仪表板（不追踪）
    python main.py --search TSLA  # 搜索关键词
    python main.py --recent 12    # 查看最近 12 小时
    python main.py --export output.csv  # 导出 CSV
"""

import asyncio
import argparse
import csv
import json
import logging
import os
import signal
import sys
from datetime import datetime
from pathlib import Path

# ── Windows 控制台强制 UTF-8 输出 ────────────────────
if sys.platform == "win32":
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
    os.environ.setdefault("PYTHONUTF8", "1")

import yaml

# ── 日志配置 ──────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("tracker.log", encoding="utf-8"),
    ],
)
logger = logging.getLogger("main")

# ── 项目内部导入 ──────────────────────────────────────
sys.path.insert(0, str(Path(__file__).parent))
from tracker.database  import Database
from tracker.analyzer  import InvestmentAnalyzer
from tracker.notifier  import Notifier
from tracker.x_tracker import XTracker
from tracker.telegram_tracker import TelegramTracker

# ANSI
RESET = "\033[0m"; BOLD = "\033[1m"; GREEN = "\033[92m"
RED = "\033[91m"; YELLOW = "\033[93m"; CYAN = "\033[96m"
GRAY = "\033[90m"; BLUE = "\033[94m"; WHITE = "\033[97m"


# ══════════════════════════════════════════════════════
# 仪表板
# ══════════════════════════════════════════════════════

def print_banner():
    print(f"""
{CYAN}{BOLD}
╔══════════════════════════════════════════════════════╗
║        💹  Investment Opinion Tracker  💹             ║
║          X (Twitter)  +  Telegram                    ║
╚══════════════════════════════════════════════════════╝
{RESET}""")


def print_stats(db: Database, hours: int = 24):
    stats = db.get_stats(hours=hours)
    print(f"\n{BOLD}━━━ 过去 {hours} 小时统计 ━━━{RESET}")
    print(f"  总条数   : {BOLD}{stats['total']}{RESET}")
    src = stats.get("by_source", {})
    print(f"  X        : {src.get('twitter', 0)}")
    print(f"  Telegram : {src.get('telegram', 0)}")

    sent = stats.get("sentiment", {})
    if sent:
        print(f"\n  情感分布:")
        for s, cnt in sent.items():
            color = {"看多": GREEN, "看空": RED, "中性": YELLOW}.get(s, GRAY)
            bar = "█" * min(cnt, 30)
            print(f"    {color}{s:6}{RESET}  {bar} {cnt}")

    authors = stats.get("top_authors", [])
    if authors:
        print(f"\n  发言最多:")
        for a in authors[:5]:
            label = a.get("author_label") or a["author"]
            print(f"    {CYAN}{label:25}{RESET} {a['cnt']} 条")


def print_opinions(opinions: list[dict], title: str = "最新投资观点"):
    print(f"\n{BOLD}━━━ {title} ━━━{RESET}")
    if not opinions:
        print(f"  {GRAY}暂无数据{RESET}")
        return

    for op in opinions:
        src    = op.get("source", "")
        sc     = {"twitter": CYAN, "telegram": BLUE}.get(src, WHITE)
        sent   = op.get("sentiment") or "?"
        scc    = {"看多": GREEN, "看空": RED, "中性": YELLOW}.get(sent, GRAY)
        author = op.get("author_label") or op.get("author", "?")
        ts_raw = op.get("published_at", "")
        try:
            ts = datetime.fromisoformat(str(ts_raw)).strftime("%m-%d %H:%M")
        except Exception:
            ts = str(ts_raw)[:16]
        text   = (op.get("content") or "")[:180].replace("\n", " ")
        url    = op.get("url", "")

        assets_raw = op.get("assets") or []
        if isinstance(assets_raw, str):
            try:
                assets_raw = json.loads(assets_raw)
            except Exception:
                assets_raw = []
        asset_str = "  " + " ".join(f"${a}" for a in assets_raw) if assets_raw else ""

        print(
            f"\n  {sc}[{src.upper():8}]{RESET} {GRAY}{ts}{RESET}  "
            f"{BOLD}{author}{RESET}{asset_str}\n"
            f"  {scc}{BOLD}{sent:4}{RESET}  {text}"
        )
        if url:
            print(f"  {GRAY}{url}{RESET}")
    print()


def dashboard_loop(db: Database, refresh: int = 30, limit: int = 50):
    """仅显示仪表板（不启动追踪）"""
    try:
        while True:
            os.system("cls" if sys.platform == "win32" else "clear")
            print_banner()
            print_stats(db, hours=24)
            recent = db.get_recent(hours=24, limit=limit)
            print_opinions(recent[:20], "最新 20 条投资观点")
            print(f"\n  {GRAY}[仪表板模式] 每 {refresh}s 刷新 | Ctrl+C 退出{RESET}")
            import time; time.sleep(refresh)
    except KeyboardInterrupt:
        pass


# ══════════════════════════════════════════════════════
# CSV 导出
# ══════════════════════════════════════════════════════

def export_csv(db: Database, path: str, hours: int = 24 * 7):
    rows = db.get_recent(hours=hours, limit=10000)
    if not rows:
        print("没有数据可导出")
        return
    fields = [
        "id", "source", "author", "author_label", "published_at",
        "sentiment", "assets", "key_opinion", "content", "url", "tags",
    ]
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    print(f"导出 {len(rows)} 条数据 → {path}")


# ══════════════════════════════════════════════════════
# 追踪主逻辑
# ══════════════════════════════════════════════════════

async def run_trackers(config: dict):
    db       = Database(config["database"]["path"])
    analyzer = InvestmentAnalyzer(config)
    notifier = Notifier(config)

    x_tracker  = XTracker(config, analyzer, db)
    tg_tracker = TelegramTracker(config, analyzer, db)

    print_banner()
    print(f"{GREEN}追踪已启动{RESET}  X账号: {len(config['twitter'].get('accounts',[]))}  "
          f"Telegram频道: {len(config['telegram'].get('channels',[]))}")
    print(f"{GRAY}AI分析: {'开启' if config.get('ai_analysis',{}).get('enabled') else '关闭（关键词模式）'}{RESET}\n")

    # 新条目通知钩子：每隔一段时间扫描新增并通知
    async def notification_loop():
        seen_ids = set()
        # 初始化已见 ID
        for op in db.get_recent(hours=1):
            seen_ids.add(op["id"])
        while True:
            await asyncio.sleep(10)
            for op in db.get_recent(hours=1, limit=20):
                if op["id"] not in seen_ids:
                    seen_ids.add(op["id"])
                    notifier.notify(op)

    tasks = [
        asyncio.create_task(x_tracker.run(),   name="x_tracker"),
        asyncio.create_task(tg_tracker.run(),  name="tg_tracker"),
        asyncio.create_task(notification_loop(), name="notifier"),
    ]

    def _shutdown(sig, frame):
        logger.info("Shutting down...")
        x_tracker.stop()
        tg_tracker.stop()
        for t in tasks:
            t.cancel()

    signal.signal(signal.SIGINT,  _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    try:
        await asyncio.gather(*tasks, return_exceptions=True)
    except asyncio.CancelledError:
        pass
    finally:
        db.close()
        print(f"\n{YELLOW}追踪已停止。数据保存在 {config['database']['path']}{RESET}")


# ══════════════════════════════════════════════════════
# CLI 入口
# ══════════════════════════════════════════════════════

def load_config(path: str = "config.yaml") -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def main():
    parser = argparse.ArgumentParser(description="Investment Opinion Tracker")
    parser.add_argument("--config",    default="config.yaml", help="配置文件路径")
    parser.add_argument("--dashboard", action="store_true",   help="仅显示仪表板（不追踪）")
    parser.add_argument("--search",    metavar="KEYWORD",     help="搜索关键词")
    parser.add_argument("--recent",    type=int, default=24,  metavar="HOURS", help="查看最近 N 小时")
    parser.add_argument("--author",    metavar="USERNAME",    help="按账号筛选")
    parser.add_argument("--sentiment", metavar="看多|看空|中性", help="按情感筛选")
    parser.add_argument("--export",    metavar="FILE.csv",    help="导出 CSV")
    args = parser.parse_args()

    cfg_path = Path(__file__).parent / args.config
    if not cfg_path.exists():
        print(f"找不到配置文件：{cfg_path}")
        sys.exit(1)

    config = load_config(str(cfg_path))
    db = Database(config["database"]["path"])

    if args.export:
        export_csv(db, args.export)
        return

    if args.search:
        results = db.search(args.search)
        print_opinions(results, f"搜索 '{args.search}' 结果（{len(results)} 条）")
        return

    if args.author:
        results = db.get_by_author(args.author)
        print_opinions(results, f"@{args.author} 的投资观点")
        return

    if args.sentiment:
        results = db.get_by_sentiment(args.sentiment, hours=args.recent)
        print_opinions(results, f"{args.sentiment} 观点（最近 {args.recent}h）")
        return

    if args.dashboard:
        dashboard_loop(
            db,
            refresh=config["dashboard"]["refresh_seconds"],
            limit=config["dashboard"]["max_display_items"],
        )
        return

    # 默认：启动追踪
    asyncio.run(run_trackers(config))


if __name__ == "__main__":
    main()
