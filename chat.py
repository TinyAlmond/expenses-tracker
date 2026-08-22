"""自然语言对话记账：DeepSeek API function calling。"""
import datetime as _dt
import json
import logging
from collections import defaultdict

from openai import AsyncOpenAI

from db import DB

log = logging.getLogger("chat")

SYSTEM_PROMPT = """\
你是一个私人记账助手。用户会用自然语言告诉你消费或收入，你负责理解并调用工具记账。

规则：
- 用户说的金额默认是支出（存为负数），除非明确说"收入/工资/转入/退款"
- 自动推断分类：餐饮、交通、购物、娱乐、住房、医疗、教育、日用、社交、通讯、宠物、其他
- 商户名取用户提到的店名/品牌/用途，没有就填概括词（如"午饭"）
- 回复简洁，确认记账结果即可，不要啰嗦
- 用户问账单、统计时调用查询工具
- 如果用户的消息和记账无关（闲聊），正常简短回复，不要调用工具
- 当前时间：{now}
"""

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "add_transaction",
            "description": "记一笔交易（支出或收入）",
            "parameters": {
                "type": "object",
                "properties": {
                    "amount": {
                        "type": "number",
                        "description": "金额，支出为负数，收入为正数",
                    },
                    "merchant": {
                        "type": "string",
                        "description": "商户/用途，如'麻辣烫'、'滴滴打车'",
                    },
                    "category": {
                        "type": "string",
                        "description": "分类：餐饮/交通/购物/娱乐/住房/医疗/教育/日用/社交/通讯/宠物/其他",
                    },
                    "note": {
                        "type": "string",
                        "description": "备注（可选）",
                    },
                },
                "required": ["amount", "merchant", "category"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_transactions",
            "description": "查看最近的交易记录",
            "parameters": {
                "type": "object",
                "properties": {
                    "days": {
                        "type": "integer",
                        "description": "查最近几天，默认 7",
                    },
                    "category": {
                        "type": "string",
                        "description": "按分类过滤（可选）",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "最多返回条数，默认 20",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "month_stats",
            "description": "查看某月收支统计",
            "parameters": {
                "type": "object",
                "properties": {
                    "month": {
                        "type": "string",
                        "description": "月份，格式 YYYY-MM，默认本月",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_transaction",
            "description": "删除一条记录",
            "parameters": {
                "type": "object",
                "properties": {
                    "id": {
                        "type": "integer",
                        "description": "记录编号",
                    },
                },
                "required": ["id"],
            },
        },
    },
]

MAX_HISTORY = 20  # 每用户保留最近 N 轮对话


class Chat:
    def __init__(self, api_key: str, db: DB, base_url: str = "https://api.deepseek.com/v1"):
        self.client = AsyncOpenAI(api_key=api_key, base_url=base_url)
        self.db = db
        self._history: dict[int, list[dict]] = defaultdict(list)

    def _exec_tool(self, name: str, args: dict) -> str:
        """执行工具调用，返回 JSON 结果字符串。"""
        if name == "add_transaction":
            tx = {
                "ts": _dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                "amount": float(args["amount"]),
                "merchant": args.get("merchant", ""),
                "category": args.get("category", "未分类"),
                "source": "chat",
                "note": args.get("note", ""),
            }
            inserted, tx_id = self.db.add_transaction(tx)
            if inserted:
                return json.dumps({"ok": True, "id": tx_id, "amount": tx["amount"],
                                   "merchant": tx["merchant"], "category": tx["category"]})
            return json.dumps({"ok": False, "reason": "重复记录"})

        if name == "list_transactions":
            rows = self.db.list_transactions(
                days=args.get("days", 7),
                category=args.get("category") or None,
                limit=args.get("limit", 20),
            )
            return json.dumps(rows, ensure_ascii=False)

        if name == "month_stats":
            month = args.get("month") or _dt.datetime.now().strftime("%Y-%m")
            expense, income, count = self.db.month_total(month)
            cats = self.db.stats_by_category(month)
            return json.dumps({
                "month": month, "expense": expense, "income": income,
                "count": count, "by_category": cats,
            }, ensure_ascii=False)

        if name == "delete_transaction":
            ok = self.db.delete_transaction(int(args["id"]))
            return json.dumps({"ok": ok})

        return json.dumps({"error": f"unknown tool: {name}"})

    async def handle(self, user_id: int, text: str) -> str:
        """处理一条用户消息，返回助手回复文本。"""
        history = self._history[user_id]

        history.append({"role": "user", "content": text})

        # 裁剪历史
        if len(history) > MAX_HISTORY * 2:
            history[:] = history[-MAX_HISTORY * 2:]

        system = SYSTEM_PROMPT.format(now=_dt.datetime.now().strftime("%Y-%m-%d %H:%M %A"))
        messages = [{"role": "system", "content": system}] + history

        try:
            response = await self.client.chat.completions.create(
                model="deepseek-chat",
                messages=messages,
                tools=TOOLS,
                tool_choice="auto",
            )
        except Exception as e:
            log.error("DeepSeek API 调用失败: %s", e)
            return f"AI 服务暂时不可用：{e}"

        msg = response.choices[0].message

        # 处理工具调用（可能多轮）
        while msg.tool_calls:
            history.append(msg.model_dump(exclude_none=True))
            for call in msg.tool_calls:
                try:
                    args = json.loads(call.function.arguments)
                except json.JSONDecodeError:
                    args = {}
                result = self._exec_tool(call.function.name, args)
                history.append({
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": result,
                })
            messages = [{"role": "system", "content": system}] + history
            try:
                response = await self.client.chat.completions.create(
                    model="deepseek-chat",
                    messages=messages,
                    tools=TOOLS,
                    tool_choice="auto",
                )
            except Exception as e:
                log.error("DeepSeek API 调用失败: %s", e)
                return f"AI 服务暂时不可用：{e}"
            msg = response.choices[0].message

        reply = msg.content or "（无回复）"
        history.append({"role": "assistant", "content": reply})
        return reply
