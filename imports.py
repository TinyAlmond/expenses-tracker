"""支付宝 / 微信 / 银行流水 账单解析与导入。

所有解析函数返回 (records, skipped, meta)：
  records: 可直接交给 DB.add_transaction 的 dict 列表
  skipped: 跳过原因统计 dict
  meta:    识别到的字段映射，用于在 Discord 里汇报
"""
import csv
import io
import re

from db import fingerprint

CARD_PAT = re.compile(r"(银行卡|信用卡|储蓄卡|借记卡|银行|尾号\s*\d{4})")
KIND_EXPENSE_PAT = re.compile(r"(支出|消费|付款|转账支出|取现|扣款)")
KIND_INCOME_PAT = re.compile(r"(收入|入账|退款|转入|利息|报销|收款|工资|红利)")
SKIP_STATUS_PAT = re.compile(r"(退款|失败|关闭|取消|不计收支|中性)")


def _decode(data):
    for enc in ("utf-8-sig", "gb18030", "utf-8"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _rows(text, delimiter=None):
    if delimiter is None:
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",\t;")
            delimiter = dialect.delimiter
        except csv.Error:
            delimiter = ","
    return list(csv.reader(io.StringIO(text), delimiter=delimiter))


def _strip(v):
    return (v or "").strip()


def _to_amount(s):
    if s is None:
        return None
    s = str(s).replace(",", "").replace("¥", "").replace("￥", "").replace("元", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def _normalize_ts(s):
    """把各种时间格式归一为 'YYYY-MM-DD HH:MM' 或 'YYYY-MM-DD'。"""
    s = _strip(s)
    s = s.replace("/", "-").replace("年", "-").replace("月", "-").replace("日", "")
    s = re.sub(r"\s+", " ", s)
    return s[:16]


def _find_header(rows, keywords):
    for i, row in enumerate(rows):
        cells = [_strip(c) for c in row]
        if cells and any(k in " ".join(cells) for k in keywords) and len(cells) >= 3:
            return i, {c: idx for idx, c in enumerate(cells) if c}
    return None, None


# ---------------- 支付宝 ----------------

ALIPAY_HEADER_KEYWORDS = ("交易时间", "收/支")
ALIPAY_COLS = {
    "交易时间": "ts",
    "交易分类": "category",
    "交易对方": "merchant",
    "商品说明": "note",
    "收/支": "kind",
    "金额": "amount",
    "收/付款方式": "method",
    "交易状态": "status",
}


def parse_alipay_csv(data, include_card_payments=True):
    text = _decode(data)
    rows = _rows(text)
    header_idx, header = _find_header(rows, ALIPAY_HEADER_KEYWORDS)
    if header_idx is None:
        return [], {"no_header": True}, {}
    col = {}
    for name, field in ALIPAY_COLS.items():
        if name in header:
            col[field] = header[name]

    def g(row, f):
        return row[col[f]] if f in col and col[f] < len(row) else ""

    records, skipped = [], {"银行卡支付": 0, "非收支/异常状态": 0, "金额缺失": 0}
    for row in rows[header_idx + 1:]:
        if len(row) < 3 or not any(_strip(c) for c in row):
            continue
        kind = _strip(g(row, "kind"))
        if kind not in ("支出", "收入"):
            skipped["非收支/异常状态"] += 1
            continue
        status = _strip(g(row, "status"))
        if status and SKIP_STATUS_PAT.search(status):
            skipped["非收支/异常状态"] += 1
            continue
        amount = _to_amount(g(row, "amount"))
        if amount is None or amount == 0:
            skipped["金额缺失"] += 1
            continue
        method = _strip(g(row, "method"))
        if not include_card_payments and method and CARD_PAT.search(method):
            skipped["银行卡支付"] += 1
            continue
        ts = _normalize_ts(g(row, "ts"))
        merchant = _strip(g(row, "merchant")) or "未知"
        records.append({
            "ts": ts,
            "amount": -amount if kind == "支出" else amount,
            "merchant": merchant,
            "category": _strip(g(row, "category")) or "未分类",
            "source": "alipay",
            "payment_method": method,
            "note": _strip(g(row, "note")),
            "fingerprint": fingerprint("alipay", ts, amount, merchant),
        })
    meta = {f: (f in col) for f in ("ts", "amount", "kind", "merchant")}
    return records, skipped, meta


# ---------------- 微信 ----------------

WECHAT_HEADER_KEYWORDS = ("交易时间", "收/支")
WECHAT_COLS = {
    "交易时间": "ts",
    "交易类型": "tx_type",
    "交易对方": "merchant",
    "商品": "note",
    "收/支": "kind",
    "金额(元)": "amount",
    "支付方式": "method",
    "当前状态": "status",
}


def parse_wechat_csv(data, include_card_payments=True):
    text = _decode(data)
    rows = _rows(text)
    header_idx, header = _find_header(rows, WECHAT_HEADER_KEYWORDS)
    if header_idx is None:
        return [], {"no_header": True}, {}
    col = {}
    for name, field in WECHAT_COLS.items():
        if name in header:
            col[field] = header[name]

    def g(row, f):
        return row[col[f]] if f in col and col[f] < len(row) else ""

    records, skipped = [], {"银行卡支付": 0, "非收支/异常状态": 0, "金额缺失": 0}
    for row in rows[header_idx + 1:]:
        if len(row) < 3 or not any(_strip(c) for c in row):
            continue
        kind = _strip(g(row, "kind"))
        if kind not in ("收入", "支出"):
            skipped["非收支/异常状态"] += 1
            continue
        status = _strip(g(row, "status"))
        if status and SKIP_STATUS_PAT.search(status):
            skipped["非收支/异常状态"] += 1
            continue
        amount = _to_amount(g(row, "amount"))
        if amount is None or amount == 0:
            skipped["金额缺失"] += 1
            continue
        method = _strip(g(row, "method"))
        if not include_card_payments and method and CARD_PAT.search(method):
            skipped["银行卡支付"] += 1
            continue
        ts = _normalize_ts(g(row, "ts"))
        merchant = _strip(g(row, "merchant")) or "未知"
        records.append({
            "ts": ts,
            "amount": -amount if kind == "支出" else amount,
            "merchant": merchant,
            "category": "未分类",
            "source": "wechat",
            "payment_method": method,
            "note": _strip(g(row, "note")),
            "fingerprint": fingerprint("wechat", ts, amount, merchant),
        })
    meta = {f: (f in col) for f in ("ts", "amount", "kind", "merchant")}
    return records, skipped, meta


# ---------------- 银行流水 ----------------

BANK_HEADER_KEYWORDS = ("交易时间", "交易日期", "日期", "交易金额", "金额")
BANK_COL_SYNONYMS = {
    "ts": ("交易时间", "交易日期", "记账日期", "日期", "交易日期时间"),
    "amount": ("交易金额", "金额(元)", "金额", "发生额", "交易额"),
    "kind": ("收/支", "收支", "收支类型", "交易类型", "借贷标志", "收支标志"),
    "merchant": ("交易对手", "交易对方", "对方", "对方户名", "商户", "收款方", "付款方"),
    "note": ("交易备注", "备注", "摘要", "交易描述", "用途", "附言"),
}


def parse_bank_statement(data, include_card_payments=True):
    """银行流水通用解析：按表头字段名匹配（可调 BANK_COL_SYNONYMS 适配自家银行）。"""
    text = _decode(data)
    rows = _rows(text)
    header_idx, header = _find_header(rows, BANK_HEADER_KEYWORDS)
    if header_idx is None:
        return [], {"no_header": True}, {}
    col = {}
    for field, names in BANK_COL_SYNONYMS.items():
        for name in names:
            if name in header:
                col[field] = header[name]
                break
    if "ts" not in col or "amount" not in col:
        return [], {"no_header": True}, {}

    def g(row, f):
        return row[col[f]] if f in col and col[f] < len(row) else ""

    records, skipped = [], {"非收支": 0, "金额缺失": 0, "无表头": 0}
    for row in rows[header_idx + 1:]:
        if len(row) < 2 or not any(_strip(c) for c in row):
            continue
        raw = _to_amount(g(row, "amount"))
        if raw is None or raw == 0:
            skipped["金额缺失"] += 1
            continue
        kind_raw = _strip(g(row, "kind"))
        if kind_raw and not (
            KIND_EXPENSE_PAT.search(kind_raw) or KIND_INCOME_PAT.search(kind_raw)
        ):
            skipped["非收支"] += 1
            continue
        # 符号规则：负数=支出；正数看收支类型，无类型默认支出
        if raw < 0:
            amount = raw
        else:
            amount = raw if KIND_INCOME_PAT.search(kind_raw) else -raw

        ts = _normalize_ts(g(row, "ts"))
        merchant = _strip(g(row, "merchant")) or _strip(g(row, "note")) or "未知"
        records.append({
            "ts": ts,
            "amount": amount,
            "merchant": merchant,
            "category": "未分类",
            "source": "bank_statement",
            "payment_method": "银行卡",
            "note": _strip(g(row, "note")),
            "fingerprint": fingerprint("bank_statement", ts, amount, merchant),
        })
    meta = {f: (f in col) for f in ("ts", "amount", "kind", "merchant")}
    return records, skipped, meta


PARSERS = {
    "alipay": parse_alipay_csv,
    "wechat": parse_wechat_csv,
    "bank": parse_bank_statement,
}
