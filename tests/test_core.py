"""核心逻辑冒烟测试：银行短信解析 / 数据库 / 三来源导入 / 去重。"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db import DB
from parsers import parse_sms
from imports import parse_alipay_csv, parse_wechat_csv, parse_bank_statement


def test_parse_sms():
    cases = [
        ("【招商银行】您尾号1234的储蓄卡9月1日13:00消费人民币58.00元，商户名称：瑞幸咖啡",
         -58.00, "瑞幸咖啡", "1234"),
        ("【建设银行】您尾号5678的储蓄卡账户9月1日13:00消费支出人民币58.00元 商户：某某",
         -58.00, "某某", "5678"),
        ("微信支付：您尾号1234的卡9月1日13:00消费¥35.00，商户：美团",
         -35.00, "美团", "1234"),
        ("支付宝：9月1日13:00您尾号1234的卡消费人民币29.00元",
         -29.00, "", "1234"),
        ("【招商银行】您尾号1234的储蓄卡9月1日13:00收入人民币100.00元，摘要：工资",
         100.00, "", "1234"),
        ("【建设银行】您尾号5678的储蓄卡账户9月1日13:00退款入账人民币58.00元",
         58.00, "", "5678"),
    ]
    for text, amount, merchant, card in cases:
        r = parse_sms(text)
        assert r is not None, text
        assert r["amount"] == amount, (text, r)
        assert r["merchant"] == merchant, (text, r)
        assert r["card_last4"] == card, (text, r)
        assert r["ts"].startswith("20"), text
    assert parse_sms("今天天气不错") is None


def test_db_dedup_and_queries():
    from datetime import datetime, timedelta
    now = datetime.now()
    month = now.strftime("%Y-%m")
    today = now.strftime("%Y-%m-%d %H:%M")
    yesterday = (now - timedelta(days=1)).strftime("%Y-%m-%d %H:%M")
    # 用"今天"与"昨天"保证都在最近 30 天窗口内；月度统计用当前月
    tx = {"ts": today, "amount": -29.0, "merchant": "瑞幸",
          "category": "餐饮", "source": "alipay", "payment_method": "银行卡支付"}
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        path = f.name
    try:
        db = DB(path)
        ok, tid = db.add_transaction(tx)
        assert ok and tid == 1
        ok2, _ = db.add_transaction(tx)  # 指纹相同 → 重复
        assert not ok2
        db.add_transaction({"ts": yesterday, "amount": 88.0, "merchant": "红包",
                            "source": "wechat", "payment_method": "零钱"})
        assert len(db.list_transactions(days=30)) == 2
        # 跨来源去重：银行卡支付能匹配到，零钱支付不能
        cands = db.find_app_card_match(today[:10], -29.0)
        assert len(cands) == 1 and cands[0]["merchant"] == "瑞幸"
        assert len(db.find_app_card_match(today[:10], 88.0)) == 0
        expense, income, count = db.month_total(month)
        assert (expense, income, count) == (29.0, 88.0, 2)
        cats = {c["category"]: c["total"] for c in db.stats_by_category(month)}
        assert cats == {"餐饮": -29.0, "未分类": 88.0}
        assert db.delete_transaction(tid)
        assert len(db.list_transactions(days=30)) == 1
    finally:
        os.unlink(path)


ALIPAY_CSV = """支付宝交易明细表
交易时间,交易分类,交易对方,对方账号,商品说明,收/支,金额,收/付款方式,交易状态,交易订单号,商家订单号,备注
2024-08-01 12:30:00,餐饮美食,瑞幸咖啡,xxx@alipay.com,拿铁,支出,29.00,银行卡支付(尾号1234),交易成功,1001,,
2024-08-01 13:00:00,日用百货,天猫超市,xxx,洗衣液,支出,59.90,余额,交易成功,1002,,
2024-08-02 09:00:00,转账红包,张三,13800000000,红包,收入,88.00,余额,交易成功,1003,,
2024-08-03 10:00:00,投资理财,余额宝,xxx,转入收益,收入,0.15,余额宝,交易成功,1004,,
2024-08-04 11:00:00,餐饮美食,肯德基,xxx,套餐,支出,30.00,花呗,交易成功,1005,,
"""


def test_alipay_import():
    records, skipped, meta = parse_alipay_csv(ALIPAY_CSV.encode("utf-8"), include_card_payments=True)
    assert all(meta[f] for f in ("ts", "amount", "kind", "merchant"))
    assert len(records) == 5  # 银行卡支付行也被导入（默认 include_card_payments=True）
    assert all(r["source"] == "alipay" for r in records)
    by_merchant = {r["merchant"]: r["amount"] for r in records}
    assert by_merchant["瑞幸咖啡"] == -29.0 and by_merchant["张三"] == 88.0
    assert by_merchant["肯德基"] == -30.0
    records2, skipped2, _ = parse_alipay_csv(ALIPAY_CSV.encode("utf-8"), include_card_payments=False)
    assert len(records2) == 4 and skipped2["银行卡支付"] == 1


WECHAT_CSV = """微信支付账单明细
交易时间,交易类型,交易对方,商品,收/支,金额(元),支付方式,当前状态,交易单号,商户单号,备注
2024-08-01 12:30:00,商户消费,瑞幸咖啡,拿铁,支出,29.00,招商银行(1234),支付成功,2001,,
2024-08-01 18:00:00,商户消费,美团,外卖,支出,35.50,零钱,支付成功,2002,,
2024-08-02 08:00:00,转账,小王,还款,收入,200.00,零钱,已收钱,2003,,
2024-08-03 09:00:00,商户消费,京东,退款,支出,-29.00,零钱,已全额退款,2004,,
"""


def test_wechat_import():
    records, skipped, meta = parse_wechat_csv(WECHAT_CSV.encode("utf-8"), include_card_payments=True)
    assert all(meta[f] for f in ("ts", "amount", "kind", "merchant"))
    assert len(records) == 3  # 银行卡支付导入，退款行跳过
    assert skipped["非收支/异常状态"] == 1
    assert {r["merchant"]: r["amount"] for r in records} == {
        "瑞幸咖啡": -29.0, "美团": -35.5, "小王": 200.0}


BANK_CSV = """交易时间,交易类型,收/支,交易金额,交易对手,交易备注
2024-08-01 12:31:00,消费,支出,29.00,财付通-瑞幸咖啡,支付宝-瑞幸咖啡
2024-08-01 13:00:00,消费,支出,59.90,支付宝-天猫超市,余额支付
2024-08-02 09:00:00,转账,收入,500.00,张三,转账
2024-08-03 10:00:00,利息,收入,0.15,利息,结息
2024-08-04 11:00:00,ATM取现,支出,300.00,ATM,取现
"""


def test_bank_import():
    records, skipped, meta = parse_bank_statement(BANK_CSV.encode("utf-8"), include_card_payments=True)
    assert meta["ts"] and meta["amount"] and meta["kind"]
    assert len(records) == 5
    assert {r["merchant"]: r["amount"] for r in records} == {
        "财付通-瑞幸咖啡": -29.0, "支付宝-天猫超市": -59.90,
        "张三": 500.0, "利息": 0.15, "ATM": -300.0}


if __name__ == "__main__":
    test_parse_sms(); print("✓ 银行短信解析")
    test_db_dedup_and_queries(); print("✓ 数据库去重/查询/跨来源匹配")
    test_alipay_import(); print("✓ 支付宝导入")
    test_wechat_import(); print("✓ 微信导入")
    test_bank_import(); print("✓ 银行流水导入")
    print("\n全部通过 🎉")
