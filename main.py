"""入口：同时启动 Discord bot 与可选 Webhook。"""
import asyncio
import functools

import uvicorn

from bot import create_bot, notify
from config import Config
from db import DB
from webhook import create_app


def main():
    cfg = Config.load()
    if not cfg.discord_token:
        print("❌ 缺少 discord_bot_token，请检查 .env")
        return

    db = DB(cfg.db_path)
    bot = create_bot(cfg, db)
    app = create_app(cfg, db, notifier=functools.partial(notify, bot, cfg))

    async def run_webhook():
        server = uvicorn.Server(
            uvicorn.Config(app, host="0.0.0.0", port=cfg.webhook_port, log_level="warning")
        )
        try:
            await server.serve()
        except SystemExit as e:
            # 端口被占用等绑定失败：Webhook 是可选功能，告警后 bot 继续运行
            print(f"⚠️ Webhook 启动失败（端口 {cfg.webhook_port} 可能被占用）: {e}")

    async def run():
        await asyncio.gather(bot.start(cfg.discord_token), run_webhook())

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        print("已退出")


if __name__ == "__main__":
    main()
