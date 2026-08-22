"""Discord bot：记账命令 + 通知。"""
import datetime as _dt
import logging
import re

import discord
from discord import app_commands

from chat import Chat
from config import Config
from db import DB
from imports import PARSERS

log = logging.getLogger("bot")


async def notify(bot, cfg: Config, text: str):
    """把消息发到配置的频道（webhook 触发时用）。"""
    if not cfg.channel_id:
        return
    ch = bot.get_channel(int(cfg.channel_id))
    if ch:
        try:
            await ch.send(text)
        except Exception as e:
            log.warning("通知发送失败: %s", e)


def create_bot(cfg: Config, db: DB):
    intents = discord.Intents.default()
    intents.message_content = True  # 需要读取普通消息内容
    bot = discord.Client(intents=intents)
    tree = app_commands.CommandTree(bot)

    # 初始化对话模块（没有 API key 则跳过，仅保留斜杠命令）
    chat = None
    if cfg.deepseek_api_key:
        chat = Chat(api_key=cfg.deepseek_api_key, db=db, base_url=cfg.deepseek_base_url)
        log.info("自然语言对话已启用（DeepSeek API）")
    else:
        log.warning("DEEPSEEK_API_KEY 未配置，自然语言对话不可用，仅支持斜杠命令")

    def allowed(interaction: discord.Interaction) -> bool:
        return interaction.user.id in cfg.allowed_user_ids

    async def deny(interaction: discord.Interaction):
        await interaction.response.send_message("⛔ 你没有使用权限", ephemeral=True)

    @bot.event
    async def on_ready():
        log.info("Bot 已登录: %s", bot.user)
        if cfg.guild_id:
            guild = discord.Object(id=int(cfg.guild_id))
            tree.copy_global_to(guild=guild)
            await tree.sync(guild=guild)
            log.info("已同步斜杠命令到服务器 %s", cfg.guild_id)
        else:
            await tree.sync()
            log.info("已同步全局命令（生效可能需要几分钟）")

    @tree.command(name="add", description="手动记一笔（正数=支出，负数=收入）")
    @app_commands.describe(amount="金额（元）", merchant="商户/用途", category="分类，默认未分类", note="备注，可选")
    async def cmd_add(interaction: discord.Interaction, amount: float, merchant: str,
                      category: str = "未分类", note: str = ""):
        if not allowed(interaction):
            return await deny(interaction)
        if amount == 0:
            return await interaction.response.send_message("金额不能为 0", ephemeral=True)
        tx = {
            "ts": _dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "amount": -amount,  # 正数输入=支出(存负数)，负数输入=收入(存正数)
            "merchant": merchant,
            "category": category,
            "source": "manual",
            "note": note,
        }
        inserted, tx_id = db.add_transaction(tx)
        if inserted:
            await interaction.response.send_message(
                f"✅ 已记账 #{tx_id}: {-amount:+.2f}元 {merchant} [{category}]"
            )
        else:
            await interaction.response.send_message("❌ 插入失败（疑似重复）", ephemeral=True)

    @tree.command(name="list", description="查看最近记录")
    @app_commands.describe(days="最近几天，默认 7", category="按分类过滤（可选）", limit="最多显示条数，默认 20")
    async def cmd_list(interaction: discord.Interaction, days: int = 7,
                       category: str = "", limit: int = 20):
        if not allowed(interaction):
            return await deny(interaction)
        rows = db.list_transactions(days=days, category=category or None, limit=limit)
        if not rows:
            return await interaction.response.send_message(f"📭 最近 {days} 天没有记录")
        lines = [
            f"`#{r['id']:>4}` {r['ts'][5:]}  {r['amount']:+.2f}元  "
            f"{r['merchant']}  [{r['category']}]  ({r['source']})"
            for r in rows
        ]
        embed = discord.Embed(
            title=f"最近 {days} 天共 {len(rows)} 条",
            description="\n".join(lines)[:4000],
            color=0x57F287,
        )
        await interaction.response.send_message(embed=embed)

    @tree.command(name="stats", description="月度收支统计")
    @app_commands.describe(month="格式 YYYY-MM，默认本月")
    async def cmd_stats(interaction: discord.Interaction, month: str = ""):
        if not allowed(interaction):
            return await deny(interaction)
        if not month:
            month = _dt.datetime.now().strftime("%Y-%m")
        if not re.fullmatch(r"\d{4}-\d{2}", month):
            return await interaction.response.send_message(
                "月份格式应为 YYYY-MM，例如 2024-08", ephemeral=True
            )
        expense, income, count = db.month_total(month)
        cats = db.stats_by_category(month)
        lines = [f"总支出: **{expense:.2f}元**  总收入: **{income:.2f}元**  （共 {count} 笔）", ""]
        lines += [f"**{c['category']}**: {c['total']:+.2f}元 ({c['count']}笔)" for c in cats]
        embed = discord.Embed(title=f"{month} 统计", description="\n".join(lines), color=0x5865F2)
        await interaction.response.send_message(embed=embed)

    @tree.command(name="remove", description="删除一条记录")
    @app_commands.describe(id="记录编号（/list 里 # 后面的数字）")
    async def cmd_remove(interaction: discord.Interaction, id: int):
        if not allowed(interaction):
            return await deny(interaction)
        if db.delete_transaction(id):
            await interaction.response.send_message(f"🗑️ 已删除 #{id}")
        else:
            await interaction.response.send_message(f"❌ 找不到 #{id}", ephemeral=True)

    @tree.command(name="import", description="导入账单 CSV（支付宝/微信/银行流水）")
    @app_commands.choices(kind=[
        app_commands.Choice(name="支付宝", value="alipay"),
        app_commands.Choice(name="微信", value="wechat"),
        app_commands.Choice(name="银行流水", value="bank"),
    ])
    @app_commands.describe(kind="账单类型", attachment="账单 CSV 文件")
    async def cmd_import(interaction: discord.Interaction, kind: str, attachment: discord.Attachment):
        if not allowed(interaction):
            return await deny(interaction)
        await interaction.response.defer()
        data = await attachment.read()
        records, skipped, meta = PARSERS[kind](
            data, include_card_payments=cfg.import_include_card_payments
        )
        if skipped.get("no_header"):
            return await interaction.followup.send(
                "❌ 没识别出表头（需要包含「交易时间/金额/收-支」等列）。\n"
                "银行流水请先导出 CSV/TSV 格式；若字段名不同，可能需要调整 imports.py 里的字段映射。"
            )
        inserted = dup = 0
        used = set()
        for rec in records:
            if kind == "bank":
                # 与支付宝/微信中"走银行卡支付"的记录去重（±1 天、同金额）
                cands = db.find_app_card_match(rec["ts"][:10], rec["amount"])
                matched = next((c for c in cands if c["id"] not in used), None)
                if matched:
                    used.add(matched["id"])
                    skipped["与支付宝/微信重复"] = skipped.get("与支付宝/微信重复", 0) + 1
                    continue
            ok, _ = db.add_transaction(rec)
            if ok:
                inserted += 1
            else:
                dup += 1
        lines = [f"✅ 导入完成：新增 **{inserted}** 笔，重复忽略 {dup} 笔"]
        parts = "，".join(f"{k} {v} 笔" for k, v in skipped.items() if v)
        if parts:
            lines.append(f"跳过：{parts}")
        field_info = "  ".join(f"{k}={'✓' if v else '✗'}" for k, v in meta.items())
        lines.append(f"识别字段：{field_info}")
        await interaction.followup.send("\n".join(lines))

    @tree.command(name="help", description="查看所有命令说明")
    async def cmd_help(interaction: discord.Interaction):
        if not allowed(interaction):
            return await deny(interaction)
        text = (
            "`/add 金额 商户 [分类] [备注]` 手动记一笔（正数=支出，负数=收入）\n"
            "`/list [天数] [分类] [条数]` 查看最近记录\n"
            "`/stats [YYYY-MM]` 月度收支统计\n"
            "`/remove 编号` 删除一条记录\n"
            "`/import 类型 附件` 导入支付宝/微信/银行流水 CSV\n"
            "`/help` 本帮助"
        )
        embed = discord.Embed(title="📒 记账助手命令", description=text, color=0x57F287)
        await interaction.response.send_message(embed=embed)

    @bot.event
    async def on_message(message: discord.Message):
        # 忽略 bot 自己的消息
        if message.author.bot:
            return
        # 只允许指定用户
        if message.author.id not in cfg.allowed_user_ids:
            return
        # 没有对话模块则忽略
        if chat is None:
            return
        # 只响应 DM 或 @bot 的消息（不干扰群聊正常对话）
        is_dm = isinstance(message.channel, discord.DMChannel)
        is_mention = bot.user in message.mentions if bot.user else False
        if not is_dm and not is_mention:
            return
        # 去掉 @bot 的 mention 部分，取纯文本
        text = message.content
        if is_mention and bot.user:
            text = text.replace(f"<@{bot.user.id}>", "").replace(f"<@!{bot.user.id}>", "").strip()
        if not text:
            return
        async with message.channel.typing():
            reply = await chat.handle(message.author.id, text)
        # Discord 单条消息上限 2000 字符
        for i in range(0, len(reply), 2000):
            await message.reply(reply[i:i + 2000], mention_author=False)

    return bot
