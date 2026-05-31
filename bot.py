"""
User-facing bot — fully advanced UI & features.
"""
import asyncio
import logging
import os
import time
import warnings
from datetime import datetime, timezone

warnings.filterwarnings("ignore", category=UserWarning)

from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardRemove
)
from telegram.ext import (
    Application, CallbackQueryHandler, CommandHandler,
    MessageHandler, ContextTypes, ConversationHandler, filters,
)

import database as db
import userbot
import gmail_checker
from config import (
    BOT_TOKEN, WELCOME_IMAGE, QR_IMAGE, UPI_ID, PLANS,
    ADMIN_USERNAME, FREE_DM_LIMIT, ADMIN_TG_ID, FREE_ACCEPT_LIMIT
)

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(name)

_progress_msg_ids: dict[int, int] = {}
_progress_last_edit: dict[int, float] = {}
_campaign_start_times: dict[int, float] = {}

DIVIDER = "─" * 22


def _build_progress_bar(sent: int, total: int, bar_len: int = 18) -> str:
    if total == 0:
        return "░" * bar_len
    filled = round(bar_len * sent / total)
    return "█" * filled + "░" * (bar_len - filled)


def _stop_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⛔ Stop Campaign", callback_data="cb_stop_campaign")],
    ])


# ── Conversation states ───────────────────────────────────────────────────────
(
    ADD_PHONE, ADD_CODE, ADD_2FA,
    SET_MSG_COLLECT,
    PAY_UTR,
    GIFT_CODE_INPUT,
    PAY_UTR_AUTO,
    AP_CHANNEL_INPUT,
    AP_COUNT_INPUT,
) = range(9)


# ── Keyboards ─────────────────────────────────────────────────────────────────
# Cache of custom buttons added by admin — refreshed on startup and after admin changes
_EXTRA_BUTTONS: list = []


async def reload_custom_buttons():
    """Fetch custom buttons from DB and update the in-memory cache."""
    global _EXTRA_BUTTONS
    _EXTRA_BUTTONS = await db.get_custom_buttons()


def main_menu_kb():
    rows = [
        [InlineKeyboardButton("🚀 Start Mass DM Campaign", callback_data="cb_campaign")],
        [InlineKeyboardButton("✉️ Set Message", callback_data="cb_setmsg"),
         InlineKeyboardButton("📋 Preview Message", callback_data="cb_previewmsg")],
        [InlineKeyboardButton("📊 My Stats", callback_data="cb_stats"),
         InlineKeyboardButton("👤 My Account", callback_data="cb_myaccount")],
        [InlineKeyboardButton("👑 Go VIP Premium", callback_data="cb_premium"),
         InlineKeyboardButton("🎁 Redeem Code", callback_data="cb_giftcode")],
        [InlineKeyboardButton("➕ Add Account", callback_data="cb_addaccount"),
         InlineKeyboardButton("➖ Remove Account", callback_data="cb_removeaccount")],
        [InlineKeyboardButton("✅ Accept Pending", callback_data="cb_acceptpending")],
        [InlineKeyboardButton("📖 How to Use", callback_data="cb_tutorial"),
         InlineKeyboardButton("💬 Support", url="https://t.me/shubhxseller")],
    ]
    for btn in _EXTRA_BUTTONS:
        rows.append([InlineKeyboardButton(btn["label"], url=btn["url"])])
    return InlineKeyboardMarkup(rows)


def premium_plans_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⚡ 1 Day — ₹10", callback_data="plan_1d")],
        [InlineKeyboardButton("🔥 3 Days — ₹30  ✦ POPULAR", callback_data="plan_3d")],
        [InlineKeyboardButton("💎 7 Days — ₹60", callback_data="plan_7d")],
        [InlineKeyboardButton("🏆 15 Days — ₹100", callback_data="plan_15d")],
        [InlineKeyboardButton("👑 1 Month — ₹190  ✦ BEST VALUE", callback_data="plan_1m")],
        [InlineKeyboardButton("🔙 Back", callback_data="cb_back")],
    ])


def back_kb():
    return InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back to Menu", callback_data="cb_back")]])


def done_kb(count: int = 0):
    label = f"✅ Done — {count} message(s) saved" if count else "✅ Done — Save & Finish"
    return InlineKeyboardMarkup([
def paid_kb(plan_key):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ I've Paid — Submit UTR", callback_data=f"ipaid_{plan_key}")],
        [InlineKeyboardButton("🔙 Choose Different Plan", callback_data="cb_premium")],
    ])


def payment_method_kb(plan_key):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("👤 Admin Approval", callback_data=f"paymethod_admin_{plan_key}")],
        [InlineKeyboardButton("⚡ Automatic Pay", callback_data=f"paymethod_auto_{plan_key}")],
        [InlineKeyboardButton("🔙 Cancel", callback_data="cb_premium")],
    ])


def paid_auto_kb(plan_key):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ I've Paid — Submit UTR", callback_data=f"ipaid_auto_{plan_key}")],
        [InlineKeyboardButton("🔙 Choose Different Plan", callback_data="cb_premium")],
    ])


# ── Helpers ───────────────────────────────────────────────────────────────────
async def _premium_badge(user_id: int) -> str:
    is_active = await db.check_premium_active(user_id)
    if not is_active:
        return "🆓 Free Plan"
    prem = await db.get_premium(user_id)
    if prem:
        try:
            exp = datetime.fromisoformat(prem["expires_at"])
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            diff = (exp - now).days
            if diff <= 0:
                return "⚠️ Premium Expired"
            return f"👑 VIP Premium — {diff}d left"
        except Exception:
            return "👑 VIP Premium"
    return "👑 VIP Premium"


async def _support_url() -> str:
    handle = await db.get_setting("support_username", ADMIN_USERNAME)
    return f"https://t.me/{handle}"


# ── Guards ────────────────────────────────────────────────────────────────────
async def ensure_account(update: Update) -> bool:
    user_id = update.effective_user.id
    acc = await db.get_account(user_id)
    if acc:
        return True
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("➕ Add Account Now", callback_data="cb_addaccount")]])
    msg = (
        f"🔐 *Account Required*\n\n"
        f"{DIVIDER}\n"
        "You need to link your Telegram account first.\n\n"
        "Tap the button below to add your account via OTP — it only takes 30 seconds."
    )
    if update.callback_query:
        await update.callback_query.message.reply_text(msg, parse_mode="Markdown", reply_markup=kb)
    else:
        await update.message.reply_text(msg, parse_mode="Markdown", reply_markup=kb)
    return False


async def ensure_not_banned(update: Update) -> bool:
    user_id = update.effective_user.id
    user = await db.get_user(user_id)
    if user and user.get("is_banned"):
        await update.effective_message.reply_text(
            "🚫 *You have been banned.*\n\n"
            "Contact support if you believe this is a mistake.",
            parse_mode="Markdown",
        )
        return False
    return True


# ── Force join ────────────────────────────────────────────────────────────────
async def _check_force_join(bot, user_id: int) -> list[str]:
    channels = await db.get_force_join_channels()
    pending = []
    for ch in channels:
        try:
            member = await bot.get_chat_member(f"@{ch}", user_id)
            if member.status in ("left", "kicked", "banned"):
                pending.append(ch)
        except Exception:
            pass
    return pending


# ── /start ────────────────────────────────────────────────────────────────────
async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    await db.upsert_user(user.id, username=user.username or "")

    if not await ensure_not_banned(update):
        return

    pending_channels = await _check_force_join(ctx.bot, user.id)
    if pending_channels:
      rows.append([InlineKeyboardButton("✅ I've Joined All", callback_data="cb_check_joined")])
        await update.message.reply_text(
            "📣 *Channel Membership Required*\n\n"
            f"{DIVIDER}\n"
            "Join all the channels below to use this bot.\n"
            "After joining, tap *I've Joined All* to continue:",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(rows),
        )
        return

    await userbot.load_existing_session(user.id)
    acc = await db.get_account(user.id)
    stats = await db.get_stats(user.id) or {}
    badge = await _premium_badge(user.id)
    custom_welcome = await db.get_setting("welcome_text", "")
    uname = f"@{user.username}" if user.username else "N/A"

    if acc:
        total_sent = stats.get("total_sent", 0)
        text = (
            f"👋 *Welcome back, {user.first_name}!*\n\n"
            f"{DIVIDER}\n"
            f"🆔 User ID: {user.id}\n"
            f"👤 Username: {uname}\n"
            f"📱 Account: {acc['phone']}\n"
            f"💎 Status: {badge}\n"
            f"📨 Total Sent: *{total_sent:,}* DMs\n"
            f"{DIVIDER}\n\n"
            "Choose an option below 👇"
        )
    elif custom_welcome:
        text = custom_welcome
    else:
        text = (
            f"🤖 *AUTO DMs BOT*\n\n"
            f"{DIVIDER}\n"
            f"🆔 Your ID: {user.id}\n"
            f"👤 Username: {uname}\n"
            f"{DIVIDER}\n\n"
            "🚀 *The fastest mass DM tool on Telegram*\n\n"
            "✅ Send to *ALL your DMs* at once\n"
            "⚡ Blazing-fast delivery\n"
            "🆓 Free plan: 100 sends\n"
            "👑 Premium: Unlimited sends\n\n"
            f"{DIVIDER}\n"
            "👇 Tap *Add Account* to get started!"
        )

    try:
        with open(WELCOME_IMAGE, "rb") as img:
            await update.message.reply_photo(
                photo=img, caption=text,
                parse_mode="Markdown", reply_markup=main_menu_kb(),
            )
    except Exception:
        await update.message.reply_text(text, parse_mode="Markdown", reply_markup=main_menu_kb())


async def cb_check_joined(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer("Checking membership…")
    user = update.effective_user

    pending_channels = await _check_force_join(ctx.bot, user.id)
    if pending_channels:
        rows = [[InlineKeyboardButton(f"📣 Join @{ch}", url=f"https://t.me/{ch}")] for ch in pending_channels]
        rows.append([InlineKeyboardButton("✅ I've Joined All", callback_data="cb_check_joined")])
        await q.message.edit_text(
            "❌ *Still pending!*\n\n"
            "You haven't joined all required channels yet.\n"
            "Please join the ones below first:",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(rows),
        )
        return

    await userbot.load_existing_session(user.id)
    acc = await db.get_account(user.id)
    stats = await db.get_stats(user.id) or {}
    badge = await _premium_badge(user.id)
    custom_welcome = await db.get_setting("welcome_text", "")
    uname = f"@{user.username}" if user.username else "N/A"

    if acc:
        text = (
            f"👋 *Welcome back, {user.first_name}!*\n\n"
            f"{DIVIDER}\n"
            f"🆔 User ID: {user.id}\n"
            f"👤 Username: {uname}\n"
            f"📱 Account: {acc['phone']}\n"
            f"💎 Status: {badge}\n"
            f"📨 Total Sent: *{stats.get('total_sent', 0):,}* DMs\n"
            f"{DIVIDER}\n\nChoose an option below 👇"
        )
    elif custom_welcome:
        text = custom_welcome
    else:
        text = (
            f"✅ *All channels joined! Welcome, {user.first_name}!*\n\n"
            f"{DIVIDER}\n"
            f"🆔 Your ID: {user.id}\n"
            f"👤 Username: {uname}\n"
            f"{DIVIDER}\n\n"
            "👇 Tap *Add Account* to get started!"
        )
[31-05-2026 23:10] ♛ S H U B H ♛: await q.message.delete()
    try:
        with open(WELCOME_IMAGE, "rb") as img:
            await ctx.bot.send_photo(
                chat_id=user.id, photo=img, caption=text,
                parse_mode="Markdown", reply_markup=main_menu_kb(),
            )
    except Exception:
        await ctx.bot.send_message(
            chat_id=user.id, text=text,
            parse_mode="Markdown", reply_markup=main_menu_kb()
        )


# ── Back ──────────────────────────────────────────────────────────────────────
async def cb_back(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    user = update.effective_user
    acc = await db.get_account(user.id)
    badge = await _premium_badge(user.id)
    uname = f"@{user.username}" if user.username else "N/A"

    if acc:
        text = (
            f"🏠 *Main Menu*\n\n"
            f"{DIVIDER}\n"
            f"🆔 {user.id}  |  👤 {uname}\n"
            f"💎 {badge}\n"
            f"{DIVIDER}\n\nChoose an option 👇"
        )
    else:
        text = (
            f"🏠 *Main Menu*\n\n"
            f"{DIVIDER}\n"
            f"🆔 Your ID: {user.id}\n"
            f"{DIVIDER}\n\nChoose an option 👇"
        )
    try:
        await q.message.edit_caption(caption=text, parse_mode="Markdown", reply_markup=main_menu_kb())
    except Exception:
        await q.message.reply_text(text, parse_mode="Markdown", reply_markup=main_menu_kb())


# ── My Account ────────────────────────────────────────────────────────────────
async def cb_myaccount(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    user = update.effective_user
    user_id = user.id

    user_row = await db.get_user(user_id)
    acc = await db.get_account(user_id)
    prem = await db.get_premium(user_id)
    stats = await db.get_stats(user_id) or {}
    is_active = await db.check_premium_active(user_id)
    uname = f"@{user.username}" if user.username else "N/A"
    joined = str(user_row.get("created_at", "N/A"))[:10] if user_row else "N/A"

    if is_active and prem:
        try:
            exp = datetime.fromisoformat(prem["expires_at"])
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            diff = max(0, (exp - now).days)
            plan_status = f"👑 *VIP Premium*\n   Plan: {prem['plan_key']}\n   Expires: {prem['expires_at'][:10]}\n   ⏳ {diff} day(s) remaining"
        except Exception:
            plan_status = "👑 *VIP Premium* (active)"
    else:
        used = stats.get("total_sent", 0)
        remaining = max(0, FREE_DM_LIMIT - used)
        plan_status = f"🆓 *Free Plan*\n   Sends used: {used} / {FREE_DM_LIMIT}\n   Remaining: {remaining}"

    msg = (
        f"👤 *MY PROFILE*\n"
        f"{DIVIDER}\n"
        f"🆔 User ID: {user_id}\n"
        f"👤 Username: {uname}\n"
        f"📱 Phone: {acc['phone'] if acc else 'Not linked'}\n"
        f"📅 Joined: {joined}\n\n"
        f"💎 *PLAN STATUS*\n"
        f"{DIVIDER}\n"
        f"{plan_status}\n\n"
        f"📊 *STATISTICS*\n"
        f"{DIVIDER}\n"
        f"📨 Total DMs Sent: *{stats.get('total_sent', 0):,}*\n"
        f"💰 Plans Purchased: *{stats.get('plans_bought', 0)}*\n"
    )
    await q.message.reply_text(msg, parse_mode="Markdown", reply_markup=back_kb())


# ── My Stats ──────────────────────────────────────────────────────────────────
async def cb_stats(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    user_id = update.effective_user.id

    stats = await db.get_stats(user_id) or {}
    camp = await db.get_campaign(user_id)
    is_active = await db.check_premium_active(user_id)
    prem = await db.get_premium(user_id)

    total_sent = stats.get("total_sent", 0)
    plans = stats.get("plans_bought", 0)
[31-05-2026 23:10] ♛ S H U B H ♛: last_camp = "None yet"
    if camp:
        status_map = {"done": "✅ Completed", "running": "🔄 Running", "cancelled": "⛔ Stopped", "error": "❌ Error"}
        last_camp = f"{status_map.get(camp['status'], camp['status'])} — {camp['sent']}/{camp['total']} sent"

    if is_active and prem:
        try:
            exp = datetime.fromisoformat(prem["expires_at"])
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            diff = max(0, (exp - now).days)
            plan_line = f"👑 VIP Premium — {diff}d left"
        except Exception:
            plan_line = "👑 VIP Premium"
    else:
        used = total_sent
        plan_line = f"🆓 Free — {max(0, FREE_DM_LIMIT - used)} sends left"

    msg = (
        f"📊 *YOUR STATISTICS*\n"
        f"{DIVIDER}\n"
        f"💎 Plan: {plan_line}\n\n"
        f"📨 *Sending*\n"
        f"   Total DMs Sent: *{total_sent:,}*\n"
        f"   Plans Purchased: *{plans}*\n\n"
        f"🎯 *Last Campaign*\n"
        f"   {last_camp}\n"
        f"{DIVIDER}\n"
        f"_Keep sending to grow your reach!_ 🚀"
    )
    await q.message.reply_text(msg, parse_mode="Markdown", reply_markup=back_kb())


# ── Tutorial ──────────────────────────────────────────────────────────────────
async def cb_tutorial(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    support = await db.get_setting("support_username", ADMIN_USERNAME)
    text = (
        f"📖 *HOW TO USE AUTO DMs BOT*\n"
        f"{DIVIDER}\n\n"
        f"*STEP 1 — Add Your Account*\n"
        f"Tap ➕ Add Account → Enter your phone with country code (e.g. +91XXXXXXXXXX) → Enter the OTP sent to your Telegram → Enter 2FA password if you have one.\n\n"
        f"*STEP 2 — Set Your Message*\n"
        f"Tap ✉️ Set Message → Send your text, link, or image. You can add multiple messages — they'll be sent one after another to every contact.\n\n"
        f"*STEP 3 — Launch Campaign*\n"
        f"Tap 🚀 Start Mass DM Campaign → The bot sends your message to all your DMs instantly. Watch the live progress bar!\n\n"
        f"{DIVIDER}\n"
        f"📦 *PLANS & PRICING*\n\n"
        f"🆓 Free: 100 sends total\n"
        f"⚡ 1 Day — ₹10 (unlimited)\n"
        f"🔥 3 Days — ₹30\n"
        f"💎 7 Days — ₹60\n"
        f"🏆 15 Days — ₹100\n"
        f"👑 1 Month — ₹190\n\n"
        f"{DIVIDER}\n"
        f"⚠️ *TERMS*\n\n"
        f"• Use responsibly — no spam or illegal content\n"
        f"• We are not responsible for account restrictions\n"
        f"• Premium plans are non-refundable\n"
        f"• By using this bot you agree to these terms\n\n"
        f"{DIVIDER}\n"
        f"💬 Support: @{support}"
    )
    await q.message.reply_text(text, parse_mode="Markdown", reply_markup=back_kb())


# ── Preview Message ───────────────────────────────────────────────────────────
async def cb_previewmsg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    user_id = update.effective_user.id

    msgs = await db.get_user_messages(user_id)
    if not msgs:
        await q.message.reply_text(
            f"📋 *Message Preview*\n\n"
            f"{DIVIDER}\n"
            "❌ No messages set yet.\n\n"
            "Tap *Set Message* to compose your campaign message.",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✉️ Set Message Now", callback_data="cb_setmsg")],
                [InlineKeyboardButton("🔙 Back", callback_data="cb_back")],
            ]),
        )
        return

    await q.message.reply_text(
        f"📋 *Campaign Messages Preview*\n"
        f"{DIVIDER}\n"
        f"You have *{len(msgs)}* message(s) ready to send:\n",
        parse_mode="Markdown",
    )
    for i, m in enumerate(msgs, 1):
[31-05-2026 23:10] ♛ S H U B H ♛: if m.get("media_path") and os.path.exists(m["media_path"]):
            try:
                with open(m["media_path"], "rb") as f:
                    caption = f"📸 *Message {i}*" + (f"\n_{m['content']}_" if m.get("content") else "")
                    await q.message.reply_photo(photo=f, caption=caption, parse_mode="Markdown")
            except Exception:
                await q.message.reply_text(f"
      rows = [[InlineKeyboardButton(f"📣 Join @{ch}", url=f"https://t.me/{ch}")] for ch in pending_channels]        [InlineKeyboardButton(label, callback_data="msg_done")],
        [InlineKeyboardButton("🔙 Cancel", callback_data="cb_back")],
    ])
