"""配置加载：支持 .env（key=value 或 key: value）与环境变量。"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
ENV_FILE = BASE_DIR / ".env"


def _load_dotenv(path=ENV_FILE):
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        for sep in ("=", ":"):
            if sep in line:
                key, _, val = line.partition(sep)
                key = key.strip()
                val = val.strip()
                if key:
                    os.environ.setdefault(key, val)
                break


def _get(name, default=""):
    return os.environ.get(name, default)


class Config:
    """集中读取所有配置项。"""

    def __init__(self):
        self.discord_token = _get("discord_bot_token") or _get("DISCORD_BOT_TOKEN")
        self.guild_id = _get("guild_id", "").strip()
        self.channel_id = _get("channel_id", "").strip()
        self.webhook_secret = _get("webhook_secret", "").strip()
        self.webhook_port = int(_get("WEBHOOK_PORT", "8080") or "8080")
        self.db_path = _get("DB_PATH", str(BASE_DIR / "expenses.db"))
        self.import_include_card_payments = (
            _get("IMPORT_INCLUDE_CARD_PAYMENTS", "1").strip() == "1"
        )
        self.deepseek_api_key = _get("DEEPSEEK_API_KEY", "").strip()
        self.deepseek_base_url = (
            _get("DEEPSEEK_BASE_URL", "").strip() or "https://api.deepseek.com/v1"
        )

        ids = []
        for k in ("user_id_me", "user_id_longlong"):
            v = _get(k, "").strip()
            if v.isdigit():
                ids.append(int(v))
        extra = _get("ALLOWED_USER_IDS", "").strip()
        if extra:
            ids.extend(int(x) for x in extra.replace(",", " ").split() if x.isdigit())
        self.allowed_user_ids = set(ids)

    @classmethod
    def load(cls):
        _load_dotenv()
        return cls()
