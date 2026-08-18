"""SQLite 数据层：交易记录 + 指纹去重。"""
import hashlib
import sqlite3
import threading
from datetime import datetime, timedelta

# 金额约定：负数 = 支出，正数 = 收入


def fingerprint(source, ts, amount, merchant):
    """去重指纹：来源 + 时间 + 金额 + 商户，归一化后取 sha1。"""
    norm = (merchant or "").strip()
    h = hashlib.sha1()
    h.update(f"{source}|{ts}|{amount:.2f}|{norm}".encode("utf-8"))
    return h.hexdigest()


SCHEMA = """
CREATE TABLE IF NOT EXISTS transactions (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    ts             TEXT    NOT NULL,            -- 'YYYY-MM-DD HH:MM' 交易时间
    amount         REAL    NOT NULL,            -- 负数=支出, 正数=收入
    merchant       TEXT    NOT NULL DEFAULT '',
    category       TEXT    NOT NULL DEFAULT '未分类',
    source         TEXT    NOT NULL,            -- bank_sms | alipay | wechat | manual
    card_last4     TEXT    NOT NULL DEFAULT '', -- 银行卡尾号4位
    payment_method TEXT    NOT NULL DEFAULT '', -- 银行卡/余额/花呗/零钱...
    note           TEXT    NOT NULL DEFAULT '',
    fingerprint    TEXT    UNIQUE,
    created_at     TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_tx_ts ON transactions(ts);
CREATE INDEX IF NOT EXISTS idx_tx_fp ON transactions(fingerprint);
"""


class DB:
    def __init__(self, path):
        self._lock = threading.Lock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self._lock:
            self.conn.executescript(SCHEMA)
            self.conn.commit()

    def add_transaction(self, tx):
        """插入一笔交易。返回 (是否新插入, id)；指纹重复时返回 (False, None)。"""
        ts = tx.get("ts") or datetime.now().strftime("%Y-%m-%d %H:%M")
        fp = tx.get("fingerprint") or fingerprint(
            tx.get("source", "manual"), ts, float(tx.get("amount", 0)), tx.get("merchant", "")
        )
        row = (
            ts,
            float(tx["amount"]),
            tx.get("merchant", ""),
            tx.get("category", "未分类"),
            tx.get("source", "manual"),
            tx.get("card_last4", ""),
            tx.get("payment_method", ""),
            tx.get("note", ""),
            fp,
        )
        with self._lock:
            try:
                cur = self.conn.execute(
                    """INSERT INTO transactions
                       (ts, amount, merchant, category, source,
                        card_last4, payment_method, note, fingerprint)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    row,
                )
                self.conn.commit()
                return True, cur.lastrowid
            except sqlite3.IntegrityError:
                return False, None

    def list_transactions(self, days=7, category=None, limit=20):
        sql = "SELECT * FROM transactions WHERE ts >= datetime('now','localtime', ?)"
        params = [f"-{int(days)} days"]
        if category:
            sql += " AND category = ?"
            params.append(category)
        sql += " ORDER BY ts DESC, id DESC LIMIT ?"
        params.append(int(limit))
        with self._lock:
            return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def stats_by_category(self, month):
        """某月按分类汇总。month 形如 '2024-08'。返回 [(category, total, count), ...]。"""
        sql = """SELECT category, SUM(amount) AS total, COUNT(*) AS count
                 FROM transactions WHERE strftime('%Y-%m', ts) = ?
                 GROUP BY category ORDER BY total ASC"""
        with self._lock:
            return [dict(r) for r in self.conn.execute(sql, (month,)).fetchall()]

    def month_total(self, month):
        """某月总支出、总收入、笔数。"""
        sql = "SELECT amount FROM transactions WHERE strftime('%Y-%m', ts) = ?"
        with self._lock:
            rows = self.conn.execute(sql, (month,)).fetchall()
        expense = sum(r["amount"] for r in rows if r["amount"] < 0)
        income = sum(r["amount"] for r in rows if r["amount"] > 0)
        return -expense, income, len(rows)

    def delete_transaction(self, tx_id):
        with self._lock:
            cur = self.conn.execute("DELETE FROM transactions WHERE id = ?", (tx_id,))
            self.conn.commit()
            return cur.rowcount > 0

    def find_app_card_match(self, date10, amount):
        """在支付宝/微信记录中找 ±1 天内、同金额、走银行卡支付的行（银行流水导入时去重用）。"""
        d = datetime.strptime(date10, "%Y-%m-%d")
        lo = (d - timedelta(days=1)).strftime("%Y-%m-%d")
        hi = (d + timedelta(days=1)).strftime("%Y-%m-%d")
        sql = """SELECT * FROM transactions
                 WHERE source IN ('alipay', 'wechat')
                   AND ts >= ? AND ts < ?
                   AND (payment_method LIKE '%银行%' OR payment_method LIKE '%信用卡%')
                   AND ABS(amount) = ABS(?)"""
        with self._lock:
            return [dict(r) for r in self.conn.execute(sql, (lo, hi, amount)).fetchall()]
