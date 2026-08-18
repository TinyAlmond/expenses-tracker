"""Webhook 端到端测试（FastAPI TestClient，进程内跑完整链路）。"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["webhook_secret"] = "test-secret"
os.environ["WEBHOOK_PORT"] = "18080"
os.environ["guild_id"] = ""
os.environ["channel_id"] = ""

from datetime import datetime  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from config import Config  # noqa: E402
from db import DB  # noqa: E402
from webhook import create_app  # noqa: E402

# 用当前日期构造短信，保证落在 /list 的 30 天窗口内
_now = datetime.now()
SMS_TS = f"{_now.month}月{_now.day}日{_now.hour:02d}:{_now.minute:02d}"
SMS = f"【招商银行】您尾号1234的储蓄卡{SMS_TS}消费人民币58.00元，商户名称：瑞幸咖啡"


def main():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        path = f.name
    try:
        cfg = Config.load()
        db = DB(path)
        app = create_app(cfg, db, notifier=None)
        client = TestClient(app)

        assert client.get("/health").json() == {"ok": True}

        # 未授权
        r = client.post("/hook", json={"text": SMS})
        assert r.status_code == 401, r.text

        # 正常解析记账
        r = client.post(
            "/hook",
            json={"text": SMS},
            headers={"Authorization": "Bearer test-secret"},
        )
        assert r.status_code == 200 and r.json()["ok"] and r.json()["inserted"] is True
        rows = db.list_transactions(days=30)
        assert len(rows) == 1
        assert rows[0]["amount"] == -58.0 and rows[0]["merchant"] == "瑞幸咖啡"
        assert rows[0]["source"] == "bank_sms"

        # 重复短信 → 指纹去重忽略
        r = client.post(
            "/hook",
            json={"text": SMS},
            headers={"Authorization": "Bearer test-secret"},
        )
        assert r.json()["ok"] and r.json()["inserted"] is False
        assert len(db.list_transactions(days=30)) == 1

        # 无法解析
        r = client.post(
            "/hook",
            json={"text": "今天天气不错"},
            headers={"Authorization": "Bearer test-secret"},
        )
        assert r.json()["ok"] is False and r.json()["reason"] == "unparsed"

        # 空内容
        r = client.post("/hook", json={}, headers={"Authorization": "Bearer test-secret"})
        assert r.status_code == 400

        print("✓ Webhook 端到端：认证/解析/记账/去重/异常处理 全部通过")
    finally:
        os.unlink(path)


if __name__ == "__main__":
    main()
