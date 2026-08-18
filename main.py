"""入口：同时启动 Discord bot 与可选 Webhook。"""
import asyncio
import functools
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

import uvicorn

from bot import create_bot, notify
from config import Config
from db import DB
from webhook import create_app

LOG_DIR = Path(__file__).resolve().parent / "logs"


def setup_logging():
    LOG_DIR.mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            RotatingFileHandler(
                LOG_DIR / "app.log",
                maxBytes=2 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            ),
            logging.StreamHandler(),
        ],
    )


def main():
    setup_logging()
    log = logging.getLogger("app")
    cfg = Config.load()
    if not cfg.discord_token:
        log.error("缺少 discord_bot_token，请检查 .env")
        return

    db = DB(cfg.db_path)
    bot = create_bot(cfg, db)
    app = create_app(cfg, db, notifier=functools.partial(notify, bot, cfg))

    async def run_webhook():
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host="0.0.0.0",
                port=cfg.webhook_port,
                log_level="warning",
                log_config=None,  # 让 uvicorn 走 root logging，日志进文件
            )
        )
        try:
            await server.serve()
        except SystemExit as e:
            # 端口被占用等绑定失败：Webhook 是可选功能，告警后 bot 继续运行
            log.warning("Webhook 启动失败（端口 %s 可能被占用）: %s", cfg.webhook_port, e)

    async def run():
        await asyncio.gather(bot.start(cfg.discord_token), run_webhook())

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        log.info("已退出")


if __name__ == "__main__":
    main()
