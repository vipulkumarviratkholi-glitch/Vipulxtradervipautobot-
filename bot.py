import os
import sqlite3
import logging
from datetime import datetime
from threading import Thread
from flask import Flask
from dotenv import load_dotenv
from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from telegram.constants import ParseMode
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
ADMIN_ID = int(os.getenv("ADMIN_ID", "6054005253"))
DB_PATH = "users.db"

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)


# ---------------- 24/7 KEEP-ALIVE SERVER ----------------
web_app = Flask(__name__)


@web_app.route("/")
def home():
    return "Bot is alive and running 24/7!", 200


@web_app.route("/health")
def health():
    return "OK", 200


def run_web_server():
    port = int(os.environ.get("PORT", 8080))
    web_app.run(host="0.0.0.0", port=port, use_reloader=False)


def keep_alive():
    t = Thread(target=run_web_server, daemon=True)
    t.start()


# ---------------- DATABASE SETUP ----------------
def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            first_name TEXT,
            username TEXT,
            joined_at TEXT
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS broadcasts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            content_type TEXT,
            text_html TEXT,
            file_id TEXT,
            created_at TEXT
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS broadcast_logs (
            broadcast_id INTEGER,
            user_id INTEGER,
            message_id INTEGER,
            PRIMARY KEY (broadcast_id, user_id)
        )
    """)
    c.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
        ("welcome_msg", "🔥 Welcome <b>{name}</b>!\n\nAapka bot mein swagat hai."),
    )
    conn.commit()
    conn.close()


def save_user(user):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT user_id FROM users WHERE user_id = ?", (user.id,))
    exists = c.fetchone() is not None
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if not exists:
        c.execute(
            "INSERT INTO users (user_id, first_name, username, joined_at) VALUES (?, ?, ?, ?)",
            (user.id, user.first_name or "User", user.username or "", now),
        )
    else:
        c.execute(
            "UPDATE users SET first_name = ?, username = ? WHERE user_id = ?",
            (user.first_name or "User", user.username or "", user.id),
        )
    conn.commit()
    conn.close()
    return not exists


def get_all_users():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT user_id, first_name, username, joined_at FROM users ORDER BY joined_at DESC")
    rows = c.fetchall()
    conn.close()
    return rows


def get_setting(key, default=""):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT value FROM settings WHERE key = ?", (key,))
    row = c.fetchone()
    conn.close()
    return row[0] if row else default


def set_setting(key, value):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))
    conn.commit()
    conn.close()


def get_last_broadcast():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT id, content_type, text_html, file_id FROM broadcasts ORDER BY id DESC LIMIT 1")
    row = c.fetchone()
    conn.close()
    return row


def get_broadcast_logs(broadcast_id):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT user_id, message_id FROM broadcast_logs WHERE broadcast_id = ?", (broadcast_id,))
    rows = c.fetchall()
    conn.close()
    return rows


# ---------------- KEYBOARDS ----------------
def admin_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📢 Send Broadcast", callback_data="send_bc")],
        [
            InlineKeyboardButton("✏️ Edit Last Broadcast", callback_data="edit_bc"),
            InlineKeyboardButton("🗑️ Delete Last Broadcast", callback_data="del_bc"),
        ],
        [InlineKeyboardButton("👋 Set Welcome Message", callback_data="set_welcome")],
        [InlineKeyboardButton("👥 Total Users & List", callback_data="list_users")],
    ])


def back_keyboard():
    return InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back to Admin Panel", callback_data="back_admin")]])


# ---------------- HANDLERS ----------------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    is_new = save_user(user)

    if user.id == ADMIN_ID:
        context.user_data.clear()
        users_count = len(get_all_users())
        await update.message.reply_text(
            f"👑 <b>Admin Control Panel</b>\n\n"
            f"📊 Total Saved Users: <b>{users_count}</b>\n\n"
            f"Neeche diye gaye button se bot control karein:",
            parse_mode=ParseMode.HTML,
            reply_markup=admin_keyboard(),
        )
        return

    tag = "🆕 Naya User" if is_new else "🔄 User ne dobara start kiya"
    uname = f"@{user.username}" if user.username else "No Username"
    try:
        await context.bot.send_message(
            chat_id=ADMIN_ID,
            text=(
                f"<b>{tag}!</b>\n"
                f"👤 Name: <b>{user.first_name}</b>\n"
                f"🔗 Username: {uname}\n"
                f"🆔 ID: <code>{user.id}</code>"
            ),
            parse_mode=ParseMode.HTML,
        )
    except Exception as e:
        logger.warning(f"Failed to notify admin: {e}")

    welcome_template = get_setting("welcome_msg")
    welcome_text = welcome_template.replace("{name}", user.first_name or "Friend")
    await update.message.reply_text(welcome_text, parse_mode=ParseMode.HTML)


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if query.from_user.id != ADMIN_ID:
        await query.edit_message_text("❌ Ye option sirf admin ke liye hai.")
        return

    data = query.data

    if data == "back_admin":
        context.user_data.clear()
        users_count = len(get_all_users())
        await query.edit_message_text(
            f"👑 <b>Admin Control Panel</b>\n\n"
            f"📊 Total Saved Users: <b>{users_count}</b>\n\n"
            f"Neeche diye gaye button se bot control karein:",
            parse_mode=ParseMode.HTML,
            reply_markup=admin_keyboard(),
        )

    elif data == "send_bc":
        context.user_data["mode"] = "await_broadcast"
        await query.edit_message_text(
            "📢 <b>Send Broadcast Mode</b>\n\n"
            "Ab wo message bhejein jo sabhi users ko bhejna hai:\n"
            "• Text, photo ya video bhej sakte hain.\n"
            "• <b>Telegram Premium Emoji</b> seedha use kar sakte hain.",
            parse_mode=ParseMode.HTML,
            reply_markup=back_keyboard(),
        )

    elif data == "edit_bc":
        last_bc = get_last_broadcast()
        if not last_bc:
            await query.edit_message_text("⚠️ Abhi tak koi broadcast message nahi bheja gaya hai.", reply_markup=back_keyboard())
            return
        context.user_data["mode"] = "await_edit_bc"
        await query.edit_message_text(
            "✏️ <b>Edit Last Broadcast</b>\n\n"
            "Ab naya sahi text bhejein. Bot aakhiri broadcast ko <b>sabhi users ke inbox mein edit</b> kar dega.",
            parse_mode=ParseMode.HTML,
            reply_markup=back_keyboard(),
        )

    elif data == "del_bc":
        last_bc = get_last_broadcast()
        if not last_bc:
            await query.edit_message_text("⚠️ Delete karne ke liye koi broadcast message nahi hai.", reply_markup=back_keyboard())
            return

        bc_id = last_bc[0]
        logs = get_broadcast_logs(bc_id)
        deleted, failed = 0, 0
        for uid, mid in logs:
            try:
                await context.bot.delete_message(chat_id=uid, message_id=mid)
                deleted += 1
            except Exception:
                failed += 1

        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute("DELETE FROM broadcast_logs WHERE broadcast_id = ?", (bc_id,))
        c.execute("DELETE FROM broadcasts WHERE id = ?", (bc_id,))
        conn.commit()
        conn.close()

        await query.edit_message_text(
            f"🗑️ <b>Broadcast Deleted!</b>\n\n"
            f"✅ Successfully Deleted: <b>{deleted}</b>\n"
            f"❌ Failed/Blocked: <b>{failed}</b>",
            parse_mode=ParseMode.HTML,
            reply_markup=back_keyboard(),
        )

    elif data == "set_welcome":
        context.user_data["mode"] = "await_welcome"
        current = get_setting("welcome_msg")
        await query.edit_message_text(
            f"👋 <b>Set Welcome Message</b>\n\n"
            f"<b>Abhi ka message:</b>\n{current}\n\n"
            f"Naya welcome message bhejein (naam dikhane ke liye <code>{{name}}</code> likhein):",
            parse_mode=ParseMode.HTML,
            reply_markup=back_keyboard(),
        )

    elif data == "list_users":
        users = get_all_users()
        total = len(users)
        if total == 0:
            text = "Abhi tak kisi user ne bot start nahi kiya hai."
        else:
            lines = [f"👥 <b>Total Users: {total}</b>\n"]
            for idx, (uid, fname, uname, joined) in enumerate(users[:50], 1):
                u_str = f" (@{uname})" if uname else ""
                lines.append(f"{idx}. <b>{fname}</b>{u_str} - <code>{uid}</code>")
            if total > 50:
                lines.append(f"\n...aur {total - 50} anya users.")
            text = "\n".join(lines)

        await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=back_keyboard())


async def admin_message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if user.id != ADMIN_ID:
        return

    mode = context.user_data.get("mode")
    if not mode:
        return

    msg = update.message

    if mode == "await_welcome":
        new_welcome = msg.text_html or msg.caption_html or ""
        set_setting("welcome_msg", new_welcome)
        context.user_data.clear()
        await msg.reply_text(
            "✅ <b>Welcome Message update ho gaya!</b>",
            parse_mode=ParseMode.HTML,
            reply_markup=admin_keyboard(),
        )

    elif mode == "await_broadcast":
        users = get_all_users()
        if not users:
            await msg.reply_text("⚠️ Abhi koi user nahi hai.", reply_markup=admin_keyboard())
            context.user_data.clear()
            return

        if msg.photo:
            c_type = "photo"
            file_id = msg.photo[-1].file_id
            text_html = msg.caption_html or ""
        elif msg.video:
            c_type = "video"
            file_id = msg.video.file_id
            text_html = msg.caption_html or ""
        else:
            c_type = "text"
            file_id = None
            text_html = msg.text_html or ""

        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute(
            "INSERT INTO broadcasts (content_type, text_html, file_id, created_at) VALUES (?, ?, ?, ?)",
            (c_type, text_html, file_id, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        )
        bc_id = c.lastrowid
        conn.commit()
        conn.close()

        sent, failed = 0, 0
        logs_to_insert = []
        status_msg = await msg.reply_text("⏳ Broadcast bheja ja raha hai...")

        for uid, _, _, _ in users:
            try:
                if c_type == "photo":
                    m = await context.bot.send_photo(
                        chat_id=uid, photo=file_id, caption=text_html, parse_mode=ParseMode.HTML
                    )
                elif c_type == "video":
                    m = await context.bot.send_video(
                        chat_id=uid, video=file_id, caption=text_html, parse_mode=ParseMode.HTML
                    )
                else:
                    m = await context.bot.send_message(
                        chat_id=uid, text=text_html, parse_mode=ParseMode.HTML
                    )
                logs_to_insert.append((bc_id, uid, m.message_id))
                sent += 1
            except Exception as e:
                logger.warning(f"Send failed for {uid}: {e}")
                failed += 1

        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.executemany(
            "INSERT OR REPLACE INTO broadcast_logs (broadcast_id, user_id, message_id) VALUES (?, ?, ?)",
            logs_to_insert,
        )
        conn.commit()
        conn.close()

        context.user_data.clear()
        await status_msg.edit_text(
            f"✅ <b>Broadcast Complete!</b>\n\n"
            f"📤 Sent: <b>{sent}</b>\n"
            f"❌ Failed/Blocked: <b>{failed}</b>\n\n"
            f"Ab aap chahein to ise edit ya delete kar sakte hain.",
            parse_mode=ParseMode.HTML,
            reply_markup=admin_keyboard(),
        )

    elif mode == "await_edit_bc":
        last_bc = get_last_broadcast()
        if not last_bc:
            await msg.reply_text("⚠️ Edit karne ke liye koi broadcast nahi mila.", reply_markup=admin_keyboard())
            context.user_data.clear()
            return

        bc_id, c_type, _, _ = last_bc
        new_text_html = msg.text_html or msg.caption_html or ""
        logs = get_broadcast_logs(bc_id)

        edited, failed = 0, 0
        status_msg = await msg.reply_text("⏳ Sabhi users ke messages edit ho rahe hain...")

        for uid, mid in logs:
            try:
                if c_type in ("photo", "video"):
                    await context.bot.edit_message_caption(
                        chat_id=uid, message_id=mid, caption=new_text_html, parse_mode=ParseMode.HTML
                    )
                else:
                    await context.bot.edit_message_text(
                        chat_id=uid, message_id=mid, text=new_text_html, parse_mode=ParseMode.HTML
                    )
                edited += 1
            except Exception as e:
                logger.warning(f"Edit failed for {uid}: {e}")
                failed += 1

        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute("UPDATE broadcasts SET text_html = ? WHERE id = ?", (new_text_html, bc_id))
        conn.commit()
        conn.close()

        context.user_data.clear()
        await status_msg.edit_text(
            f"✏️ <b>Broadcast Edited!</b>\n\n"
            f"✅ Successfully Edited: <b>{edited}</b>\n"
            f"❌ Failed: <b>{failed}</b>",
            parse_mode=ParseMode.HTML,
            reply_markup=admin_keyboard(),
        )


def main():
    init_db()
    keep_alive()  # Background Flask server start hoga

    app = ApplicationBuilder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_handler(
        MessageHandler(filters.Chat(ADMIN_ID) & ~filters.COMMAND, admin_message_handler)
    )

    print("Bot started successfully with 24/7 keep-alive...")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
