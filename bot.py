import os
import asyncio
import logging
import threading
import requests
from flask import Flask
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

# --- CONFIGURATION ---
BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
FIREBASE_URL = os.getenv("FIREBASE_URL", "").rstrip("/")  # Example: https://your-project-default-rtdb.firebaseio.com

logging.basicConfig(level=logging.INFO)

# --- FLASK HEALTH SERVER (FOR RENDER + UPTIMEROBOT) ---
web_app = Flask(__name__)

@web_app.route("/")
@web_app.route("/health")
def health():
    return "Bot is alive!", 200

def run_health_server():
    port = int(os.environ.get("PORT", 10000))
    web_app.run(host="0.0.0.0", port=port)

# --- FIREBASE HELPER FUNCTIONS (PERMANENT MEMORY) ---
def fb_get(path):
    res = requests.get(f"{FIREBASE_URL}/{path}.json", timeout=10)
    return res.json() if res.status_code == 200 else None

def fb_put(path, data):
    requests.put(f"{FIREBASE_URL}/{path}.json", json=data, timeout=10)

def fb_delete(path):
    requests.delete(f"{FIREBASE_URL}/{path}.json", timeout=10)

# --- ADMIN KEYBOARD ---
def admin_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📢 Broadcast Message", callback_data="broadcast")],
        [InlineKeyboardButton("✏️ Set Welcome Message", callback_data="set_welcome")],
        [InlineKeyboardButton("👥 Total Users & Names", callback_data="user_list")],
        [InlineKeyboardButton("🔄 Refresh Panel", callback_data="refresh")],
    ])

# --- /START COMMAND ---
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    uid = str(user.id)

    # Admin Panel
    if user.id == ADMIN_ID:
        users = fb_get("users") or {}
        await update.message.reply_text(
            f"👑 **Admin Control Panel**\n\n"
            f"📊 **Total Permanent Users:** `{len(users)}`\n"
            f"Neeche diye gaye buttons se bot control karein:",
            reply_markup=admin_keyboard(),
            parse_mode="Markdown",
        )
        return

    # Check if new user
    existing_user = fb_get(f"users/{uid}")
    if not existing_user:
        user_data = {
            "id": user.id,
            "name": user.full_name,
            "username": f"@{user.username}" if user.username else "No Username",
        }
        fb_put(f"users/{uid}", user_data)

        # Notify Admin about new user
        try:
            await context.bot.send_message(
                chat_id=ADMIN_ID,
                text=(
                    f"🔔 **New User Started Bot!**\n\n"
                    f"👤 **Name:** {user.full_name}\n"
                    f"🆔 **ID:** `{user.id}`\n"
                    f"🔗 **Username:** {user_data['username']}"
                ),
                parse_mode="Markdown",
            )
        except Exception as e:
            logging.error(f"Admin notify error: {e}")

    # Send Saved Welcome Message
    welcome_data = fb_get("settings/welcome")
    if welcome_data and welcome_data.get("text"):
        text = welcome_data["text"].replace("{name}", user.full_name)
        await update.message.reply_text(text)
    else:
        await update.message.reply_text(f"👋 Welcome {user.full_name}!")

# --- BUTTON CLICKS (CALLBACK HANDLER) ---
async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if query.from_user.id != ADMIN_ID:
        return

    data = query.data

    if data == "refresh":
        users = fb_get("users") or {}
        await query.edit_message_text(
            f"👑 **Admin Control Panel**\n\n"
            f"📊 **Total Permanent Users:** `{len(users)}`\n"
            f"Neeche diye gaye buttons se bot control karein:",
            reply_markup=admin_keyboard(),
            parse_mode="Markdown",
        )

    elif data == "broadcast":
        context.user_data["state"] = "WAITING_BROADCAST"
        await query.message.reply_text(
            "📢 **Broadcast Mode ON**\n\n"
            "Ab koi bhi message (text, photo, video ya Premium emoji ke sath) bhejein.\n"
            "💡 *Tip:* Bhejne ke baad agar aap usi message ko **Edit** karoge, toh sabhi users ke paas bhi edit ho jayega!",
            parse_mode="Markdown",
        )

    elif data == "set_welcome":
        context.user_data["state"] = "WAITING_WELCOME"
        await query.message.reply_text(
            "✏️ **Welcome Message Setup**\n\n"
            "Naya welcome message type karke bhejein.\n"
            "💡 *Tip:* User ka naam dikhane ke liye `{name}` likh sakte hain.",
            parse_mode="Markdown",
        )

    elif data == "user_list":
        users = fb_get("users") or {}
        if not users:
            await query.message.reply_text("Abhi tak koi user nahi hai.")
            return

        lines = [f"👥 **Total Users:** `{len(users)}`\n"]
        for i, (_, u) in enumerate(users.items(), start=1):
            lines.append(f"{i}. {u.get('name', 'Unknown')} ({u.get('username', '')})")

        # Telegram message limit safety (show first 50 names cleanly)
        text = "\n".join(lines[:51])
        if len(lines) > 51:
            text += f"\n\n...aur {len(lines) - 51} users."
        await query.message.reply_text(text, parse_mode="Markdown")

    elif data.startswith("del_bc_"):
        admin_msg_id = data.replace("del_bc_", "")
        sent_map = fb_get(f"broadcasts/{admin_msg_id}") or {}
        deleted = 0

        for uid, msg_id in sent_map.items():
            try:
                await context.bot.delete_message(chat_id=int(uid), message_id=int(msg_id))
                deleted += 1
                await asyncio.sleep(0.05)
            except Exception:
                pass

        fb_delete(f"broadcasts/{admin_msg_id}")
        await query.edit_message_text(
            f"🗑️ Broadcast **{deleted} users** ke chat se delete kar diya gaya!",
            parse_mode="Markdown",
        )

# --- ADMIN MESSAGE HANDLER (BROADCAST & WELCOME) ---
async def admin_message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        return

    state = context.user_data.get("state")
    msg = update.message

    # 1. Save Welcome Message
    if state == "WAITING_WELCOME":
        fb_put("settings/welcome", {"text": msg.text})
        context.user_data["state"] = None
        await msg.reply_text("✅ **Welcome message update ho gaya!**", parse_mode="Markdown")
        return

    # 2. Send Broadcast (Preserves Premium Emojis via entities)
    if state == "WAITING_BROADCAST":
        context.user_data["state"] = None
        users = fb_get("users") or {}
        sent_map = {}
        success = 0
        failed = 0

        status_msg = await msg.reply_text(f"⏳ Sending broadcast to {len(users)} users...")

        for uid in users.keys():
            try:
                if msg.text:
                    sent = await context.bot.send_message(
                        chat_id=int(uid),
                        text=msg.text,
                        entities=msg.entities,
                    )
                elif msg.photo:
                    sent = await context.bot.send_photo(
                        chat_id=int(uid),
                        photo=msg.photo[-1].file_id,
                        caption=msg.caption,
                        caption_entities=msg.caption_entities,
                    )
                elif msg.video:
                    sent = await context.bot.send_video(
                        chat_id=int(uid),
                        video=msg.video.file_id,
                        caption=msg.caption,
                        caption_entities=msg.caption_entities,
                    )
                else:
                    sent = await context.bot.copy_message(
                        chat_id=int(uid),
                        from_chat_id=msg.chat_id,
                        message_id=msg.message_id,
                    )

                sent_map[str(uid)] = sent.message_id
                success += 1
                await asyncio.sleep(0.05)  # Rate-limit safe
            except Exception:
                failed += 1

        # Save message IDs in Firebase for Live Edit & Delete
        fb_put(f"broadcasts/{msg.message_id}", sent_map)

        del_btn = InlineKeyboardMarkup([
            [InlineKeyboardButton("🗑️ Delete This Broadcast for All", callback_data=f"del_bc_{msg.message_id}")]
        ])
        await status_msg.edit_text(
            f"✅ **Broadcast Complete!**\n\n"
            f"✔️ Sent: `{success}`\n"
            f"❌ Failed/Blocked: `{failed}`\n\n"
            f"✏️ *Edit karne ke liye upar wala apna message edit karein.*\n"
            f"🗑️ *Delete karne ke liye neeche button dabayein:*",
            reply_markup=del_btn,
            parse_mode="Markdown",
        )

# --- LIVE EDIT HANDLER (EDITS FOR ALL USERS) ---
async def admin_edited_message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.edited_message
    if not msg or msg.from_user.id != ADMIN_ID:
        return

    sent_map = fb_get(f"broadcasts/{msg.message_id}")
    if not sent_map:
        return

    edited_count = 0
    for uid, target_msg_id in sent_map.items():
        try:
            if msg.text:
                await context.bot.edit_message_text(
                    chat_id=int(uid),
                    message_id=int(target_msg_id),
                    text=msg.text,
                    entities=msg.entities,
                )
            elif msg.caption is not None:
                await context.bot.edit_message_caption(
                    chat_id=int(uid),
                    message_id=int(target_msg_id),
                    caption=msg.caption,
                    caption_entities=msg.caption_entities,
                )
            edited_count += 1
            await asyncio.sleep(0.05)
        except Exception:
            pass

    await context.bot.send_message(
        chat_id=ADMIN_ID,
        text=f"✏️ Message **{edited_count} users** ke chat mein live edit ho gaya!",
        parse_mode="Markdown",
    )

# --- MAIN ---
def main():
    # Start Flask Health Server in background thread
    threading.Thread(target=run_health_server, daemon=True).start()

    app = ApplicationBuilder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_handler(MessageHandler(filters.UpdateType.EDITED_MESSAGE, admin_edited_message_handler))
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND & ~filters.UpdateType.EDITED_MESSAGE, admin_message_handler))

    print("Bot is running...")
    app.run_polling()

if __name__ == "__main__":
    main()
