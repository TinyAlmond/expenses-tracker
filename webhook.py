"""FastAPI Webhook：可选，接收银行动帐短信/通知转发（短信转发器、iOS 快捷指令等）。

POST /hook
  Header:  Authorization: Bearer <webhook_secret>
  Body:    {"text": "短信内容"}  （也兼容 body/content/msg/message 字段）
"""
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from config import Config
from db import DB
from parsers import parse_sms


def create_app(cfg: Config, db: DB, notifier=None):
    app = FastAPI(title="expenses-tracker-hook")

    def _auth_ok(request: Request) -> bool:
        if not cfg.webhook_secret:
            return True
        auth = request.headers.get("Authorization", "")
        if auth == f"Bearer {cfg.webhook_secret}":
            return True
        if request.headers.get("X-Hook-Secret") == cfg.webhook_secret:
            return True
        return False

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.post("/hook")
    async def hook(request: Request):
        if not _auth_ok(request):
            return JSONResponse({"ok": False, "reason": "unauthorized"}, status_code=401)
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        text = (
            payload.get("text")
            or payload.get("body")
            or payload.get("content")
            or payload.get("msg")
            or payload.get("message")
            or ""
        )
        text = str(text).strip()
        if not text:
            return JSONResponse({"ok": False, "reason": "empty"}, status_code=400)

        parsed = parse_sms(text)
        if not parsed:
            if notifier:
                await notifier(f"⚠️ 收到无法解析的动帐通知:\n`{text[:200]}`")
            return {"ok": False, "reason": "unparsed", "text": text[:200]}

        inserted, tx_id = db.add_transaction(parsed)
        if inserted:
            card = f"尾号{parsed['card_last4']}" if parsed.get("card_last4") else "卡"
            msg = (
                f"💰 已自动记账: {parsed['amount']:+.2f}元 "
                f"{parsed.get('merchant') or ''} [{card}] ({parsed['ts']})"
            )
        else:
            msg = (
                f"🔁 重复动帐已忽略: {parsed['amount']:+.2f}元 "
                f"{parsed.get('merchant') or ''}"
            )
        if notifier:
            await notifier(msg)
        return {"ok": True, "inserted": inserted, "id": tx_id}

    return app
