import os
import telebot
import random
import string
import logging
import requests
import json
from datetime import datetime, timedelta
from typing import Optional, Dict, Tuple, List
from dotenv import load_dotenv
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup, KeyboardButton

# ==================== ENV LOAD ====================
load_dotenv()
TOKEN = os.getenv("BOT_TOKEN", "8624604666:AAE7ocFFVcZYi_c3Iu1u2N3QmJiPABFx0DA")
FIREBASE_URL = os.getenv("FIREBASE_URL", "https://dark-95878-default-rtdb.firebaseio.com/")
ADMIN_IDS = [int(id.strip()) for id in os.getenv("ADMIN_IDS", "").split(",") if id.strip()]

# ==================== FORCE JOIN CHANNELS ====================
FORCE_JOIN_CHANNELS = [
    {
        "username": "darkff62",
        "url": "https://t.me/darkff62",
        "invite_link": "https://t.me/darkff62"
    },
    {
        "username": "darkff2and",
        "url": "https://t.me/darkff2and",
        "invite_link": "https://t.me/darkff2and"
    }
]

# ==================== LOGGING SETUP ====================
LOG_DIR = "logs"
os.makedirs(LOG_DIR, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.FileHandler(f"{LOG_DIR}/bot_{datetime.now().strftime('%Y%m%d')}.log"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# ==================== CONFIG ====================
KEY_VALIDITY_HOURS = 2
KEY_PREFIX = "DARK"
KEY_LENGTH = 8
MAX_KEYS_PER_USER_PER_DAY = 5
RATE_LIMIT_WINDOW_HOURS = 24

bot = telebot.TeleBot(TOKEN, parse_mode="Markdown")

# ==================== FIREBASE HELPER ====================
class Firebase:
    BASE_URL = FIREBASE_URL
    MAX_RETRIES = 3

    @staticmethod
    def _request(method: str, path: str, data: dict = None) -> Optional[dict]:
        url = f"{Firebase.BASE_URL}/{path}.json"
        for attempt in range(Firebase.MAX_RETRIES):
            try:
                if method == "get":
                    res = requests.get(url, timeout=10)
                elif method == "put":
                    res = requests.put(url, json=data, timeout=10)
                elif method == "patch":
                    res = requests.patch(url, json=data, timeout=10)
                else:
                    return None
                res.raise_for_status()
                return res.json() if method == "get" else {"success": True}
            except requests.exceptions.Timeout:
                logger.warning(f"Timeout on {method} {path} (attempt {attempt+1})")
            except requests.exceptions.RequestException as e:
                logger.error(f"Request error on {method} {path}: {e}")
                if attempt == Firebase.MAX_RETRIES - 1:
                    return None
        return None

    @staticmethod
    def get(path: str) -> Optional[dict]:
        return Firebase._request("get", path)

    @staticmethod
    def put(path: str, data: dict) -> bool:
        return Firebase._request("put", path, data) is not None

    @staticmethod
    def patch(path: str, data: dict) -> bool:
        return Firebase._request("patch", path, data) is not None

# ==================== FORCE JOIN CHECK ====================
def get_force_join_keyboard() -> InlineKeyboardMarkup:
    """Create inline keyboard with channel join buttons"""
    keyboard = InlineKeyboardMarkup(row_width=1)
    for channel in FORCE_JOIN_CHANNELS:
        btn = InlineKeyboardButton(
            f"📢 Join {channel['username']}", 
            url=channel['invite_link']
        )
        keyboard.add(btn)
    
    check_btn = InlineKeyboardButton("✅ I Have Joined Both Channels", callback_data="check_join")
    keyboard.add(check_btn)
    return keyboard

def check_all_channels(user_id: int) -> Tuple[bool, List[str]]:
    """Check if user has joined all force join channels"""
    not_joined = []
    
    for channel in FORCE_JOIN_CHANNELS:
        try:
            # Try to get chat member status
            # Note: Bot must be admin in the channel for this to work
            chat_username = channel['username']
            member = bot.get_chat_member(f"@{chat_username}", user_id)
            
            if member.status not in ["member", "administrator", "creator"]:
                not_joined.append(channel['username'])
        except Exception as e:
            logger.warning(f"Could not check channel {channel['username']} for user {user_id}: {e}")
            # If can't check, assume not joined (safe side)
            not_joined.append(channel['username'])
    
    return len(not_joined) == 0, not_joined

def is_user_eligible(user_id: int) -> Tuple[bool, str]:
    """Check if user has joined all required channels"""
    joined, not_joined = check_all_channels(user_id)
    
    if not joined:
        channels_text = "\n".join([f"• @{ch}" for ch in not_joined])
        return False, f"❌ *You must join these channels first:*\n\n{channels_text}"
    
    return True, "OK"

# ==================== KEY MANAGER ====================
class KeyManager:
    @staticmethod
    def generate() -> str:
        chars = string.ascii_uppercase + string.digits
        suffix = ''.join(random.choices(chars, k=KEY_LENGTH))
        return f"{KEY_PREFIX}-{suffix}"

    @staticmethod
    def _get_user_data(user_id: int) -> dict:
        path = f"userinfo/{user_id}"
        data = Firebase.get(path) or {}
        return data

    @staticmethod
    def _update_user_data(user_id: int, updates: dict) -> bool:
        path = f"userinfo/{user_id}"
        current = KeyManager._get_user_data(user_id)
        current.update(updates)
        return Firebase.put(path, current)

    @staticmethod
    def can_generate_key(user_id: int) -> Tuple[bool, str]:
        """Check if user is allowed to generate a new key (rate limit)."""
        data = KeyManager._get_user_data(user_id)
        today = datetime.now().strftime("%Y-%m-%d")
        
        key_history = data.get("key_history", {})
        last_generation = key_history.get(today, 0)
        
        if last_generation >= MAX_KEYS_PER_USER_PER_DAY:
            reset_time = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d %H:%M")
            return False, f"Daily limit reached. Reset at {reset_time}"
        
        return True, "OK"

    @staticmethod
    def save(user_id: int, key: str, expire_time: datetime) -> bool:
        # Check rate limit
        can_gen, msg = KeyManager.can_generate_key(user_id)
        if not can_gen:
            logger.warning(f"Rate limit hit for user {user_id}")
            return False
        
        # Update key history
        today = datetime.now().strftime("%Y-%m-%d")
        data = KeyManager._get_user_data(user_id)
        key_history = data.get("key_history", {})
        key_history[today] = key_history.get(today, 0) + 1
        
        updates = {
            "validity": expire_time.strftime("%d-%m-%Y %H:%M"),
            "bot_key": key,
            "bot_key_expire": expire_time.isoformat(),
            "status": "active",
            "last_key_generated": datetime.now().isoformat(),
            "key_history": key_history
        }
        
        # Preserve existing fields
        for field in ["username", "credit", "device", "rgtime"]:
            if field not in data:
                updates[field] = data.get(field, f"user_{user_id}" if field == "username" else "0" if field == "credit" else "null" if field == "device" else datetime.now().strftime("%d-%m-%Y %H:%M"))
        
        return KeyManager._update_user_data(user_id, updates)

    @staticmethod
    def get_key_data(user_id: int) -> Optional[dict]:
        data = KeyManager._get_user_data(user_id)
        if data and "bot_key" in data and "bot_key_expire" in data:
            try:
                return {
                    "key": data["bot_key"],
                    "expire": datetime.fromisoformat(data["bot_key_expire"]),
                }
            except ValueError:
                logger.warning(f"Invalid expire format for user {user_id}")
        return None

    @staticmethod
    def delete(user_id: int) -> None:
        KeyManager._update_user_data(user_id, {
            "bot_key": None,
            "bot_key_expire": None,
            "status": "inactive"
        })
        logger.info(f"Deleted key for user {user_id}")

    @staticmethod
    def is_valid(user_id: int) -> Tuple[bool, Optional[str]]:
        key_data = KeyManager.get_key_data(user_id)
        if not key_data:
            return False, None
        if datetime.now() > key_data["expire"]:
            KeyManager.delete(user_id)
            return False, None
        return True, key_data["key"]

    @staticmethod
    def revoke_key(user_id: int, admin_id: int) -> bool:
        if admin_id not in ADMIN_IDS:
            return False
        KeyManager.delete(user_id)
        logger.info(f"Admin {admin_id} revoked key for user {user_id}")
        return True

# ==================== UTILS ====================
def format_remaining(expire_time: datetime) -> str:
    delta = expire_time - datetime.now()
    if delta.total_seconds() <= 0:
        return "Expired"
    days = delta.days
    hours, rem = divmod(delta.seconds, 3600)
    minutes, seconds = divmod(rem, 60)

    if days > 0:
        return f"{days}d {hours}h {minutes}m"
    elif hours > 0:
        return f"{hours}h {minutes}m"
    elif minutes > 0:
        return f"{minutes}m {seconds}s"
    return f"{seconds}s"

def format_expire(expire_time: datetime) -> str:
    return expire_time.strftime("%d %b %Y • %I:%M %p")

def get_main_keyboard() -> ReplyKeyboardMarkup:
    keyboard = ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    buttons = [
        KeyboardButton("🔑 Generate Key"),
        KeyboardButton("📋 My Key"),
        KeyboardButton("✅ Check Key"),
        KeyboardButton("❓ Help")
    ]
    keyboard.add(*buttons)
    return keyboard

# ==================== BOT COMMANDS ====================
@bot.message_handler(commands=["start"])
def cmd_start(msg):
    user_id = msg.from_user.id
    name = msg.from_user.first_name or "there"
    
    # Check if user joined channels
    eligible, message = is_user_eligible(user_id)
    
    if not eligible:
        welcome_text = (
            f"👋 *Welcome to KeyMaster Bot, {name}!*\n\n"
            f"{message}\n\n"
            f"_Please join both channels first, then click the verification button below._"
        )
        bot.send_message(msg.chat.id, welcome_text, reply_markup=get_force_join_keyboard())
        logger.info(f"User {user_id} blocked due to not joining channels")
        return
    
    welcome_text = (
        f"👋 *Welcome to KeyMaster Bot, {name}!*\n\n"
        f"🔐 I provide secure, time-limited access keys.\n"
        f"⏱️ Each key is valid for `{KEY_VALIDITY_HOURS} hours`.\n\n"
        f"📌 *Quick Commands:*\n"
        f"┌ `/key` → Generate a new key\n"
        f"├ `/mykey` → Show your active key\n"
        f"├ `/check` → Verify key status\n"
        f"├ `/stats` → Your usage statistics\n"
        f"└ `/help` → Full command list\n\n"
        f"_Tap a button below or type a command!_"
    )
    
    bot.send_message(msg.chat.id, welcome_text, reply_markup=get_main_keyboard())
    logger.info(f"New user started: {user_id} ({name})")

@bot.callback_query_handler(func=lambda call: call.data == "check_join")
def check_join_callback(call):
    user_id = call.from_user.id
    eligible, message = is_user_eligible(user_id)
    
    if eligible:
        bot.answer_callback_query(call.id, "✅ Verified! You can now use the bot.")
        bot.edit_message_text(
            "✅ *Verification Successful!*\n\nYou have joined all required channels.\nUse /key to generate your first key.",
            call.message.chat.id,
            call.message.message_id,
            reply_markup=None
        )
        # Send main menu
        cmd_start(call.message)
    else:
        bot.answer_callback_query(call.id, "❌ You haven't joined all channels yet!", show_alert=True)

@bot.message_handler(commands=["help"])
def cmd_help(msg):
    help_text = (
        f"📖 *KeyMaster Bot Help*\n\n"
        f"*/key* — Generate a new {KEY_VALIDITY_HOURS}-hour key\n"
        f"*/mykey* — Show your active key details\n"
        f"*/check* — Verify if your key is still valid\n"
        f"*/stats* — View your key usage statistics\n"
        f"*/help* — Show this help message\n\n"
        f"💡 *Pro Tip:* You can also use the buttons below!\n"
        f"⚠️ *Note:* You can generate up to {MAX_KEYS_PER_USER_PER_DAY} keys per day."
    )
    bot.send_message(msg.chat.id, help_text, reply_markup=get_main_keyboard())

@bot.message_handler(commands=["key"])
def cmd_key(msg):
    user_id = msg.from_user.id
    
    # Check force join first
    eligible, join_msg = is_user_eligible(user_id)
    if not eligible:
        bot.send_message(
            msg.chat.id,
            f"🔴 *Access Denied*\n\n{join_msg}\n\nPlease join both channels first.",
            reply_markup=get_force_join_keyboard()
        )
        return
    
    is_valid, existing_key = KeyManager.is_valid(user_id)

    if is_valid:
        key_data = KeyManager.get_key_data(user_id)
        remaining = format_remaining(key_data["expire"])
        bot.send_message(
            msg.chat.id,
            f"⚠️ *You already have an active key!*\n\n"
            f"🔑 `{existing_key}`\n"
            f"⏳ *Remaining:* `{remaining}`\n"
            f"📅 *Expires:* `{format_expire(key_data['expire'])}`\n\n"
            f"_Send /key again to replace it with a new one._"
        )
        return

    can_gen, rate_msg = KeyManager.can_generate_key(user_id)
    if not can_gen:
        bot.send_message(msg.chat.id, f"🚫 *Rate Limit Exceeded*\n\n{rate_msg}")
        return

    new_key = KeyManager.generate()
    expire_time = datetime.now() + timedelta(hours=KEY_VALIDITY_HOURS)

    if KeyManager.save(user_id, new_key, expire_time):
        logger.info(f"New key issued to user {user_id}: {new_key}")
        bot.send_message(
            msg.chat.id,
            f"✅ *Key Generated Successfully!*\n\n"
            f"🔑 `{new_key}`\n\n"
            f"⏳ *Valid for:* `{KEY_VALIDITY_HOURS} hours`\n"
            f"📅 *Expires at:* `{format_expire(expire_time)}`\n\n"
            f"_Use /check anytime to verify your key._",
            reply_markup=get_main_keyboard()
        )
    else:
        bot.send_message(
            msg.chat.id,
            "❌ *Failed to save your key.* Please try again later."
        )

@bot.message_handler(commands=["check"])
def cmd_check(msg):
    user_id = msg.from_user.id
    
    # Check force join
    eligible, join_msg = is_user_eligible(user_id)
    if not eligible:
        bot.send_message(msg.chat.id, f"🔴 *Access Denied*\n\n{join_msg}", reply_markup=get_force_join_keyboard())
        return
    
    is_valid, key = KeyManager.is_valid(user_id)

    if not is_valid:
        bot.send_message(
            msg.chat.id,
            "❌ *No active key found!*\n\nUse /key to generate one.",
            reply_markup=get_main_keyboard()
        )
        return

    key_data = KeyManager.get_key_data(user_id)
    remaining = format_remaining(key_data["expire"])
    bot.send_message(
        msg.chat.id,
        f"✅ *Key Status: ACTIVE*\n\n"
        f"🔑 `{key}`\n"
        f"⏳ *Remaining:* `{remaining}`\n"
        f"📅 *Expires:* `{format_expire(key_data['expire'])}`"
    )

@bot.message_handler(commands=["mykey"])
def cmd_mykey(msg):
    user_id = msg.from_user.id
    
    # Check force join
    eligible, join_msg = is_user_eligible(user_id)
    if not eligible:
        bot.send_message(msg.chat.id, f"🔴 *Access Denied*\n\n{join_msg}", reply_markup=get_force_join_keyboard())
        return
    
    is_valid, key = KeyManager.is_valid(user_id)

    if not is_valid:
        bot.send_message(
            msg.chat.id,
            "❌ *No active key!*\n\nUse /key to generate one.",
            reply_markup=get_main_keyboard()
        )
        return

    key_data = KeyManager.get_key_data(user_id)
    remaining = format_remaining(key_data["expire"])
    bot.send_message(
        msg.chat.id,
        f"🔑 *Your Key*\n\n"
        f"`{key}`\n\n"
        f"⏳ *Time Remaining:* `{remaining}`\n"
        f"📅 *Expires:* `{format_expire(key_data['expire'])}`"
    )

@bot.message_handler(commands=["stats"])
def cmd_stats(msg):
    user_id = msg.from_user.id
    
    # Check force join
    eligible, join_msg = is_user_eligible(user_id)
    if not eligible:
        bot.send_message(msg.chat.id, f"🔴 *Access Denied*\n\n{join_msg}", reply_markup=get_force_join_keyboard())
        return
    
    data = Firebase.get(f"userinfo/{user_id}")
    
    if not data:
        bot.send_message(msg.chat.id, "📭 No usage data found. Generate your first key with /key!")
        return
    
    key_history = data.get("key_history", {})
    total_keys = sum(key_history.values())
    last_gen = data.get("last_key_generated", "Never")
    if last_gen != "Never":
        last_gen = datetime.fromisoformat(last_gen).strftime("%d %b %Y, %H:%M")
    
    stats_text = (
        f"📊 *Your Statistics*\n\n"
        f"🔑 Total keys generated: `{total_keys}`\n"
        f"📅 Keys today: `{key_history.get(datetime.now().strftime('%Y-%m-%d'), 0)}`\n"
        f"⏰ Last key generation: `{last_gen}`\n"
        f"🎯 Daily limit: `{MAX_KEYS_PER_USER_PER_DAY}` keys"
    )
    bot.send_message(msg.chat.id, stats_text)

# ==================== ADMIN COMMANDS ====================
@bot.message_handler(commands=["broadcast"])
def cmd_broadcast(msg):
    if msg.from_user.id not in ADMIN_IDS:
        bot.reply_to(msg, "⛔ Admin only command.")
        return
    
    parts = msg.text.split(" ", 1)
    if len(parts) < 2:
        bot.reply_to(msg, "Usage: /broadcast <message>")
        return
    
    message = parts[1]
    users = Firebase.get("userinfo") or {}
    sent = 0
    for uid in users:
        try:
            bot.send_message(int(uid), f"📢 *Announcement*\n\n{message}")
            sent += 1
        except:
            pass
    
    bot.reply_to(msg, f"✅ Broadcast sent to {sent} users.")

@bot.message_handler(commands=["revoke"])
def cmd_revoke(msg):
    if msg.from_user.id not in ADMIN_IDS:
        bot.reply_to(msg, "⛔ Admin only command.")
        return
    
    parts = msg.text.split()
    if len(parts) != 2 or not parts[1].isdigit():
        bot.reply_to(msg, "Usage: /revoke <user_id>")
        return
    
    target_id = int(parts[1])
    if KeyManager.revoke_key(target_id, msg.from_user.id):
        bot.reply_to(msg, f"✅ Revoked key for user `{target_id}`.")
        try:
            bot.send_message(target_id, "🔴 Your key has been revoked by an administrator.")
        except:
            pass
    else:
        bot.reply_to(msg, "❌ Failed to revoke or user has no active key.")

# ==================== BUTTON HANDLERS ====================
@bot.message_handler(func=lambda m: m.text == "🔑 Generate Key")
def btn_key(m):
    cmd_key(m)

@bot.message_handler(func=lambda m: m.text == "📋 My Key")
def btn_mykey(m):
    cmd_mykey(m)

@bot.message_handler(func=lambda m: m.text == "✅ Check Key")
def btn_check(m):
    cmd_check(m)

@bot.message_handler(func=lambda m: m.text == "❓ Help")
def btn_help(m):
    cmd_help(m)

# ==================== UNKNOWN COMMAND ====================
@bot.message_handler(func=lambda m: True)
def unknown_cmd(msg):
    if msg.text and msg.text.startswith("/"):
        bot.send_message(
            msg.chat.id,
            "❓ Unknown command. Use /help to see all available commands.",
            reply_markup=get_main_keyboard()
        )

# ==================== IN-LINE MODE ====================
@bot.inline_handler(lambda query: True)
def inline_query(query):
    user_id = query.from_user.id
    
    # Check force join for inline mode
    eligible, _ = is_user_eligible(user_id)
    
    if eligible:
        is_valid, key = KeyManager.is_valid(user_id)
        if is_valid:
            r = telebot.types.InlineQueryResultArticle(
                id="1",
                title="🔑 Your Active Key",
                description=f"Valid key: {key}",
                input_message_content=telebot.types.InputTextMessageContent(
                    f"🔑 Your active key: `{key}`"
                )
            )
        else:
            r = telebot.types.InlineQueryResultArticle(
                id="2",
                title="❌ No Active Key",
                description="Use /key to generate one",
                input_message_content=telebot.types.InputTextMessageContent(
                    "No active key. Use /key to generate one."
                )
            )
    else:
        r = telebot.types.InlineQueryResultArticle(
            id="3",
            title="🔴 Join Required",
            description="Join channels first",
            input_message_content=telebot.types.InputTextMessageContent(
                "You must join the required channels first. Send /start to get the links."
            )
        )
    bot.answer_inline_query(query.id, [r])

# ==================== LAUNCH ====================
if __name__ == "__main__":
    logger.info("=" * 50)
    logger.info("🤖 KEYMASTER BOT v2.0 (WITH FORCE JOIN)")
    logger.info(f"⏰ {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    logger.info(f"🔑 Key validity: {KEY_VALIDITY_HOURS} hours")
    logger.info(f"📢 Force join channels: {[c['username'] for c in FORCE_JOIN_CHANNELS]}")
    logger.info(f"👥 Admins: {ADMIN_IDS}")
    logger.info("=" * 50)

    try:
        bot.infinity_polling(timeout=30, long_polling_timeout=20)
    except KeyboardInterrupt:
        logger.info("Bot stopped by user.")
    except Exception as e:
        logger.critical(f"Bot crashed: {e}", exc_info=True)