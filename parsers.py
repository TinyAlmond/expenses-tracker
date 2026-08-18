"""银行动帐短信解析（用于可选的 Webhook 实时链路）。

输出: dict(ts, amount, merchant, card_last4, source='bank_sms')
金额约定: 负数=支出, 正数=收入
"""
import re
from datetime import datetime

CARD_PAT = re.compile(r"尾号(\d{4})")
TIME_PAT = re.compile(
    r"(?P<M>\d{1,2})月(?P<D>\d{1,2})日\s*(?P<h>\d{1,2})[:：时](?P<m>\d{1,2})分?"
)
DATETIME_PAT = re.compile(
    r"(?P<Y>20\d{2})[-/年](?P<M>\d{1,2})[-/月](?P<D>\d{1,2})日?\s*"
    r"(?P<h>\d{1,2})[:：](?P<m>\d{1,2})"
)
AMOUNT_PAT = re.compile(r"(?:人民币|￥|¥)\s*([\d,]+\.\d{2})")
AMOUNT2_PAT = re.compile(r"([\d,]+\.\d{2})\s*元")
POSITIVE_PAT = re.compile(r"(收入|入账|退款|转入|利息|报销|收款|工资|红利)")
MERCHANT_PAT = re.compile(
    r"(?:商户名称|商户|交易对方|对方|商家|消费于|收款方)[:：]?\s*([^\s,，。;；]+)"
)


def _to_float(s):
    return float(s.replace(",", ""))


def parse_sms(text):
    """解析一条银行动帐短信。解析失败返回 None。"""
    text = (text or "").strip()
    if not text:
        return None

    m = DATETIME_PAT.search(text)
    if m:
        ts = datetime(
            int(m.group("Y")), int(m.group("M")), int(m.group("D")),
            int(m.group("h")), int(m.group("m")),
        ).strftime("%Y-%m-%d %H:%M")
    else:
        m = TIME_PAT.search(text)
        if not m:
            return None
        now = datetime.now()
        year = now.year
        if int(m.group("M")) > now.month:  # 跨年
            year -= 1
        ts = datetime(year, int(m.group("M")), int(m.group("D")),
                      int(m.group("h")), int(m.group("m"))).strftime("%Y-%m-%d %H:%M")

    m = AMOUNT_PAT.search(text)
    if not m:
        m = AMOUNT2_PAT.search(text)
    if not m:
        return None
    amount = abs(_to_float(m.group(1)))

    sign = -1.0 if not POSITIVE_PAT.search(text) else 1.0

    card = CARD_PAT.search(text)
    merchant = MERCHANT_PAT.search(text)

    return {
        "ts": ts,
        "amount": sign * amount,
        "merchant": merchant.group(1) if merchant else "",
        "card_last4": card.group(1) if card else "",
        "source": "bank_sms",
    }
