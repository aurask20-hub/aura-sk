#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OTP / Virtual Number Telegram Bot  (single file: bot.py)
=======================================================
Install :  pip install -U "python-telegram-bot>=22.5" httpx aiohttp
Run     :  BOT_TOKEN="123:ABC" OWNER_IDS="111111,222222" python bot.py
           (অথবা নিচের BOT_TOKEN / OWNER_IDS সরাসরি এডিট করো)

* রঙিন বাটন = Telegram Bot API 9.4 এর `style` (primary=নীল, success=সবুজ, danger=লাল)
  যেসব Telegram ক্লায়েন্ট সাপোর্ট করে না, সেখানে বাটন সাধারণ রঙে দেখাবে — বট ঠিকই চলবে।
* Web Admin Panel: owner sends /adminkey to the bot -> paste that key in the app login
* OTP আসে ArzenSms API দিয়ে: Admin Panel -> 🔌 API Settings -> Set API Key
  (সার্ভিস, দেশ, OTP রিওয়ার্ড সবকিছু ওখান থেকেই সেট হয়)
"""
import os, re, io, time, html, json, base64, hmac, struct, random, sqlite3, asyncio, logging, secrets, contextvars
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from aiohttp import web
from telegram import (Update, InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton,
                      ReplyKeyboardMarkup, CopyTextButton)
from telegram.error import BadRequest, TelegramError
from telegram.ext import (Application, CommandHandler, MessageHandler, CallbackQueryHandler,
                          ContextTypes, filters)

# ───────────────────────────── CONFIG ─────────────────────────────
BOT_TOKEN = os.getenv("BOT_TOKEN", "PUT_YOUR_BOT_TOKEN_HERE")
OWNER_IDS = {int(x) for x in os.getenv("OWNER_IDS", "123456789").split(",") if x.strip()}
BRAND = os.getenv("BRAND", "ZYNEX")
DB_PATH = os.getenv("DB_PATH", "bot.db")
TZ = ZoneInfo(os.getenv("TZ_NAME", "Asia/Dhaka"))

logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
for _n in ("httpx", "httpcore", "aiohttp.access"):      # these log full URLs (bot token) — keep them quiet
    logging.getLogger(_n).setLevel(logging.WARNING)
log = logging.getLogger("bot")
H = "HTML"
esc = lambda s: html.escape(str(s))

# ───────────────────────────── DATABASE ─────────────────────────────
con = sqlite3.connect(DB_PATH, check_same_thread=False)
con.row_factory = sqlite3.Row
con.executescript("""
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT, username TEXT, joined INTEGER,
  balance REAL DEFAULT 0, otp_count INTEGER DEFAULT 0, refs INTEGER DEFAULT 0, ref_by INTEGER,
  banned INTEGER DEFAULT 0, last_get INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY AUTOINCREMENT, api_id INTEGER, user_id INTEGER,
  service TEXT, country TEXT, number TEXT, status TEXT DEFAULT 'pending', otp TEXT, reward REAL DEFAULT 0,
  ts INTEGER, expires INTEGER);
CREATE INDEX IF NOT EXISTS orders_api ON orders(api_id);
CREATE TABLE IF NOT EXISTS channels(id INTEGER PRIMARY KEY AUTOINCREMENT, chat TEXT, link TEXT);
CREATE TABLE IF NOT EXISTS admins(id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER, type TEXT, amount REAL, ts REAL);
CREATE TABLE IF NOT EXISTS withdrawals(id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER, method TEXT,
  account TEXT, amount REAL, status TEXT DEFAULT 'pending', ts REAL);
CREATE TABLE IF NOT EXISTS lb_history(id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS tempmail(uid INTEGER PRIMARY KEY, address TEXT, password TEXT, token TEXT);
""")
for _c in ("api_token TEXT", "lang TEXT DEFAULT ''"):
    try:
        con.execute("ALTER TABLE users ADD COLUMN " + _c)
    except sqlite3.OperationalError:
        pass
con.commit()


def q(sql, a=()):
    return con.execute(sql, a).fetchall()


def q1(sql, a=()):
    return con.execute(sql, a).fetchone()


def x(sql, a=()):
    c = con.execute(sql, a)
    con.commit()
    return c


# ───────────────────────────── LANGUAGE (Bangla / English) ─────────────────────────────
CUR_LANG = contextvars.ContextVar("lang", default="en")
LANG_TXT = "🌐 <b>Select your language</b>\nআপনার ভাষা নির্বাচন করুন"
LANG_KB = lambda: IK([[B("🇧🇩 বাংলা", "lg:bn", "s"), B("🇬🇧 English", "lg:en", "p")]])
BNT = {
    "start_text": "👋 <b>স্বাগতম {name}!</b>\n\nভার্চুয়াল নম্বর নিন এবং সাথে সাথে OTP পান।\nনিচের মেনু থেকে বেছে নিন 👇",
    "get_text": "📞 <b>সার্ভিস বেছে নিন</b>\nযে সার্ভিসের নম্বর দরকার সেটা বাছুন:",
    "country_text": "🌍 <b>দেশ বেছে নিন</b>",
    "traffic_text": "🚦 <b>স্টক লেভেল</b>",
    "refer_text": "🎁 <b>রেফার করুন ও আয় করুন</b>\nপ্রতিটি জয়েনে বন্ধুকে ইনভাইট করে <b>{reward}</b> আয় করুন!",
    "withdraw_text": "💸 <b>উইথড্র</b>\nপেমেন্ট মেথড বেছে নিন:",
    "support_text": "🛟 <b>লাইভ সাপোর্ট</b>\nনিচে আপনার মেসেজ লিখুন। অ্যাডমিন এখানেই রিপ্লাই দেবে।",
}
LABELS_BN = {"get": "📞 নম্বর নিন", "traffic": "🚦 ট্রাফিক", "twofa": "🔐 2FA অনলাইন", "refer": "🎁 রেফার",
             "profile": "👤 আমার প্রোফাইল", "lb": "🏆 লিডারবোর্ড", "support": "🛟 সাপোর্ট",
             "admin": "⚙️ অ্যাডমিন প্যানেল", "tmail": "📧 টেম্প মেইল", "api": "🔑 API নিন"}
_BN = {
    "No numbers available right now.": "এই মুহূর্তে কোনো নম্বর নেই।", "Please try again later.": "পরে আবার চেষ্টা করুন।",
    "Live stock is unavailable right now.": "লাইভ স্টক এখন পাওয়া যাচ্ছে না।", "No numbers in stock for": "স্টকে নম্বর নেই:",
    "Any Country": "যেকোনো দেশ", "Service:": "সার্ভিস:", "Session expired, please open Get Number again.": "সেশন শেষ, আবার নম্বর নিন চাপুন।",
    "Please wait": "অপেক্ষা করুন", "before requesting again.": "আবার চাওয়ার আগে।", "Getting your number...": "নম্বর নেওয়া হচ্ছে...",
    "No numbers available": "কোনো নম্বর নেই", "for this selection right now.": "এই নির্বাচনে এখন।",
    "Try another country or try again shortly.": "অন্য দেশ বেছে নিন বা একটু পরে চেষ্টা করুন।", "Try Again": "আবার চেষ্টা",
    "Change Number": "নম্বর বদলান", "Change Country": "দেশ বদলান", "Cancel Number": "নম্বর বাতিল", "Number cancelled.": "নম্বর বাতিল হয়েছে।",
    "Already finished": "ইতিমধ্যে শেষ", "Wait Here Your OTP Coming Soon": "এখানে অপেক্ষা করুন, OTP আসছে", "Valid for": "মেয়াদ", "min": "মিনিট",
    "OTP Received!": "OTP পেয়েছেন!", "Code:": "কোড:", "Reward:": "রিওয়ার্ড:", "Number expired": "নম্বরের মেয়াদ শেষ",
    "No OTP received. Please take a new number.": "OTP আসেনি। নতুন নম্বর নিন।", "OTP Group": "OTP গ্রুপ",
    "Live data unavailable right now.": "লাইভ ডাটা এখন নেই।", "No live traffic right now.": "এখন কোনো লাইভ ট্রাফিক নেই।", "ranges": "রেঞ্জ", " ago": " আগে",
    "My Profile": "আমার প্রোফাইল", "Balance:": "ব্যালেন্স:", "OTP Received:": "প্রাপ্ত OTP:", "Referrals:": "রেফারেল:", "Joined:": "যোগ দিয়েছেন:",
    "Name:": "নাম:", "Withdraw": "উইথড্র", "History": "হিস্ট্রি", "Language": "ভাষা", "Language changed": "ভাষা পরিবর্তন হয়েছে",
    "Your referrals:": "আপনার রেফারেল:", "Your link:": "আপনার লিংক:", "Share Link": "লিংক শেয়ার",
    "Close": "বন্ধ", "Cancel": "বাতিল", "Back": "ফিরে যান", "Cancelled.": "বাতিল করা হয়েছে।",
    "You are banned from using this bot.": "আপনি এই বট ব্যবহার করতে নিষিদ্ধ।", "Bot is under maintenance. Please try again later.": "বট মেইনটেনেন্সে আছে। পরে চেষ্টা করুন।",
    "Please join our channels first, then press Verify.": "আগে আমাদের চ্যানেলে জয়েন করুন, তারপর Verify চাপুন।", "Verify": "ভেরিফাই", "Join ": "জয়েন ",
    "Minimum withdraw is": "সর্বনিম্ন উইথড্র", "Your balance:": "আপনার ব্যালেন্স:", "Withdrawals are currently disabled.": "উইথড্র এখন বন্ধ আছে।",
    "Withdrawal History": "উইথড্র হিস্ট্রি", "No withdrawals yet.": "এখনো কোনো উইথড্র নেই।", "Min:": "সর্বনিম্ন:",
    "Send the amount to withdraw via": "যে পরিমাণ তুলবেন তা লিখুন, মেথড:", "Send a valid number.": "সঠিক সংখ্যা লিখুন।",
    "Amount must be between": "পরিমাণ অবশ্যই হতে হবে", "and": "থেকে", "account / wallet / number:": "অ্যাকাউন্ট / ওয়ালেট / নম্বর লিখুন:",
    "Send your": "আপনার", "Insufficient balance.": "ব্যালেন্স যথেষ্ট নয়।", "Withdrawal request": "উইথড্র রিকোয়েস্ট",
    "submitted!": "জমা হয়েছে!", "Amount:": "পরিমাণ:", "We will review it soon.": "শীঘ্রই রিভিউ করা হবে।",
    "approved": "অনুমোদিত", "rejected": "বাতিল", "Contact Support": "সাপোর্টে যোগাযোগ", "End Chat": "চ্যাট শেষ",
    "Message sent to support!": "সাপোর্টে মেসেজ পাঠানো হয়েছে!", "Admin will reply here. You can write more.": "অ্যাডমিন এখানে রিপ্লাই দেবে। আরও লিখতে পারেন।",
    "Reply from Support": "সাপোর্টের রিপ্লাই", "Support is currently disabled.": "সাপোর্ট এখন বন্ধ।",
    "2FA Online": "2FA অনলাইন", "Send your 2FA secret key (Base32):": "আপনার 2FA সিক্রেট কী (Base32) পাঠান:", "2FA Code": "2FA কোড", "Expires in": "মেয়াদ শেষ হবে",
    "Refresh": "রিফ্রেশ", "Invalid secret key. Send a valid Base32 key.": "সিক্রেট কী ভুল। সঠিক Base32 কী পাঠান।",
    "Your Temp Mail": "আপনার টেম্প মেইল", "Inbox": "ইনবক্স", "New Address": "নতুন ঠিকানা", "Inbox is empty.": "ইনবক্স খালি।", "Copy": "কপি",
    "Temp mail service unavailable. Try later.": "টেম্প মেইল সার্ভিস এখন নেই। পরে চেষ্টা করুন।",
    "TODAY'S LEADERBOARD": "আজকের লিডারবোর্ড", "Top OTP Receivers": "সেরা OTP প্রাপক", "Top Referrers": "সেরা রেফারার", "No data yet": "এখনো ডাটা নেই",
    "Yesterday": "গতকাল", "Open Leaderboard": "লিডারবোর্ড খুলুন", "To view today's leaderboard, use the \"Open Leaderboard\" option below.": "আজকের লিডারবোর্ড দেখতে নিচের বাটন চাপুন।",
    "Your App API Key": "আপনার অ্যাপ API কী", "Copy Key": "কী কপি", "New Key": "নতুন কী",
    "Open the app and paste this key. Keep it private — anyone with it can use your account.": "অ্যাপ খুলে এই কী পেস্ট করুন। কাউকে দেবেন না — কী থাকলে যে কেউ আপনার অ্যাকাউন্ট চালাতে পারবে।",
    "The App API is not available right now.": "অ্যাপ API এখন চালু নেই।",
}
_BN = sorted(_BN.items(), key=lambda kv: -len(kv[0]))


def tr(t):
    if CUR_LANG.get() != "bn" or not t:
        return t
    for en, bn in _BN:
        t = t.replace(en, bn)
    return t


def lang_of(uid):
    r = q1("SELECT lang FROM users WHERE id=?", (uid,))
    return r["lang"] if r and r["lang"] else "en"


DEF = {
    "design": "1", "maint": "0", "force_on": "0", "currency": "BDT",
    "api_key": "", "app_on": "1","api_base": "https://arzensms.com/api/v1", "api_services": "",
    "api_countries": "", "svc_rewards": "", "otp_cursor": "", "apk_id": "",
    "fake_on": "0", "fake_interval": "60", "fake_len": "6",
    "fake_services": "Facebook\nWhatsApp\nTelegram\nInstagram",
    "fake_prefixes": "88017\n88018\n88019\n88016",
    "fake_templates": "{service} code: {code}\nYour {service} verification code is {code}\n<#> {code} is your {service} code",
    "otp_format": "normal", "otp_btn_mode": "normal", "otp_btn_link": "",
    "number_mask": "XXXX", "fwd_groups": "",
    "withdraw_on": "1", "min_withdraw": "50", "otp_reward": "0.7", "refer_reward": "0.2",
    "cooldown": "10", "support_on": "1", "support_link": "",
    "support_chat": "0", "w_methods": "bKash\nNagad\nBinance", "w_group": "0",
    "tm_on": "0", "lb_photos": "0", "lb_yday": "1", "lb_photo": "", "lb_cut": "0", "lb_last_day": "",
    "cols": "2", "emojis": "{}", "bubble_on": "1", "logo": "", "logo_v": "", "admin_token": "",
    "rules_text": "🏆 Receive more OTPs and invite more friends to reach the top of the leaderboard!",
    "start_text": "👋 <b>Welcome {name}!</b>\n\nGet virtual numbers and receive OTP instantly.\nChoose an option from the menu below 👇",
    "get_text": "📞 <b>Select a service</b>\nChoose the service you need a number for:",
    "country_text": "🌍 <b>Select a country</b>",
    "traffic_text": "🚦 <b>STOCK LEVEL</b>",
    "refer_text": "🎁 <b>Refer & Earn</b>\nInvite friends and earn <b>{reward}</b> for every join!",
    "withdraw_text": "💸 <b>Withdrawal</b>\nChoose a payment method:",
    "support_text": "🛟 <b>Live Support</b>\nPlease type your message below. Our admin will reply here.",
}
LABELS = {"get": "📞 Get Number", "traffic": "🚦 Traffic", "twofa": "🔐 2FA Online", "refer": "🎁 Refer",
          "profile": "👤 My Profile", "lb": "🏆 Leaderboard", "support": "🛟 Support",
          "admin": "⚙️ Admin Panel", "tmail": "📧 Temp Mail", "api": "🔑 Get API"}


def S(k):
    if k in BNT and CUR_LANG.get() == "bn":
        r = q1("SELECT v FROM settings WHERE k=?", (k + "_bn",))
        return r["v"] if r else BNT[k]
    r = q1("SELECT v FROM settings WHERE k=?", (k,))
    return r["v"] if r else DEF.get(k, "")


def setS(k, v):
    x("INSERT OR REPLACE INTO settings(k,v) VALUES(?,?)", (k, str(v)))


SI = lambda k: int(float(S(k) or 0))
SF = lambda k: float(S(k) or 0)
ST = lambda k: S(k) == "1"
SL = lambda k: [l for l in S(k).split("\n") if l.strip()]
onoff = lambda k: "ON" if ST(k) else "OFF"
CUR = lambda: S("currency")
money = lambda v: f"{v:.2f} {CUR()}"


def lbl(k, lang=None):
    if (lang or CUR_LANG.get()) == "bn":
        return LABELS_BN[k]
    return S("lbl_" + k) or LABELS[k]


def is_admin(uid):
    return uid in OWNER_IDS or q1("SELECT 1 FROM admins WHERE id=?", (uid,)) is not None


def all_admins():
    return list(OWNER_IDS | {r["id"] for r in q("SELECT id FROM admins")})


def now_day():
    return datetime.now(TZ).strftime("%Y-%m-%d")


def day_start(offset=0):
    d = datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=offset)
    return d.timestamp()


# ───────────────────────────── BUTTON HELPERS (colors) ─────────────────────────────
# st: 'p' = primary(blue)  's' = success(green)  'd' = danger(red)
def ekey(t):
    return re.sub(r"^[^\w]+", "", t or "").strip().lower()


def EM():
    try:
        return json.loads(S("emojis") or "{}")
    except Exception:
        return {}


def B(text, cb=None, st=None, url=None, copy=None):
    return (text, cb, st, url, copy)


def _style(st, i):
    if not st:
        return None
    if st == "d":
        return "danger"
    if S("design") == "2":                      # Design 2 = colours alternate
        return ("primary", "success")[i % 2]
    return {"p": "primary", "s": "success"}[st]


def _icon(text):
    em = EM().get(ekey(text))
    return em, (re.sub(r"^[^\w(]+", "", text).strip() if em else text)


def _ibtn(spec, i):
    text, cb, st, url, copy = spec
    ak = {}
    s = _style(st, i)
    if s:
        ak["style"] = s
    em, text = _icon(text)
    text = tr(text)
    if em:
        ak["icon_custom_emoji_id"] = em
    kw = {"api_kwargs": ak} if ak else {}
    if url:
        return InlineKeyboardButton(text, url=url, **kw)
    if copy:
        return InlineKeyboardButton(text, copy_text=CopyTextButton(copy), **kw)
    return InlineKeyboardButton(text, callback_data=cb or "noop", **kw)


def IK(rows):
    i = 0
    out = []
    for row in rows:
        r = []
        for spec in row:
            r.append(_ibtn(spec, i))
            i += 1
        if r:
            out.append(r)
    return InlineKeyboardMarkup(out)


def RK(rows, ph=None):
    i = 0
    out = []
    for row in rows:
        r = []
        for text, st in row:
            ak = {}
            s = _style(st, i)
            if s:
                ak["style"] = s
            em, t2 = _icon(text)
            if em:
                ak["icon_custom_emoji_id"] = em
                text = t2
            text = tr(text)
            r.append(KeyboardButton(text, api_kwargs=ak) if ak else KeyboardButton(text))
            i += 1
        out.append(r)
    return ReplyKeyboardMarkup(out, resize_keyboard=True, input_field_placeholder=ph)


def user_kb(uid):
    rows = [[(lbl("get"), "s"), (lbl("traffic"), "p")],
            [(lbl("twofa"), "p"), (lbl("refer"), "s")],
            [(lbl("profile"), "p"), (lbl("lb"), "p")]]
    if ST("tm_on"):
        rows.append([(lbl("tmail"), "s")])
    rows.append([(lbl("support"), "d"), (lbl("api"), "s")])
    if is_admin(uid):
        rows.append([(lbl("admin"), "d")])
    return RK(rows, "Menu")


def admin_kb():
    return RK([[("🏆 Leaderboard System", "s")],
               [("💎 Leaderboard Management", "p")],
               [("🔌 API Settings", "s"), ("📢 Broadcast Message", "s")],
               [("⚙️ System Settings", "s"), ("👥 All User Info", "s")],
               [(f"🌟 Switch Design (Now: {S('design')})", "p")],
               [("🔙 Back to Main Menu", "d")]])


# ───────────────────────────── SEND HELPERS ─────────────────────────────
async def send(ctx, chat, text, markup=None, **kw):
    text = tr(text)
    return await ctx.bot.send_message(chat, text, parse_mode=H, reply_markup=markup,
                                      disable_web_page_preview=True, **kw)


async def edit(qy, text, markup=None):
    text = tr(text)
    try:
        await qy.edit_message_text(text, parse_mode=H, reply_markup=markup, disable_web_page_preview=True)
    except BadRequest as e:
        if "not modified" not in str(e).lower():
            await qy.message.chat.send_message(text, parse_mode=H, reply_markup=markup, disable_web_page_preview=True)


CLOSE = [B("❌ Close", "close", "d")]

# ───────────────────────────── USERS / GATE ─────────────────────────────
def _touch(u, ref=None):
    r = q1("SELECT * FROM users WHERE id=?", (u.id,))
    name = (u.full_name or "User")[:60]
    if r:
        x("UPDATE users SET name=?, username=? WHERE id=?", (name, u.username or "", u.id))
        return False
    refby = ref if ref and ref != u.id and q1("SELECT 1 FROM users WHERE id=?", (ref,)) else None
    x("INSERT INTO users(id,name,username,joined,ref_by) VALUES(?,?,?,?,?)",
      (u.id, name, u.username or "", int(time.time()), refby))
    if refby:
        rw = SF("refer_reward")
        x("UPDATE users SET balance=balance+?, refs=refs+1 WHERE id=?", (rw, refby))
        x("INSERT INTO events(uid,type,amount,ts) VALUES(?,?,?,?)", (refby, "ref", rw, time.time()))
    return True


def touch(u, ref=None):
    new = _touch(u, ref)
    CUR_LANG.set(lang_of(u.id))
    return new


async def not_joined(ctx, uid):
    bad = []
    for c in q("SELECT * FROM channels"):
        try:
            m = await ctx.bot.get_chat_member(c["chat"], uid)
            if m.status in ("left", "kicked"):
                bad.append(c)
        except TelegramError:
            pass
    return bad


async def gate(update, ctx):
    u = update.effective_user
    cid = update.effective_chat.id
    if is_admin(u.id):
        return True
    r = q1("SELECT banned FROM users WHERE id=?", (u.id,))
    if r and r["banned"]:
        await send(ctx, cid, "🚫 You are banned from using this bot.")
        return False
    if ST("maint"):
        await send(ctx, cid, "🛠 Bot is under maintenance. Please try again later.")
        return False
    if ST("force_on"):
        bad = await not_joined(ctx, u.id)
        if bad:
            rows = []
            for c in bad:
                link = c["link"] or ("https://t.me/" + c["chat"].lstrip("@") if c["chat"].startswith("@") else "")
                if link:
                    rows.append([B("📢 Join " + c["chat"], url=link, st="p")])
            rows.append([B("✅ Verify", "verify", "s")])
            await send(ctx, cid, "🔒 <b>Please join our channels first, then press Verify.</b>", IK(rows))
            return False
    return True


# ───────────────────────────── /start ─────────────────────────────
async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = update.effective_user
    ref = None
    if ctx.args and ctx.args[0].startswith("ref_"):
        try:
            ref = int(ctx.args[0][4:])
        except ValueError:
            pass
    new = touch(u, ref)
    if new:
        for a in all_admins():
            try:
                await send(ctx, a, f"🆕 New user: <a href='tg://user?id={u.id}'>{esc(u.full_name)}</a> (<code>{u.id}</code>)")
            except TelegramError:
                pass
    ctx.user_data.pop("st", None)
    if not (q1("SELECT lang FROM users WHERE id=?", (u.id,))["lang"]):
        return await send(ctx, u.id, LANG_TXT, LANG_KB())
    if not await gate(update, ctx):
        return
    await send(ctx, u.id, S("start_text").replace("{name}", esc(u.first_name)), user_kb(u.id))


async def cmd_admin(update, ctx):
    if is_admin(update.effective_user.id):
        await send(ctx, update.effective_chat.id, "👑 <b>Admin Panel</b>", admin_kb())


async def cmd_cancel(update, ctx):
    ctx.user_data.pop("st", None)
    await send(ctx, update.effective_chat.id, "✅ Cancelled.", user_kb(update.effective_user.id))


# ───────────────────────────── ArzenSms API ─────────────────────────────
_http = None
_cache = {}
PER_PAGE = 24
TRANSIENT = ("busy", "provider_error", "rate_limited", "network", "maintenance")


async def api(method, path, timeout=20, **kw):
    """ArzenSms call. Returns (True, data) or (False, {'code','message','retry_after'})."""
    global _http
    key = S("api_key")
    if not key:
        return False, {"code": "no_key", "message": "API key is not set (Admin Panel → API Settings).", "retry_after": 0}
    if _http is None:
        _http = httpx.AsyncClient()
    try:
        r = await _http.request(method, (S("api_base") or DEF["api_base"]).rstrip("/") + path,
                                headers={"X-API-Key": key}, timeout=timeout, **kw)
        j = r.json()
    except Exception as e:
        return False, {"code": "network", "message": f"Network error: {type(e).__name__}", "retry_after": 3}
    if j.get("ok"):
        return True, j["data"]
    e = j.get("error") or {}
    return False, {"code": e.get("code", "error"), "message": e.get("message", "Unknown error"),
                   "retry_after": int(e.get("retry_after") or 0)}


async def api_cached(path, ttl=300, **params):
    key = path + str(sorted(params.items()))
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return True, hit[1]
    ok, d = await api("GET", path, params=params or None)
    if ok:
        _cache[key] = (time.time(), d)
    return ok, d


_svc = {}          # short id -> service name (callback_data is limited to 64 bytes)


def sid(name):
    for i, n in _svc.items():
        if n.lower() == name.lower():
            return i
    _svc[len(_svc) + 1] = name
    return len(_svc)


def sname(i):
    return _svc.get(i)


async def live_services():
    """Services that have numbers in stock right now (None = API problem)."""
    ok, d = await api_cached("/hot", 60)
    if not ok:
        return None
    allowed = {a.lower() for a in SL("api_services")}
    out = {}
    for h in d:
        n = (h.get("service") or "").strip()
        if not n or re.fullmatch(r"[\d+ ]+", n) or (allowed and n.lower() not in allowed):
            continue
        e = out.setdefault(n.lower(), [n, 0])
        e[1] += len(h.get("ranges") or [])
    return sorted(out.values(), key=lambda e: -e[1])


async def live_countries(service):
    """Countries that have numbers in stock for this service (None = API problem)."""
    ok, d = await api_cached("/ranges", 60, service=service, per_page=200, minutes=30)
    if not ok:
        return None
    allowed = {a.lower() for a in SL("api_countries")}
    out = {}
    for it in d.get("items", []):
        c = (it.get("country") or "").strip()
        if c and not (allowed and c.lower() not in allowed):
            out[c] = out.get(c, 0) + 1
    return sorted(out.items(), key=lambda e: (-e[1], e[0]))


async def get_number(service, country):
    body = {"service": service}
    if country:
        body["country"] = country
    for _ in range(3):
        ok, d = await api("POST", "/numbers", json=body)
        if ok or d["code"] not in TRANSIENT:
            return ok, d
        await asyncio.sleep(min(d["retry_after"] or 2, 5))
    return ok, d


def reward_for(service):
    for ln in SL("svc_rewards"):
        n, _, v = ln.partition("=")
        if n.strip().lower() == service.lower():
            try:
                return float(v)
            except ValueError:
                pass
    return SF("otp_reward")


async def cancel_orders(uid):
    for o in q("SELECT * FROM orders WHERE user_id=? AND status='pending'", (uid,)):
        x("UPDATE orders SET status='cancelled' WHERE id=?", (o["id"],))
        await api("POST", f"/numbers/{o['api_id']}/cancel")


# ───────────────────────────── GET NUMBER ─────────────────────────────
async def show_services(update, ctx, qy=None):
    svcs = (await live_services()) if S("api_key") else []
    if not svcs:
        txt = ("❌ <b>Live stock is unavailable right now.</b>\nPlease try again later." if svcs is None
               else "❌ <b>No numbers available right now.</b>\nPlease try again later.")
        kb = IK([CLOSE])
    else:
        btns = [B(f"📱 {n} ({c})", f"gs:{sid(n)}", "p" if i % 2 else "s") for i, (n, c) in enumerate(svcs[:40])]
        txt, kb = S("get_text"), IK([btns[i:i + 2] for i in range(0, len(btns), 2)])
    if qy:
        await edit(qy, txt, kb)
    else:
        await send(ctx, update.effective_chat.id, txt, kb)


async def show_countries(qy, si, page=0):
    service = sname(si)
    if not service:
        return await edit(qy, "❌ Session expired. Please open Get Number again.", IK([[B("🔙 Back", "gn", "d")]]))
    cs = await live_countries(service)
    if not cs:
        return await edit(qy, f"❌ No numbers in stock for <b>{esc(service)}</b> right now." if cs is not None
                          else "❌ Live stock is unavailable right now.", IK([[B("🔙 Back", "gn", "d")]]))
    cols = max(1, SI("cols"))
    chunk = cs[page * PER_PAGE:(page + 1) * PER_PAGE]
    btns = [B(f"{c} ({n})", f"gc:{si}:{c[:40]}", "p" if i % 2 else "s") for i, (c, n) in enumerate(chunk)]
    rows = [[B("🌐 Any Country", f"gc:{si}:*", "p")]]
    rows += [btns[i:i + cols] for i in range(0, len(btns), cols)]
    nav = []
    if page > 0:
        nav.append(B("⬅️ Prev", f"gp:{si}:{page - 1}", "p"))
    if (page + 1) * PER_PAGE < len(cs):
        nav.append(B("Next ➡️", f"gp:{si}:{page + 1}", "p"))
    if nav:
        rows.append(nav)
    rows.append([B("🔙 Back", "gn", "d")])
    await edit(qy, f"{S('country_text')}\nService: <b>{esc(service)}</b>", IK(rows))


async def take_number(uid, service, country):
    """Shared by the bot and the App API. Returns (True, order) or (False, {'code','message',...})."""
    u = q1("SELECT * FROM users WHERE id=?", (uid,))
    wait = SI("cooldown") - (int(time.time()) - (u["last_get"] or 0))
    if wait > 0:
        return False, {"code": "cooldown", "message": f"Please wait {wait}s before requesting again.", "wait": wait}
    x("UPDATE users SET last_get=? WHERE id=?", (int(time.time()), uid))
    await cancel_orders(uid)                      # old unreceived number is released
    ok, d = await get_number(service, "" if country in ("", "*") else country)
    if not ok:
        x("UPDATE users SET last_get=0 WHERE id=?", (uid,))
        return False, d
    num = d.get("no_plus_number") or d["number"]
    cname = d.get("country") or (country if country not in ("", "*") else "Any")
    exp = int(d.get("expires_at") or time.time() + 600)
    oid = x("INSERT INTO orders(api_id,user_id,service,country,number,ts,expires) VALUES(?,?,?,?,?,?,?)",
            (d["id"], uid, service, cname, num, int(time.time()), exp)).lastrowid
    return True, {"id": oid, "number": num, "service": service, "country": cname, "expires_at": exp, "status": "pending"}


async def give_number(ctx, qy, uid, si, country):
    service = sname(si)
    if not service:
        return await qy.answer(tr("Session expired, please open Get Number again."), show_alert=True)
    u = q1("SELECT * FROM users WHERE id=?", (uid,))
    wait = SI("cooldown") - (int(time.time()) - (u["last_get"] or 0))
    if wait > 0:
        return await qy.answer(tr(f"⏳ Please wait {wait}s before requesting again."), show_alert=True)
    await qy.answer(tr("⏳ Getting your number..."))
    ok, d = await take_number(uid, service, country)
    if not ok:
        msg = ("❌ <b>No numbers available</b> for this selection right now.\nTry another country or try again shortly."
               if d["code"] == "out_of_stock" else f"❌ {esc(d['message'])}")
        return await edit(qy, msg, IK([[B("🔄 Try Again", f"gc:{si}:{country}", "p"), B("🔙 Back", f"gs:{si}", "d")]]))
    num, exp = d["number"], d["expires_at"]
    rows = [[B(f"📋 +{num}", st="s", copy="+" + num)],
            [B("🔄 Change Number", f"gc:{si}:{country}", "p"), B("🌍 Change Country", f"gs:{si}", "p")],
            [B("❌ Cancel Number", f"cn:{d['id']}", "d")]]
    link = S("otp_btn_link")
    if link.startswith("http"):
        rows.append([B("📢 OTP Group", url=link, st="s")])
    rows.append([B("🔙 Back", "gn", "d")])
    await edit(qy, f"📱 <b>{esc(service)}</b> • {esc(d['country'])}\n\n📞 <code>+{num}</code>\n\n"
                   f"⏳ <b>Wait Here Your OTP Coming Soon</b>\n<i>Valid for {max(1, round((exp - time.time()) / 60))} min</i>",
               IK(rows))


# ───────────────────────────── OTP DELIVERY ─────────────────────────────
def mask_num(n):
    return "+" + n[:5] + S("number_mask") + n[-4:]


def otp_buttons(ctx_uname=None):
    link = S("otp_btn_link")
    rows = []
    bot = f"https://t.me/{ctx_uname}" if ctx_uname else None
    if S("otp_btn_mode") == "table":
        r = []
        if bot:
            r.append(B("🤖 Bot", url=bot, st="p"))
        if link.startswith("http"):
            r.append(B("📢 Channel", url=link, st="s"))
        if r:
            rows.append(r)
    else:
        if link.startswith("http"):
            rows.append([B("📢 Join Channel", url=link, st="p")])
        if bot:
            rows.append([B("🤖 Get Number", url=bot, st="s")])
    return IK(rows) if rows else None


def group_text(service, country, number, code, raw=""):
    fm = S("otp_format")
    m = mask_num(number)
    if fm == "compact":
        return f"🔔 {esc(service)} | <code>{m}</code> | <code>{code}</code>"
    if fm == "detailed":
        return (f"🔔 <b>New OTP</b>\n━━━━━━━━━━━━\n📲 Service: <b>{esc(service)}</b>\n🌍 Country: {esc(country)}\n"
                f"📞 Number: <code>{m}</code>\n🔑 Code: <code>{code}</code>\n🕒 {datetime.now(TZ).strftime('%H:%M:%S')}\n"
                f"💬 <i>{esc(raw[:120])}</i>")
    return f"🔔 <b>{esc(service)}</b> OTP\n📞 <code>{m}</code>\n🔑 <code>{code}</code>"


async def push_groups(ctx, text):
    uname = ctx.bot_data.get("uname")
    targets = [g for g in SL("fwd_groups")]
    for g in targets:
        try:
            await send(ctx, int(g), text, otp_buttons(uname))
        except Exception as e:
            log.warning("forward fail %s %s", g, e)


async def deliver_otp(app, api_id, code, raw=""):
    """Credits the reward once per number and tells the user."""
    code = code or (re.search(r"\d{4,8}", raw) or [None])[0]
    o = q1("SELECT * FROM orders WHERE api_id=? AND status='pending'", (api_id,))
    if not o or not code:
        return
    reward = reward_for(o["service"])
    CUR_LANG.set(lang_of(o["user_id"]))
    if x("UPDATE orders SET status='done', otp=?, reward=? WHERE id=? AND status='pending'",
         (code, reward, o["id"])).rowcount != 1:
        return
    x("UPDATE users SET balance=balance+?, otp_count=otp_count+1 WHERE id=?", (reward, o["user_id"]))
    x("INSERT INTO events(uid,type,amount,ts) VALUES(?,?,?,?)", (o["user_id"], "otp", reward, time.time()))
    try:
        await send(app, o["user_id"],
                   f"✅ <b>OTP Received!</b>\n\n📲 {esc(o['service'])} • {esc(o['country'])}\n"
                   f"📞 <code>+{o['number']}</code>\n🔑 Code: <code>{esc(code)}</code>\n\n💰 Reward: +{money(reward)}",
                   IK([[B(f"📋 {code}", st="s", copy=code)]]))
    except TelegramError:
        pass
    await push_groups(app, group_text(o["service"], o["country"], o["number"], code, raw))


async def otp_worker(app):
    """ONE loop follows the ArzenSms /otps cursor for all users."""
    while True:
        try:
            if not S("api_key"):
                await asyncio.sleep(10)
                continue
            if S("otp_cursor") == "":                    # first run / key changed: start after newest OTP
                ok, d = await api("GET", "/otps", params={"limit": 1})
                if not ok:
                    await asyncio.sleep(max(5, d["retry_after"]))
                    continue
                setS("otp_cursor", d[0]["otp_id"] if d else 0)
            t0 = time.time()
            ok, d = await api("GET", "/otps", timeout=40, params={"after_id": SI("otp_cursor"), "wait": 25})
            if not ok:
                if d["code"] == "unauthorized":
                    log.warning("ArzenSms: wrong API key")
                await asyncio.sleep(max(5, d["retry_after"]))
                continue
            for o in d:
                await deliver_otp(app, o["id"], o.get("otp") or "", o.get("message") or "")
                setS("otp_cursor", max(SI("otp_cursor"), o["otp_id"]))
            if not d and time.time() - t0 < 3:
                await asyncio.sleep(3)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("otp worker: %s", e)
            await asyncio.sleep(5)


async def expire_loop(app):
    """Numbers past their deadline: last API check (never lose an OTP), then mark expired."""
    while True:
        try:
            await asyncio.sleep(20)
            for o in q("SELECT * FROM orders WHERE status='pending' AND expires<?", (int(time.time()) - 15,)):
                ok, d = await api("GET", f"/numbers/{o['api_id']}")
                if ok and d.get("status") == "success" and d.get("otp"):
                    await deliver_otp(app, o["api_id"], d["otp"], d.get("message") or "")
                    continue
                if not ok and d["code"] in TRANSIENT:
                    continue
                if x("UPDATE orders SET status='expired' WHERE id=? AND status='pending'", (o["id"],)).rowcount:
                    CUR_LANG.set(lang_of(o["user_id"]))
                    try:
                        await send(app, o["user_id"], f"⌛ <b>Number expired</b>\n📞 <code>+{o['number']}</code>\n"
                                                      "No OTP received. Please take a new number.")
                    except TelegramError:
                        pass
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("expire loop: %s", e)


# ───────────────────────────── TRAFFIC / PROFILE / REFER / LEADERBOARD ─────────────────────────────
async def do_traffic(update, ctx):
    ok, d = await api_cached("/hot", 60)
    out = [S("traffic_text"), "━━━━━━━━━━━━━━"]
    if not ok:
        out.append("❌ Live data unavailable right now.")
    elif not d:
        out.append("No live traffic right now.")
    else:
        for h in d[:15]:
            ago = max(0, int(time.time()) - int(h["last_at"])) // 60
            out.append(f"🔥 <b>{esc(h['service'])}</b> — {len(h['ranges'])} ranges • {ago}m ago")
    await send(ctx, update.effective_chat.id, "\n".join(out), IK([CLOSE]))


async def do_profile(update, ctx):
    u = q1("SELECT * FROM users WHERE id=?", (update.effective_user.id,))
    txt = (f"👤 <b>My Profile</b>\n━━━━━━━━━━━━━━\n🆔 ID: <code>{u['id']}</code>\n📛 Name: {esc(u['name'])}\n"
           f"💰 Balance: <b>{money(u['balance'])}</b>\n🔑 OTP Received: {u['otp_count']}\n👥 Referrals: {u['refs']}\n"
           f"📅 Joined: {datetime.fromtimestamp(u['joined'], TZ).strftime('%d %b %Y')}")
    await send(ctx, u["id"], txt, IK([[B("💸 Withdraw", "wd", "s"), B("📜 History", "wh", "p")], [B("🌐 Language", "lgs", "p")], CLOSE]))


async def do_refer(update, ctx):
    uid = update.effective_user.id
    u = q1("SELECT refs FROM users WHERE id=?", (uid,))
    link = f"https://t.me/{ctx.bot_data['uname']}?start=ref_{uid}"
    txt = (S("refer_text").replace("{reward}", money(SF("refer_reward"))) +
           f"\n\n👥 Your referrals: <b>{u['refs']}</b>\n🔗 Your link:\n<code>{link}</code>")
    await send(ctx, uid, txt, IK([[B("📤 Share Link", st="p", url=f"https://t.me/share/url?url={link}")], CLOSE]))


def board_block(since, until=None, limit=10):
    until = until or time.time() + 1
    medals = ["🥇", "🥈", "🥉"] + ["🔹"] * 20
    out = []
    for title, typ in (("🔑 Top OTP Receivers", "otp"), ("👥 Top Referrers", "ref")):
        rs = q("""SELECT e.uid, COUNT(*) c, u.name FROM events e LEFT JOIN users u ON u.id=e.uid
                  WHERE e.type=? AND e.ts>=? AND e.ts<? GROUP BY e.uid ORDER BY c DESC LIMIT ?""",
               (typ, since, until, limit))
        out.append(f"<b>{title}</b>")
        out += [f"{medals[i]} {esc(r['name'])} — <b>{r['c']}</b>" for i, r in enumerate(rs)] or ["<i>No data yet</i>"]
        out.append("")
    return "\n".join(out)


def today_board():
    since = max(day_start(), SF("lb_cut"))
    t = f"🏆 <b>TODAY'S LEADERBOARD</b> ({now_day()})\n\n" + board_block(since)
    if ST("lb_yday"):
        t += "\n📅 <b>Yesterday</b>\n" + board_block(day_start(-1), day_start(), 3)
    return t + "\n" + S("rules_text")


async def do_leaderboard(update, ctx):
    await send(ctx, update.effective_chat.id,
               '🏆 To view today\'s leaderboard, use the "Open Leaderboard" option below.',
               IK([[B("🏅 Open Leaderboard", "lb:open", "p")]]))


async def send_board(ctx, chat):
    txt = today_board()
    ph = S("lb_photo")
    if ST("lb_photos") and ph:
        try:
            return await ctx.bot.send_photo(chat, ph, caption=txt[:1000], parse_mode=H, reply_markup=IK([CLOSE]))
        except TelegramError:
            pass
    await send(ctx, chat, txt, IK([CLOSE]))


def archive_day(label):
    txt = board_block(max(day_start(), SF("lb_cut")))
    x("INSERT INTO lb_history(day,text) VALUES(?,?)", (label, txt))
    setS("lb_cut", time.time())


# ───────────────────────────── WITHDRAW ─────────────────────────────
async def wd_start(qy, ctx):
    if not ST("withdraw_on"):
        return await qy.answer("❌ Withdrawals are currently disabled.", show_alert=True)
    u = q1("SELECT * FROM users WHERE id=?", (qy.from_user.id,))
    if u["balance"] < SF("min_withdraw"):
        return await qy.answer(f"❌ Minimum withdraw is {money(SF('min_withdraw'))}.\nYour balance: {money(u['balance'])}",
                               show_alert=True)
    ms = SL("w_methods")
    rows = [[B("💳 " + m, f"wm:{i}", "s" if i % 2 else "p")] for i, m in enumerate(ms)]
    rows.append(CLOSE)
    await send(ctx, u["id"], S("withdraw_text") + f"\n\n💰 Balance: <b>{money(u['balance'])}</b>", IK(rows))


async def wd_history(qy, ctx):
    rs = q("SELECT * FROM withdrawals WHERE uid=? ORDER BY id DESC LIMIT 10", (qy.from_user.id,))
    ic = {"pending": "⏳", "approved": "✅", "rejected": "❌"}
    txt = "📜 <b>Withdrawal History</b>\n\n" + ("\n".join(
        f"{ic[r['status']]} #{r['id']} • {r['method']} • {money(r['amount'])} • {r['status']}" for r in rs) or "No withdrawals yet.")
    await send(ctx, qy.from_user.id, txt, IK([CLOSE]))


# ───────────────────────────── SUPPORT ─────────────────────────────
async def do_support(update, ctx):
    ctx.user_data["st"] = ("support",)
    rows = []
    if S("support_link").startswith("http"):
        rows.append([B("💬 Contact Support", url=S("support_link"), st="p")])
    rows.append([B("❌ End Chat", "se_u", "d")])
    await send(ctx, update.effective_chat.id, S("support_text"), IK(rows))


async def support_msg(update, ctx):
    m, u = update.effective_message, update.effective_user
    head = (f"📩 <b>New Support Message</b>\n👤 {esc(u.full_name)} | "
            f"{'@' + u.username if u.username else 'no username'}\n🆔 <code>{u.id}</code>\n──────────\n")
    chat = int(S("support_chat") or 0)
    targets = [chat] if chat else all_admins()
    kb = IK([[B("↩️ Reply", f"sr:{u.id}", "s"), B("❌ End Chat", f"se:{u.id}", "d")]])
    for t in targets:
        try:
            if m.text:
                await send(ctx, t, head + esc(m.text), kb)
            else:
                await send(ctx, t, head + "(media below)", kb)
                await m.copy(t)
        except TelegramError:
            pass
    await send(ctx, u.id, "✅ <b>Message sent to support!</b>\nAdmin will reply here. You can write more.",
               IK([[B("❌ End Chat", "se_u", "d")]]))


# ───────────────────────────── 2FA ─────────────────────────────
def totp(secret, t=None):
    s = secret.replace(" ", "").upper()
    key = base64.b32decode(s + "=" * (-len(s) % 8))
    ctr = int((t or time.time()) // 30)
    h = hmac.new(key, struct.pack(">Q", ctr), "sha1").digest()
    o = h[-1] & 15
    return str((struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 10 ** 6).zfill(6)


def twofa_msg(secret):
    left = 30 - int(time.time()) % 30
    return f"🔐 <b>2FA Code</b>\n\n🔑 <code>{totp(secret)}</code>\n⏳ Expires in <b>{left}s</b>"


async def do_twofa(update, ctx):
    ctx.user_data["st"] = ("2fa",)
    await send(ctx, update.effective_chat.id, "🔐 <b>2FA Online</b>\nSend your 2FA secret key (Base32):",
               IK([[B("❌ Cancel", "close", "d")]]))


# ───────────────────────────── TEMP MAIL (mail.tm) ─────────────────────────────
async def tm_req(method, path, token=None, **kw):
    h = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(base_url="https://api.mail.tm", timeout=20) as c:
        r = await c.request(method, path, headers=h, **kw)
        r.raise_for_status()
        return r.json()


async def tm_new(ctx, uid):
    dom = (await tm_req("GET", "/domains"))["hydra:member"][0]["domain"]
    addr = "".join(random.choices("abcdefghijklmnopqrstuvwxyz0123456789", k=10)) + "@" + dom
    pw = "".join(random.choices("abcdefghijklmnopqrstuvwxyz0123456789", k=12))
    await tm_req("POST", "/accounts", json={"address": addr, "password": pw})
    tok = (await tm_req("POST", "/token", json={"address": addr, "password": pw}))["token"]
    x("INSERT OR REPLACE INTO tempmail VALUES(?,?,?,?)", (uid, addr, pw, tok))
    return addr


async def do_tmail(update, ctx):
    uid = update.effective_user.id
    r = q1("SELECT * FROM tempmail WHERE uid=?", (uid,))
    try:
        addr = r["address"] if r else await tm_new(ctx, uid)
    except Exception:
        return await send(ctx, uid, "❌ Temp mail service unavailable. Try later.")
    await send(ctx, uid, f"📧 <b>Your Temp Mail</b>\n<code>{addr}</code>",
               IK([[B("📬 Inbox", "tm:in", "p"), B("🔄 New Address", "tm:new", "s")],
                   [B("📋 Copy", st="s", copy=addr)], CLOSE]))


async def tm_inbox(ctx, uid):
    r = q1("SELECT * FROM tempmail WHERE uid=?", (uid,))
    if not r:
        return "No address yet."
    try:
        ms = (await tm_req("GET", "/messages", token=r["token"]))["hydra:member"]
    except Exception:
        return "❌ Could not load inbox."
    if not ms:
        return "📭 Inbox is empty."
    return "\n\n".join(f"📨 <b>{esc(m['from']['address'])}</b>\n{esc(m['subject'])}\n<i>{esc(m.get('intro', '')[:150])}</i>"
                       for m in ms[:10])


# ───────────────────────────── ADMIN: PANELS ─────────────────────────────
def P_sys():
    return ("⚙️ <b>System Settings</b>\nManage advanced bot configurations below:",
            IK([[B("🔗 Force Join System", "pn:force", "p"), B("👮 Admin Management", "pn:adm", "s")],
                [B("📡 OTP Group", "pn:otpg", "s"), B("💰 Balance / Users", "pn:bal", "s")],
                [B("🧰 Panel Management", "pn:pm", "s"), B("🔌 API Settings", "pn:api", "s")],
                [B(f"💎 {BRAND.title()} Control", "pn:zy", "p"), B("🌟 Premium Emoji", "pn:emoji", "s")],
                [B("🎨 Menu Design", "pn:menu", "p"), B(f"📨 Fake OTP: {onoff('fake_on')}", "pn:fake", "s")],
                [B("📧 Temp Mail System", "pn:tm", "p"), B("🛟 Support System", "pn:supp", "s")],
                [B("💾 Backup / Restore", "pn:bk", "s")],
                [B("🔙 Back to Admin", "adm", "d")]]))


def P_force():
    rows = [[B(f"🔴 STATUS: {onoff('force_on')}", "tg:force_on:force", "p")]]
    for c in q("SELECT * FROM channels"):
        rows.append([B(f"❌ Delete: {c['chat']}", f"fc:del:{c['id']}", "d")])
    rows += [[B("➕ Add Channel", "sp:addch:force", "s")], [B("🔙 Back", "pn:sys", "d")]]
    return "🔗 <b>FORCE JOIN SYSTEM</b>\nManage channels below:", IK(rows)


def P_adm():
    rows = []
    for a in q("SELECT id FROM admins"):
        rows.append([B(f"❌ Remove {a['id']}", f"ad:del:{a['id']}", "d")])
    rows += [[B("➕ Add Admin", "sp:addadm:adm", "s")], [B("🔙 Back", "pn:sys", "d")]]
    return ("👮 <b>ADMIN MANAGEMENT</b>\nOwners: " + ", ".join(f"<code>{o}</code>" for o in OWNER_IDS) +
            "\nOnly owners can add/remove admins."), IK(rows)


def P_otpg():
    fmt = S("otp_format").title()
    return ("📡 <b>OTP GROUP MANAGEMENT</b>\nManage settings below:",
            IK([[B(f"📝 Format: {fmt}", "cy:otp_format:otpg", "p")],
                [B("🔗 Edit OTP Button Link", "sp:otp_btn_link:otpg", "p")],
                [B(f"🎭 Number Mask: {S('number_mask')}", "sp:number_mask:otpg", "p")],
                [B("🔘 Normal Buttons" + (" ✔" if S("otp_btn_mode") == "normal" else ""), "sv:otp_btn_mode:normal:otpg", "s"),
                 B("🧮 Table Buttons" + (" ✔" if S("otp_btn_mode") == "table" else ""), "sv:otp_btn_mode:table:otpg", "s")],
                [B("➕ Add Forward Group", "sp:fwd_groups:otpg", "s")],
                [B("🔙 Back", "pn:sys", "d")]]))


def P_zy():
    return (f"🦊 <b>{BRAND} CONTROL PANEL</b>",
            IK([[B(f"💳 WITHDRAW: {onoff('withdraw_on')}", "tg:withdraw_on:zy", "p")],
                [B(f"🪙 MIN WITHDRAW: {S('min_withdraw')}", "sp:min_withdraw:zy", "s"),
                 B(f"🔑 OTP REWARD: {S('otp_reward')}", "sp:otp_reward:zy", "p")],
                [B(f"🎁 REFER REWARD: {S('refer_reward')}", "sp:refer_reward:zy", "s"),
                 B(f"⏱ COOLDOWN: {S('cooldown')}s", "sp:cooldown:zy", "p")],
                [B(f"🧑‍💼 SUPPORT LINK: {onoff('support_on')}", "tg:support_on:zy", "s"),
                 B("💳 W. METHODS", "sp:w_methods:zy", "p")],
                [B("🏦 W. GROUP", "sp:w_group:zy", "s"), B("🔙 BACK", "pn:sys", "d")]]))


def P_bal():
    r = q1("SELECT COUNT(*) c, COALESCE(SUM(balance),0) t FROM users")
    return (f"💰 <b>Balance Management</b>\n👥 Users: {r['c']}\n💵 Total balance: <b>{money(r['t'])}</b>",
            IK([[B("➕ Add to ALL Users", "ba:+", "s"), B("➖ Deduct from ALL", "ba:-", "d")],
                [B("👤 Single User", "um:find", "p")],
                [B("🔙 Back", "pn:sys", "d")]]))


def P_api():
    key = S("api_key")
    st = q1("SELECT COUNT(*) c, COALESCE(SUM(status='done'),0) s FROM orders WHERE ts>=?", (day_start(),))
    return (f"🔌 <b>API SETTINGS</b> (ArzenSms)\n━━━━━━━━━━━━━━\n"
            f"🔑 Key: {'✅ ****' + esc(key[-4:]) if key else '❌ Not set'}\n"
            f"🌐 Base: <code>{esc(S('api_base'))}</code>\n"
            f"🛎 Services: {esc(', '.join(SL('api_services')) or 'All in stock')}\n"
            f"🌍 Countries: {esc(', '.join(SL('api_countries')) or 'All in stock')}\n"
            f"💰 Default OTP reward: <b>{money(SF('otp_reward'))}</b>\n"
            f"🎯 Service rewards: {esc(', '.join(SL('svc_rewards')) or '—')}\n"
            f"📦 APK: {'✅ uploaded' if S('apk_id') else '❌ Not uploaded'}\n"
            f"📊 Today: {st['c']} numbers • {st['s']} OTP",
            IK([[B("🔑 Set API Key", "sp:api_key:api", "s"), B("🧪 Test Connection", "api:test", "p")],
                [B("🛎 Services", "sp:api_services:api", "s"), B("🌍 Countries", "sp:api_countries:api", "p")],
                [B(f"💰 OTP Reward: {S('otp_reward')}", "sp:otp_reward:api", "s"),
                 B("🎯 Service Rewards", "sp:svc_rewards:api", "p")],
                [B("🌐 Base URL", "sp:api_base:api", "p")],
                [B(f"📱 App API: {onoff('app_on')}", "tg:app_on:api", "s")],
                [B("📦 Upload APK", "sp:apk:api", "s")],
                [B("🔙 Back to Admin", "adm", "d")]]))


def P_fake():
    return ("📨 <b>Fake OTP Settings</b>\nManage Fake SMS Generator system below:",
            IK([[B(f"✅ STATUS: {onoff('fake_on')}", "tg:fake_on:fake", "d")],
                [B(f"⏲ Timer Interval: {S('fake_interval')}s", "sp:fake_interval:fake", "p")],
                [B("🛎 Manage Services", "sp:fake_services:fake", "s"), B("🔢 Manage Prefixes", "sp:fake_prefixes:fake", "p")],
                [B("✉️ Manage SMS Templ.", "sp:fake_templates:fake", "s"), B(f"🔡 OTP Code Length: {S('fake_len')}", "sp:fake_len:fake", "p")],
                [B("🧪 Test Inbox OTP", "fk:test", "p")],
                [B("🔙 Back", "pn:sys", "d")]]))


def P_supp():
    return (f"🛟 <b>Support System</b>\nStatus: {onoff('support_on')}\nSupport chat: <code>{S('support_chat')}</code> (0 = all admins)",
            IK([[B(f"🛟 Support: {onoff('support_on')}", "tg:support_on:supp", "p")],
                [B("🔗 Support Link", "sp:support_link:supp", "s")],
                [B("💬 Support Chat ID", "sp:support_chat:supp", "s")],
                [B("🔙 Back", "pn:sys", "d")]]))


def P_tm():
    return ("📧 <b>Temp Mail System</b>\nUsers can create disposable inboxes (mail.tm).",
            IK([[B(f"STATUS: {onoff('tm_on')}", "tg:tm_on:tm", "p")], [B("🔙 Back", "pn:sys", "d")]]))


def P_pm():
    return ("🧰 <b>Panel Management</b>",
            IK([[B(f"🛠 Maintenance: {onoff('maint')}", "tg:maint:pm", "p")],
                [B("💱 Currency: " + CUR(), "sp:currency:pm", "s")],
                [B("♻️ Reset Leaderboard Data", "pm:reset", "d")],
                [B("🔙 Back", "pn:sys", "d")]]))


def P_bk():
    return ("💾 <b>Backup / Restore</b>",
            IK([[B("📤 Download Backup", "bk:send", "s"), B("📥 Restore Backup", "sp:restore:bk", "p")],
                [B("🔙 Back", "pn:sys", "d")]]))


def P_menu():
    return ("🎨 <b>Menu Design</b>\nSelect a menu block to edit its Body Text. You can use HTML tags & {name}/{reward}.",
            IK([[B("✏️ Edit /start Menu", "sp:start_text:menu", "p")],
                [B("📞 Edit GET NUMBER", "sp:get_text:menu", "s"), B("🌍 Edit Select Country", "sp:country_text:menu", "s")],
                [B("🚦 Edit TRAFFIC", "sp:traffic_text:menu", "p"), B("🎁 Edit Refer", "sp:refer_text:menu", "p")],
                [B("💸 Edit WITHDRAWAL", "sp:withdraw_text:menu", "d"), B("🛟 Edit SUPPORT", "sp:support_text:menu", "d")],
                [B("🔘 Main Menu Buttons", "pn:lbls", "s")],
                [B(f"🧱 Country Layout: {S('cols')} col", "cy:cols:menu", "p")],
                [B("🟢 Reset Defaults", "mn:reset", "s")],
                [B("🔙 Back", "pn:sys", "d")]]))


def P_lbls():
    rows = [[B(f"✏️ {lbl(k)}", f"sp:lbl_{k}:lbls", "p" if i % 2 else "s")] for i, k in enumerate(LABELS)]
    rows.append([B("🔙 Back", "pn:menu", "d")])
    return "🔘 <b>Main Menu Buttons</b>\nTap to rename:", IK(rows)


def P_emoji():
    n = len(EM())
    return (f"🌟 <b>Premium Emoji</b>\nButtons with premium icons: <b>{n}</b>\n\n"
            "Press <b>Set Icon</b>, then send a message like:\n<code>[premium emoji] Get Number</code>\n"
            "(premium emoji + exact button name, e.g. <i>Used Numbers</i>, <i>Back</i>, <i>Close</i>)",
            IK([[B("➕ Set Icon", "sp:emoji:emoji", "s"), B("🗑 Clear All", "em:clear", "d")],
                [B("🔙 Back", "pn:sys", "d")]]))


def P_lbm():
    return ("💎 <b>Leaderboard Management</b>",
            IK([[B(f"📷 Photos: {onoff('lb_photos')}", "tg:lb_photos:lbm", "p"),
                 B(f"🌅 Yesterday: {onoff('lb_yday')}", "tg:lb_yday:lbm", "p")],
                [B("🖼 Set Photo", "sp:lb_photo:lbm", "s"), B("📜 Rules Text", "sp:rules_text:lbm", "s")],
                [B("🏆 Today's Board", "lb:today", "s"), B("📚 History", "lb:hist", "s")],
                [B("🛑 End Day Now", "lb:end", "d")],
                [B("❌ Close", "close", "d")]]))


PANELS = {"sys": P_sys, "force": P_force, "adm": P_adm, "otpg": P_otpg, "zy": P_zy, "fake": P_fake,
          "supp": P_supp, "tm": P_tm, "pm": P_pm, "bk": P_bk, "menu": P_menu, "lbls": P_lbls,
          "emoji": P_emoji, "lbm": P_lbm, "api": P_api, "bal": P_bal}

# key -> (prompt, kind, panel)   kind: int float list lines str<N> special
SP = {
    "api_key": ("Send your <b>ArzenSms API key</b> (zx_...).\nThe message will be deleted after saving:", "special"),
    "api_base": ("Send the API base URL (default <code>https://arzensms.com/api/v1</code>):", "str200"),
    "api_services": ("Users already see every service that has numbers <b>in stock</b>.\nTo show only some of them, send the names "
                     "separated by comma:\n<i>Facebook, IMO, WhatsApp</i>\nSend <code>-</code> to show all in-stock services:", "list"),
    "api_countries": ("Users already see every country that has numbers in stock.\nTo allow only some, send the names separated by "
                      "comma exactly as in ArzenSms:\n<i>Togo, Ivory Coast</i>\nSend <code>-</code> to allow all:", "list"),
    "svc_rewards": ("Send <b>reward per service</b>, one per line:\n<code>WhatsApp=0.8\nTelegram=0.5</code>\n"
                    "Other services use the default OTP reward. Send <code>-</code> to clear:", "rewards"),
    "min_withdraw": ("Send new <b>minimum withdraw</b> amount:", "float"),
    "otp_reward": ("Send <b>reward per OTP</b>:", "float"),
    "refer_reward": ("Send <b>reward per referral</b>:", "float"),
    "cooldown": ("Send <b>cooldown seconds</b> between number requests:", "int"),
    "w_methods": ("Send withdraw methods separated by comma:\n<i>bKash, Nagad, Binance</i>", "list"),
    "w_group": ("Send <b>withdraw request group/chat ID</b> (0 = send to admins):", "int"),
    "otp_btn_link": ("Send the <b>OTP button link</b> (https://t.me/yourchannel):", "str300"),
    "number_mask": ("Send what to show in place of ****  (e.g. <code>ZYNEX</code> or <code>XXXX</code> or <code>***</code>) max 20 chars:", "str20"),
    "fwd_groups": ("Send <b>forward group/channel ID</b> to add (OTPs are posted there). Send <code>clear</code> to remove all:", "fwd"),
    "fake_interval": ("Send fake OTP <b>interval in seconds</b>:", "int"),
    "fake_len": ("Send fake <b>OTP code length</b> (4-8):", "int"),
    "fake_services": ("Send services separated by comma:", "list"),
    "fake_prefixes": ("Send number prefixes separated by comma (e.g. 88017,88018):", "list"),
    "fake_templates": ("Send SMS templates, one per line. Use <code>{service}</code> and <code>{code}</code>:", "lines"),
    "support_link": ("Send <b>support link</b> (https://t.me/username) or <code>-</code> to remove:", "str300"),
    "support_chat": ("Send <b>support chat ID</b> where messages go (0 = all admins):", "int"),
    "currency": ("Send currency code (e.g. BDT, USD):", "str8"),
    "rules_text": ("Send leaderboard <b>rules text</b>:", "str500"),
    "lb_photo": ("Send a <b>photo</b> for the leaderboard:", "photo"),
    "addch": ("Send channel as <code>@username</code>\nor <code>-100123456 https://t.me/+invitelink</code>\n(bot must be admin there):", "special"),
    "addadm": ("Send the <b>user ID</b> of the new admin (owners only):", "special"),
    "emoji": ("Send: <code>[premium emoji] Button Name</code>", "special"),
    "apk": ("Send the app <b>.apk file</b> (as a document). Users get it with their API key:", "special"),
    "restore": ("Send the <b>bot.db backup file</b> to restore:", "special"),
}
for _k in ("start_text", "get_text", "country_text", "traffic_text", "refer_text", "withdraw_text", "support_text"):
    SP[_k] = (f"Send the new text for <b>{_k}</b> (HTML allowed):", "str3000")
for _k in LABELS:
    SP["lbl_" + _k] = (f"Send new label for <b>{LABELS[_k]}</b>:", "str30")

CYCLE = {"otp_format": ["normal", "compact", "detailed"], "otp_btn_mode": ["normal", "table"], "cols": ["1", "2", "3"]}


async def show_panel(ctx, chat, name, qy=None):
    txt, kb = PANELS[name]()
    if qy:
        await edit(qy, txt, kb)
    else:
        await send(ctx, chat, txt, kb)


# ───────────────────────────── ADMIN: ACTIONS ─────────────────────────────
async def adm_userinfo(ctx, chat):
    rs = q("SELECT * FROM users")
    lines = ["ID | Name | Username | Balance | OTP | Refs | Joined | Banned"]
    for u in rs:
        lines.append(f"{u['id']} | {u['name']} | @{u['username']} | {u['balance']:.2f} | {u['otp_count']} | {u['refs']} | "
                     f"{datetime.fromtimestamp(u['joined'], TZ):%Y-%m-%d} | {u['banned']}")
    await send(ctx, chat, f"✅ <b>All User Info Ready!</b>\n👥 Total Users: {len(rs)}")
    f = io.BytesIO("\n".join(lines).encode())
    f.name = "All_Users_Info.txt"
    await ctx.bot.send_document(chat, f)


async def adm_broadcast(ctx, chat, msg):
    users = [r["id"] for r in q("SELECT id FROM users WHERE banned=0")]
    pm = await send(ctx, chat, f"📢 <b>Broadcast Started...</b>\nProgress: 0 / {len(users)}")
    ok = bad = 0
    for i, uid in enumerate(users, 1):
        try:
            await msg.copy(uid)
            ok += 1
        except TelegramError:
            bad += 1
        await asyncio.sleep(0.05)
        if i % 25 == 0:
            try:
                await pm.edit_text(f"📢 <b>Broadcast Started...</b>\nProgress: {i} / {len(users)}", parse_mode=H)
            except TelegramError:
                pass
    await send(ctx, chat, f"✅ <b>Broadcast finished!</b>\nSent: {ok}\nFailed: {bad}")


def user_card(uid):
    u = q1("SELECT * FROM users WHERE id=?", (uid,))
    if not u:
        return None, None
    txt = (f"👤 <b>{esc(u['name'])}</b> (@{esc(u['username'])})\n🆔 <code>{u['id']}</code>\n💰 {money(u['balance'])}\n"
           f"🔑 OTP: {u['otp_count']} | 👥 Refs: {u['refs']}\n🚫 Banned: {'Yes' if u['banned'] else 'No'}")
    kb = IK([[B("✅ Unban" if u["banned"] else "🚫 Ban", f"um:ban:{uid}", "s" if u["banned"] else "d")],
             [B("➕ Add Balance", f"um:bal:{uid}:+", "s"), B("➖ Deduct", f"um:bal:{uid}:-", "d")],
             [B("🔙 Back", "pn:sys", "d")]])
    return txt, kb


# ───────────────────────────── CALLBACKS ─────────────────────────────
USER_CB = {"verify", "close", "gs", "gc", "gn", "gp", "cn", "wd", "wm", "wh", "lb", "noop", "se_u", "tm", "tf", "lg", "lgs", "ak"}


async def on_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    qy = update.callback_query
    d = qy.data or ""
    uid = qy.from_user.id
    head = d.split(":")[0]
    adm = is_admin(uid)
    touch(qy.from_user)
    if (head not in USER_CB or (head == "lb" and d != "lb:open")) and not adm:
        return await qy.answer("⛔ Admins only", show_alert=True)
    if head in ("gs", "gc", "gn", "gp", "wd", "wm", "tm") and not await gate(update, ctx):
        return await qy.answer()
    msg = qy.message
    chat = msg.chat_id
    try:
        # ---------- user side ----------
        if d == "noop":
            return await qy.answer()
        if d == "close":
            await qy.answer()
            return await msg.delete()
        if d == "verify":
            if await gate(update, ctx):
                await qy.answer("✅ Verified!")
                await msg.delete()
                await send(ctx, uid, S("start_text").replace("{name}", esc(qy.from_user.first_name)), user_kb(uid))
            return await qy.answer()
        if d == "lgs":
            await qy.answer()
            return await send(ctx, uid, LANG_TXT, LANG_KB())
        if head == "lg":
            x("UPDATE users SET lang=? WHERE id=?", (d[3:], uid))
            CUR_LANG.set(d[3:])
            await qy.answer("✅")
            await msg.delete()
            if await gate(update, ctx):
                await send(ctx, uid, S("start_text").replace("{name}", esc(qy.from_user.first_name)), user_kb(uid))
            return
        if d == "ak:new":
            await qy.answer()
            return await do_getapi(update, ctx, True)
        if head == "gn":
            await qy.answer()
            return await show_services(update, ctx, qy)
        if head == "gs":
            await qy.answer()
            return await show_countries(qy, int(d[3:]))
        if head == "gp":
            _, si, pg = d.split(":")
            await qy.answer()
            return await show_countries(qy, int(si), int(pg))
        if head == "gc":
            _, si, country = d.split(":", 2)
            return await give_number(ctx, qy, uid, int(si), country)
        if head == "cn":
            if not q1("SELECT 1 FROM orders WHERE id=? AND user_id=? AND status='pending'", (int(d[3:]), uid)):
                return await qy.answer("Already finished", show_alert=True)
            await qy.answer("Cancelled")
            await cancel_orders(uid)
            return await edit(qy, "❌ <b>Number cancelled.</b>", IK([[B("🔙 Back", "gn", "d")]]))
        if d == "wd":
            await qy.answer()
            return await wd_start(qy, ctx)
        if d == "wh":
            await qy.answer()
            return await wd_history(qy, ctx)
        if head == "wm":
            await qy.answer()
            m = SL("w_methods")[int(d[3:])]
            ctx.user_data["st"] = ("wd_amount", m)
            u = q1("SELECT balance FROM users WHERE id=?", (uid,))
            return await send(ctx, uid, f"💰 Balance: <b>{money(u['balance'])}</b>\nMin: {money(SF('min_withdraw'))}\n\n"
                                         f"Send the <b>amount</b> to withdraw via <b>{esc(m)}</b>:", IK([[B("❌ Cancel", "close", "d")]]))
        if d == "se_u":
            ctx.user_data.pop("st", None)
            await qy.answer("Chat ended")
            return await edit(qy, "✅ Support chat ended.", None)
        if head == "tf":
            await qy.answer()
            return await edit(qy, twofa_msg(d[3:]), IK([[B("🔄 Refresh", d, "p")], CLOSE]))
        if head == "tm":
            if d == "tm:new":
                await qy.answer()
                addr = await tm_new(ctx, uid)
                return await edit(qy, f"📧 <b>Your Temp Mail</b>\n<code>{addr}</code>",
                                  IK([[B("📬 Inbox", "tm:in", "p"), B("🔄 New Address", "tm:new", "s")],
                                      [B("📋 Copy", st="s", copy=addr)], CLOSE]))
            await qy.answer()
            r = q1("SELECT address FROM tempmail WHERE uid=?", (uid,))
            txt = f"📧 <code>{r['address'] if r else ''}</code>\n\n" + await tm_inbox(ctx, uid)
            return await edit(qy, txt, IK([[B("🔄 Refresh", "tm:in", "p"), B("🔄 New Address", "tm:new", "s")], CLOSE]))
        if d == "lb:open":
            await qy.answer()
            return await send_board(ctx, uid)

        # ---------- admin: leaderboard ----------
        if head == "lb":
            await qy.answer()
            if d == "lb:ref" or d == "lb:otp":
                t = "ref" if d == "lb:ref" else "otp"
                rs = q("""SELECT e.uid, COUNT(*) c, u.name FROM events e LEFT JOIN users u ON u.id=e.uid
                          WHERE e.type=? GROUP BY e.uid ORDER BY c DESC LIMIT 15""", (t,))
                txt = ("👥 <b>Top Referrers (All Time)</b>\n\n" if t == "ref" else "🔑 <b>Top OTP Receivers (All Time)</b>\n\n")
                txt += "\n".join(f"{i}. {esc(r['name'])} — <b>{r['c']}</b>" for i, r in enumerate(rs, 1)) or "No data."
                return await edit(qy, txt, IK([[B("🔙 Back", "lbmenu", "d")]]))
            if d == "lb:wd":
                rs = q("SELECT w.*, u.name FROM withdrawals w LEFT JOIN users u ON u.id=w.uid ORDER BY w.id DESC LIMIT 15")
                txt = "💸 <b>Withdrawal History</b>\n\n" + ("\n".join(
                    f"#{r['id']} {esc(r['name'])} • {r['method']} • {money(r['amount'])} • {r['status']}" for r in rs) or "None.")
                return await edit(qy, txt, IK([[B("🔙 Back", "lbmenu", "d")]]))
            if d == "lb:today":
                return await send_board(ctx, chat)
            if d == "lb:hist":
                rs = q("SELECT * FROM lb_history ORDER BY id DESC LIMIT 5")
                txt = "📚 <b>Leaderboard History</b>\n\n" + "\n\n".join(f"📅 <b>{r['day']}</b>\n{r['text']}" for r in rs) if rs else "No history yet."
                return await send(ctx, chat, txt[:4000], IK([CLOSE]))
            if d == "lb:end":
                archive_day(now_day() + " (manual)")
                return await send(ctx, chat, "✅ Day ended & archived. Today's board has been reset.", IK([CLOSE]))
        if d == "lbmenu":
            await qy.answer()
            return await edit(qy, "🏆 <b>LEADER BOARD MENU</b>\n<i>Select a category to view the top performers or history.</i>", lb_menu())
        if d == "adm":
            await qy.answer()
            await msg.delete()
            return await send(ctx, chat, "👑 <b>Admin Panel</b>", admin_kb())

        # ---------- admin: panels / settings ----------
        if head == "pn":
            await qy.answer()
            return await show_panel(ctx, chat, d[3:], qy)
        if head == "tg":
            _, k, pn = d.split(":")
            setS(k, "0" if ST(k) else "1")
            await qy.answer("Updated")
            return await show_panel(ctx, chat, pn, qy)
        if head == "sv":
            _, k, v, pn = d.split(":")
            setS(k, v)
            await qy.answer("Updated")
            return await show_panel(ctx, chat, pn, qy)
        if head == "cy":
            _, k, pn = d.split(":")
            opts = CYCLE[k]
            setS(k, opts[(opts.index(S(k)) + 1) % len(opts)] if S(k) in opts else opts[0])
            await qy.answer("Updated")
            return await show_panel(ctx, chat, pn, qy)
        if head == "sp":
            _, k, pn = d.split(":")
            if k == "addadm" and uid not in OWNER_IDS:
                return await qy.answer("Owners only", show_alert=True)
            await qy.answer()
            ctx.user_data["st"] = ("set", k, pn)
            return await send(ctx, chat, SP[k][0], IK([[B("❌ Cancel", "close", "d")]]))
        if head == "ba":
            p = d.split(":")
            await qy.answer()
            if len(p) == 2:
                ctx.user_data["st"] = ("ball", p[1])
                return await send(ctx, chat, f"Send the <b>amount</b> to {'add to' if p[1] == '+' else 'deduct from'} "
                                             "<b>every user</b>:", IK([[B("❌ Cancel", "close", "d")]]))
            done = ctx.bot_data.setdefault("ba_done", set())
            if (chat, msg.message_id) in done:
                return
            done.add((chat, msg.message_id))
            a = float(p[3])
            if p[2] == "+":
                n = x("UPDATE users SET balance=balance+?", (a,)).rowcount
            else:
                n = x("UPDATE users SET balance=MAX(0,balance-?)", (a,)).rowcount
            return await edit(qy, f"✅ <b>Done!</b> {'+' if p[2] == '+' else '-'}{money(a)} applied to <b>{n}</b> users.", IK([CLOSE]))
        if d == "api:test":
            await qy.answer("Testing...")
            ok, me = await api("GET", "/me")
            if not ok:
                txt = f"❌ <b>Failed</b>\n<code>{esc(me['code'])}</code>: {esc(me['message'])}"
            else:
                txt = f"✅ <b>Connected</b>\n👤 {esc(me['username'])}\n💰 Site balance: {me['balance']}"
                ok2, lim = await api("GET", "/limits")
                if ok2:
                    txt += f"\n📊 Active numbers: {lim['active']}/{lim['max_active']}"
            return await send(ctx, chat, txt, IK([CLOSE]))
        if d == "fk:test":
            await qy.answer("Sent")
            return await send(ctx, uid, fake_message()[0])
        if head == "fc" and d.startswith("fc:del:"):
            x("DELETE FROM channels WHERE id=?", (int(d[7:]),))
            await qy.answer("Deleted")
            return await show_panel(ctx, chat, "force", qy)
        if d.startswith("ad:del:"):
            if uid not in OWNER_IDS:
                return await qy.answer("Owners only", show_alert=True)
            x("DELETE FROM admins WHERE id=?", (int(d[7:]),))
            await qy.answer("Removed")
            return await show_panel(ctx, chat, "adm", qy)
        if head == "um":
            parts = d.split(":")
            await qy.answer()
            if parts[1] == "find":
                ctx.user_data["st"] = ("um",)
                return await send(ctx, chat, "👤 Send the <b>user ID</b>:", IK([[B("❌ Cancel", "close", "d")]]))
            if parts[1] == "ban":
                x("UPDATE users SET banned=1-banned WHERE id=?", (int(parts[2]),))
                t, k = user_card(int(parts[2]))
                return await edit(qy, t, k)
            if parts[1] == "bal":
                ctx.user_data["st"] = ("um_bal", int(parts[2]), parts[3])
                return await send(ctx, chat, "Send the <b>amount</b>:")
        if d == "bk:send":
            await qy.answer()
            con.commit()
            with open(DB_PATH, "rb") as fh:
                return await ctx.bot.send_document(chat, fh, filename="bot_backup.db")
        if d == "mn:reset":
            for k in list(SP) + ["cols"]:
                if k in ("start_text", "get_text", "country_text", "traffic_text", "refer_text", "withdraw_text",
                         "support_text", "cols") or k.startswith("lbl_"):
                    x("DELETE FROM settings WHERE k=?", (k,))
            await qy.answer("✅ Defaults restored")
            return await show_panel(ctx, chat, "menu", qy)
        if d == "em:clear":
            setS("emojis", "{}")
            await qy.answer("Cleared")
            return await show_panel(ctx, chat, "emoji", qy)
        if d == "pm:reset":
            x("DELETE FROM events")
            await qy.answer("✅ Leaderboard data cleared", show_alert=True)
            return
        # ---------- support ----------
        if head == "sr":
            await qy.answer()
            ctx.user_data["st"] = ("sreply", int(d[3:]))
            return await send(ctx, chat, f"↩️ Type your reply for <code>{d[3:]}</code>:", IK([[B("❌ Cancel", "close", "d")]]))
        if head == "se":
            await qy.answer("Chat ended")
            try:
                await send(ctx, int(d[3:]), "✅ Support chat was closed by admin.")
            except TelegramError:
                pass
            return await edit(qy, msg.text_html + "\n\n🔒 <i>Closed</i>", None)
        # ---------- withdraw approve/reject ----------
        if head in ("wa", "wr"):
            w = q1("SELECT * FROM withdrawals WHERE id=?", (int(d[3:]),))
            if not w or w["status"] != "pending":
                return await qy.answer("Already processed", show_alert=True)
            if head == "wa":
                x("UPDATE withdrawals SET status='approved' WHERE id=?", (w["id"],))
                note = f"✅ Your withdrawal #{w['id']} of {money(w['amount'])} was <b>approved</b>!"
            else:
                x("UPDATE withdrawals SET status='rejected' WHERE id=?", (w["id"],))
                x("UPDATE users SET balance=balance+? WHERE id=?", (w["amount"], w["uid"]))
                note = f"❌ Your withdrawal #{w['id']} was <b>rejected</b>. Amount refunded."
            try:
                await send(ctx, w["uid"], note)
            except TelegramError:
                pass
            await qy.answer("Done")
            return await edit(qy, msg.text_html + f"\n\n{'✅ APPROVED' if head == 'wa' else '❌ REJECTED'} by {esc(qy.from_user.full_name)}", None)
        await qy.answer()
    except Exception as e:
        log.exception("callback error: %s", e)
        try:
            await qy.answer("⚠️ Error, try again", show_alert=True)
        except TelegramError:
            pass


def lb_menu():
    return IK([[B("👥 Top Referrers", "lb:ref", "p")], [B("🔑 Top OTP Receivers", "lb:otp", "p")],
               [B("💸 Withdrawal History", "lb:wd", "s")], [B("🔙 Back to Admin", "adm", "d")]])


# ───────────────────────────── MESSAGE ROUTER ─────────────────────────────
async def route_menu(update, ctx, k):
    uid = update.effective_user.id
    user_keys = {ekey(lbl(n, lg)): n for n in LABELS for lg in ("en", "bn")}
    if k in user_keys:
        ctx.user_data.pop("st", None)
        if not await gate(update, ctx):
            return True
        n = user_keys[k]
        if n == "admin":
            if is_admin(uid):
                await send(ctx, uid, "👑 <b>Admin Panel</b>", admin_kb())
            return True
        await {"get": show_services, "traffic": do_traffic, "twofa": do_twofa, "refer": do_refer,
               "profile": do_profile, "lb": do_leaderboard, "support": do_support, "tmail": do_tmail, "api": do_getapi}[n](update, ctx)
        return True
    if not is_admin(uid):
        return False
    ADM = [("leaderboard system", None), ("leaderboard management", None), ("api settings", None),
           ("broadcast message", None), ("system settings", None), ("all user info", None),
           ("switch design", None), ("back to main menu", None)]
    for name, _ in ADM:
        if k.startswith(name):
            ctx.user_data.pop("st", None)
            return await admin_route(name, update, ctx)
    return False


async def admin_route(name, update, ctx):
    uid = update.effective_user.id
    if name == "leaderboard system":
        await send(ctx, uid, "🏆 <b>LEADER BOARD MENU</b>\n<i>Select a category to view the top performers or history.</i>", lb_menu())
    elif name == "leaderboard management":
        await show_panel(ctx, uid, "lbm")
    elif name == "api settings":
        await show_panel(ctx, uid, "api")
    elif name == "broadcast message":
        ctx.user_data["st"] = ("bc",)
        await send(ctx, uid, "📢 <b>Broadcast Mode</b>\n\nSend the message you want to broadcast (Text, Photo, Video, File etc).",
                   IK([[B("❌ Close", "close", "d")]]))
    elif name == "system settings":
        await show_panel(ctx, uid, "sys")
    elif name == "all user info":
        await adm_userinfo(ctx, uid)
    elif name == "switch design":
        setS("design", "2" if S("design") == "1" else "1")
        await send(ctx, uid, f"🌟 Design switched to <b>{S('design')}</b>", admin_kb())
    elif name == "back to main menu":
        await send(ctx, uid, "🧭 <b>Navigation Menu:</b>", user_kb(uid))
    return True


async def on_private(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    m, u = update.effective_message, update.effective_user
    touch(u)
    uid = u.id
    text = m.text or ""
    if text and await route_menu(update, ctx, ekey(text)):
        return
    st = ctx.user_data.get("st")
    if not st:
        return
    kind = st[0]
    adm = is_admin(uid)
    cancel_kb = IK([[B("❌ Cancel", "close", "d")]])

    # ----- user states -----
    if kind == "support":
        if not ST("support_on"):
            return await send(ctx, uid, "🛟 Support is currently disabled.")
        return await support_msg(update, ctx)
    if kind == "2fa":
        try:
            msg = twofa_msg(text.strip())
        except Exception:
            return await send(ctx, uid, "❌ Invalid secret key. Send a valid Base32 key.", cancel_kb)
        sec = text.strip().replace(" ", "")
        kb = IK([[B("🔄 Refresh", "tf:" + sec, "p")] if len(sec) <= 60 else [], CLOSE])
        ctx.user_data.pop("st", None)
        return await send(ctx, uid, msg, kb)
    if kind == "wd_amount":
        try:
            amt = float(text.strip())
        except ValueError:
            return await send(ctx, uid, "❌ Send a valid number.", cancel_kb)
        bal = q1("SELECT balance FROM users WHERE id=?", (uid,))["balance"]
        if amt < SF("min_withdraw") or amt > bal:
            return await send(ctx, uid, f"❌ Amount must be between {money(SF('min_withdraw'))} and {money(bal)}.", cancel_kb)
        ctx.user_data["st"] = ("wd_acc", st[1], amt)
        return await send(ctx, uid, f"Send your <b>{esc(st[1])}</b> account / wallet / number:", cancel_kb)
    if kind == "wd_acc":
        method, amt = st[1], st[2]
        if x("UPDATE users SET balance=balance-? WHERE id=? AND balance>=?", (amt, uid, amt)).rowcount != 1:
            ctx.user_data.pop("st", None)
            return await send(ctx, uid, "❌ Insufficient balance.")
        wid = x("INSERT INTO withdrawals(uid,method,account,amount,ts) VALUES(?,?,?,?,?)",
                (uid, method, text.strip()[:200], amt, time.time())).lastrowid
        ctx.user_data.pop("st", None)
        await send(ctx, uid, f"✅ Withdrawal request <b>#{wid}</b> submitted!\nAmount: {money(amt)}\nWe will review it soon.", user_kb(uid))
        info = (f"💸 <b>New Withdrawal #{wid}</b>\n👤 <a href='tg://user?id={uid}'>{esc(u.full_name)}</a> (<code>{uid}</code>)\n"
                f"💳 {esc(method)}\n🏦 <code>{esc(text.strip())}</code>\n💰 {money(amt)}")
        kb = IK([[B("✅ Approve", f"wa:{wid}", "s"), B("❌ Reject", f"wr:{wid}", "d")]])
        g = int(S("w_group") or 0)
        for t in ([g] if g else all_admins()):
            try:
                await send(ctx, t, info, kb)
            except TelegramError:
                pass
        return

    if not adm:
        return
    # ----- admin states -----
    if kind == "sreply":
        try:
            await m.copy(st[1])
            await send(ctx, st[1], "💬 <b>Reply from Support</b> ↑", IK([[B("❌ End Chat", "se_u", "d")]]))
            await send(ctx, uid, "✅ Reply sent.")
        except TelegramError as e:
            await send(ctx, uid, f"❌ Failed: {esc(e)}")
        return ctx.user_data.pop("st", None)
    if kind == "bc":
        ctx.user_data.pop("st", None)
        asyncio.create_task(adm_broadcast(ctx, uid, m))
        return
    if kind == "ball":
        try:
            a = float(text.strip())
            assert a > 0
        except Exception:
            return await send(ctx, uid, "❌ Send a valid amount (greater than 0).", cancel_kb)
        ctx.user_data.pop("st", None)
        n = q1("SELECT COUNT(*) c FROM users")["c"]
        add = st[1] == "+"
        return await send(ctx, uid, f"⚠️ <b>Confirm</b>\n{'ADD' if add else 'DEDUCT'} <b>{money(a)}</b> "
                                    f"{'to' if add else 'from'} <b>{n}</b> users?",
                          IK([[B("✅ Confirm", f"ba:y:{st[1]}:{a}", "s"), B("❌ Cancel", "close", "d")]]))
    if kind == "um":
        t, k = user_card(int(text.strip())) if text.strip().isdigit() else (None, None)
        ctx.user_data.pop("st", None)
        return await send(ctx, uid, t or "❌ User not found.", k)
    if kind == "um_bal":
        try:
            a = float(text.strip())
        except ValueError:
            return await send(ctx, uid, "❌ Invalid amount.")
        x("UPDATE users SET balance=MAX(0, balance+?) WHERE id=?", (a if st[2] == "+" else -a, st[1]))
        ctx.user_data.pop("st", None)
        t, k = user_card(st[1])
        return await send(ctx, uid, "✅ Balance updated.\n\n" + t, k)
    if kind == "set":
        return await handle_set(update, ctx, st[1], st[2])


async def handle_set(update, ctx, key, panel):
    m, uid = update.effective_message, update.effective_user.id
    text = (m.text or "").strip()
    kind = SP[key][1]
    try:
        if kind == "photo":
            if not m.photo:
                return await send(ctx, uid, "❌ Send a photo.")
            setS("lb_photo", m.photo[-1].file_id)
        elif key == "addch":
            parts = text.split()
            chat = parts[0]
            link = parts[1] if len(parts) > 1 else ""
            if not (chat.startswith("@") or re.match(r"^-?\d+$", chat)):
                return await send(ctx, uid, "❌ Invalid. Use @username or -100id.")
            x("INSERT INTO channels(chat,link) VALUES(?,?)", (chat, link))
        elif key == "api_key":
            setS("api_key", text.strip())
            setS("otp_cursor", "")
            try:
                await m.delete()
            except TelegramError:
                pass
        elif kind == "rewards":
            lines = []
            if text != "-":
                for ln in filter(str.strip, text.split("\n")):
                    n, v = ln.split("=", 1)
                    lines.append(f"{n.strip()}={float(v)}")
            setS(key, "\n".join(lines))
        elif key == "addadm":
            x("INSERT OR IGNORE INTO admins(id) VALUES(?)", (int(text),))
        elif key == "emoji":
            ent = [e for e in (m.entities or []) if e.type == "custom_emoji"]
            if not ent:
                return await send(ctx, uid, "❌ No premium emoji found in your message.")
            e = ent[0]
            name = (text[:e.offset] + text[e.offset + e.length:]).strip()
            em = EM()
            em[ekey(name)] = e.custom_emoji_id
            setS("emojis", json.dumps(em))
        elif key == "apk":
            if not m.document:
                return await send(ctx, uid, "❌ Send the .apk file as a document.")
            setS("apk_id", m.document.file_id)
        elif key == "restore":
            if not m.document:
                return await send(ctx, uid, "❌ Send the .db file.")
            f = await m.document.get_file()
            path = "restore_tmp.db"
            await f.download_to_drive(path)
            src = sqlite3.connect(path)
            src.backup(con)
            src.close()
            os.remove(path)
        elif kind == "fwd":
            if text.lower() == "clear":
                setS("fwd_groups", "")
            else:
                int(text)
                setS("fwd_groups", "\n".join(SL("fwd_groups") + [text]))
        elif kind == "int":
            v = int(text)
            if key == "fake_len":
                v = min(8, max(4, v))
            setS(key, v)
        elif kind == "float":
            setS(key, float(text))
        elif kind == "list":
            setS(key, "" if text == "-" else "\n".join(s.strip() for s in re.split(r"[,\n]", text) if s.strip()))
        elif kind == "lines":
            setS(key, "\n".join(l.strip() for l in text.split("\n") if l.strip()))
        elif kind.startswith("str"):
            v = text[:int(kind[3:])]
            setS(key, "" if v == "-" else v)
    except Exception as e:
        log.warning("set error %s", e)
        return await send(ctx, uid, "❌ Invalid value. Try again or press Cancel.")
    ctx.user_data.pop("st", None)
    await send(ctx, uid, "✅ <b>Saved!</b>")
    await show_panel(ctx, uid, panel)


# ───────────────────────────── GET API (key for the web app) ─────────────────────────────
APP_BASE = os.getenv("APP_URL", "").rstrip("/")      # optional override (e.g. your HTTPS domain); otherwise auto-detected


WEB_PORT = int(os.getenv("WEB_PORT") or os.getenv("PORT") or 8080)      # hosts like Render/Railway give PORT


async def detect_base():
    """Address that goes inside user keys: APP_URL env, else the host's own public domain, else public IP + port."""
    global APP_BASE
    if APP_BASE:
        return
    dom = os.getenv("RENDER_EXTERNAL_URL") or os.getenv("RAILWAY_PUBLIC_DOMAIN") or os.getenv("KOYEB_PUBLIC_DOMAIN") \
        or (os.getenv("FLY_APP_NAME") and os.getenv("FLY_APP_NAME") + ".fly.dev") or ""
    if dom:
        APP_BASE = dom.rstrip("/") if dom.startswith("http") else "https://" + dom
        return
    for url in ("https://api.ipify.org", "https://ifconfig.me/ip"):
        try:
            async with httpx.AsyncClient(timeout=8) as c:
                ip = (await c.get(url)).text.strip()
            if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", ip):
                APP_BASE = f"http://{ip}:{WEB_PORT}"
                return
        except Exception:
            pass
    log.warning("Could not detect public address. Set APP_URL env var.")


def app_key(token):
    return "zxa_" + base64.urlsafe_b64encode(f"{APP_BASE}|{token}".encode()).decode().rstrip("=")


async def do_getapi(update, ctx, regen=False):
    uid = update.effective_user.id
    if not ST("app_on") or not APP_BASE:
        return await send(ctx, uid, "❌ The App API is not available right now.", IK([CLOSE]))
    tok = q1("SELECT api_token FROM users WHERE id=?", (uid,))["api_token"]
    if not tok or regen:
        tok = secrets.token_hex(16)
        x("UPDATE users SET api_token=? WHERE id=?", (tok, uid))
    key = app_key(tok)
    if S("apk_id") and not regen:
        try:
            await ctx.bot.send_document(uid, S("apk_id"), caption="📦 App (APK)")
        except TelegramError as e:
            log.warning("apk send failed: %s", e)
    await send(ctx, uid, f"🔑 <b>Your App API Key</b>\n\n<code>{key}</code>\n\n"
                         "Open the app and paste this key. Keep it private — anyone with it can use your account.",
               IK([[B("📋 Copy Key", st="s", copy=key)], [B("🔄 New Key", "ak:new", "p")], CLOSE]))


# ───────────────────────────── APP API (HTTP, used by the web app) ─────────────────────────────
CORS = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "Content-Type, Authorization, X-Token",
        "Access-Control-Allow-Methods": "GET, POST, OPTIONS"}
ROUTES = []
_rl = {}


class ApiErr(Exception):
    def __init__(self, code, msg, status=400, **extra):
        self.code, self.msg, self.status, self.extra = code, msg, status, extra


def route(method, path):
    def deco(fn):
        ROUTES.append((method, path, fn))
        return fn
    return deco


def api_user(req):
    tok = (req.headers.get("Authorization", "")[7:] or req.headers.get("X-Token", "")).strip()
    u = q1("SELECT * FROM users WHERE api_token=?", (tok,)) if len(tok) >= 16 else None
    if not u:
        raise ApiErr("unauthorized", "Invalid API key.", 401)
    if not ST("app_on"):
        raise ApiErr("disabled", "App API is disabled by admin.", 403)
    if u["banned"]:
        raise ApiErr("banned", "You are banned.", 403)
    if ST("maint") and not is_admin(u["id"]):
        raise ApiErr("maintenance", "Bot is under maintenance.", 503)
    t = time.time()
    _rl[u["id"]] = L = [a for a in _rl.get(u["id"], []) if t - a < 60] + [t]
    if len(L) > 240:
        raise ApiErr("rate_limited", "Too many requests.", 429)
    return u


def mk(fn):
    async def h(req):
        try:
            u = api_user(req)
            try:
                body = await req.json() if req.method == "POST" else {}
            except Exception:
                body = {}
            return web.json_response({"ok": True, "data": await fn(u, req, body or {})}, headers=CORS)
        except ApiErr as e:
            return web.json_response({"ok": False, "error": {"code": e.code, "message": e.msg, **e.extra}},
                                     status=e.status, headers=CORS)
        except Exception as e:
            log.exception("app api: %s", e)
            return web.json_response({"ok": False, "error": {"code": "server_error", "message": "Server error"}},
                                     status=500, headers=CORS)
    return h


def order_json(o):
    return {"id": o["id"], "status": o["status"], "number": o["number"], "service": o["service"], "country": o["country"],
            "otp": o["otp"] or "", "reward": o["reward"] or 0, "expires_at": o["expires"], "created_at": o["ts"]}


def my_order(u, req):
    o = q1("SELECT * FROM orders WHERE id=? AND user_id=?", (int(req.match_info["id"]), u["id"]))
    if not o:
        raise ApiErr("not_found", "Order not found.", 404)
    return o


@route("GET", "/api/me")
async def a_me(u, req, b):
    tg = req.app["tg"]
    return {"id": u["id"], "name": u["name"], "balance": u["balance"], "otp_count": u["otp_count"], "refs": u["refs"],
            "lang": u["lang"] or "en", "currency": CUR(), "brand": BRAND, "min_withdraw": SF("min_withdraw"),
            "withdraw_on": ST("withdraw_on"), "methods": SL("w_methods"), "refer_reward": SF("refer_reward"),
            "ref_link": f"https://t.me/{tg.bot_data.get('uname')}?start=ref_{u['id']}",
            "bubble_on": ST("bubble_on"), "logo": logo_path()}


@route("GET", "/api/services")
async def a_services(u, req, b):
    v = await live_services()
    if v is None:
        raise ApiErr("unavailable", "Live stock unavailable.", 503)
    return [{"name": n, "count": c} for n, c in v]


@route("GET", "/api/countries")
async def a_countries(u, req, b):
    v = await live_countries(req.query.get("service", ""))
    if v is None:
        raise ApiErr("unavailable", "Live stock unavailable.", 503)
    return [{"name": n, "count": c} for n, c in v]


@route("POST", "/api/number")
async def a_number(u, req, b):
    service = str(b.get("service", "")).strip()[:40]
    if not service:
        raise ApiErr("bad_request", "service is required.")
    ok, d = await take_number(u["id"], service, str(b.get("country", "*"))[:60])
    if ok:
        return d
    extra = {"wait": d["wait"]} if d["code"] == "cooldown" else {}
    raise ApiErr(d["code"], d["message"], 429 if extra else 404 if d["code"] == "out_of_stock" else 400, **extra)


@route("GET", "/api/order/{id}")
async def a_order(u, req, b):
    return order_json(my_order(u, req))


@route("POST", "/api/order/{id}/cancel")
async def a_cancel(u, req, b):
    o = my_order(u, req)
    if o["status"] == "pending":
        x("UPDATE orders SET status='cancelled' WHERE id=? AND status='pending'", (o["id"],))
        await api("POST", f"/numbers/{o['api_id']}/cancel")
    return order_json(q1("SELECT * FROM orders WHERE id=?", (o["id"],)))


@route("GET", "/api/orders")
async def a_orders(u, req, b):
    return [order_json(o) for o in q("SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 30", (u["id"],))]


@route("POST", "/api/withdraw")
async def a_withdraw(u, req, b):
    if not ST("withdraw_on"):
        raise ApiErr("disabled", "Withdrawals are disabled.", 403)
    try:
        amt = round(float(b.get("amount")), 2)
    except (TypeError, ValueError):
        raise ApiErr("bad_amount", "Invalid amount.")
    method, acc = str(b.get("method", "")), str(b.get("account", "")).strip()[:200]
    if method not in SL("w_methods") or not acc:
        raise ApiErr("bad_request", "Method and account are required.")
    if amt < SF("min_withdraw"):
        raise ApiErr("bad_amount", f"Minimum withdraw is {money(SF('min_withdraw'))}.")
    if x("UPDATE users SET balance=balance-? WHERE id=? AND balance>=?", (amt, u["id"], amt)).rowcount != 1:
        raise ApiErr("insufficient", "Insufficient balance.")
    wid = x("INSERT INTO withdrawals(uid,method,account,amount,ts) VALUES(?,?,?,?,?)",
            (u["id"], method, acc, amt, time.time())).lastrowid
    info = (f"💸 <b>New Withdrawal #{wid}</b> (App)\n👤 <a href='tg://user?id={u['id']}'>{esc(u['name'])}</a> "
            f"(<code>{u['id']}</code>)\n💳 {esc(method)}\n🏦 <code>{esc(acc)}</code>\n💰 {money(amt)}")
    kb = IK([[B("✅ Approve", f"wa:{wid}", "s"), B("❌ Reject", f"wr:{wid}", "d")]])
    g = int(S("w_group") or 0)
    for t in ([g] if g else all_admins()):
        try:
            await send(req.app["tg"], t, info, kb)
        except TelegramError:
            pass
    return {"id": wid}


@route("GET", "/api/withdrawals")
async def a_wds(u, req, b):
    return [{"id": w["id"], "method": w["method"], "amount": w["amount"], "status": w["status"], "ts": w["ts"]}
            for w in q("SELECT * FROM withdrawals WHERE uid=? ORDER BY id DESC LIMIT 20", (u["id"],))]


@route("GET", "/api/leaderboard")
async def a_board(u, req, b):
    since, out = max(day_start(), SF("lb_cut")), {}
    for typ in ("otp", "ref"):
        out[typ] = [{"name": r["name"], "count": r["c"]} for r in q(
            """SELECT u.name, COUNT(*) c FROM events e LEFT JOIN users u ON u.id=e.uid WHERE e.type=? AND e.ts>=?
               GROUP BY e.uid ORDER BY c DESC LIMIT 10""", (typ, since))]
    return out


@route("POST", "/api/2fa")
async def a_2fa(u, req, b):
    try:
        return {"code": totp(str(b.get("secret", ""))), "left": 30 - int(time.time()) % 30}
    except Exception:
        raise ApiErr("bad_secret", "Invalid secret key.")


@route("POST", "/api/lang")
async def a_lang(u, req, b):
    if b.get("lang") in ("bn", "en"):
        x("UPDATE users SET lang=? WHERE id=?", (b["lang"], u["id"]))
    return {}


# ───────────────────────────── WEB ADMIN PANEL (separate admin key) ─────────────────────────────
def logo_path():
    return f"/logo?v={S('logo_v')}" if S("logo") else ""


def admin_key():
    tok = S("admin_token")
    if not tok:
        tok = secrets.token_hex(20)
        setS("admin_token", tok)
    return "zxadm_" + base64.urlsafe_b64encode(f"{APP_BASE}|{tok}".encode()).decode().rstrip("=")


async def cmd_adminkey(update, ctx):
    """Owners only: shows the ADMIN key. Pasting it in the app opens the Admin Panel. '/adminkey new' replaces it."""
    uid = update.effective_user.id
    if uid not in OWNER_IDS:
        return
    if not APP_BASE:
        return await send(ctx, uid, "❌ App address not detected. Set the APP_URL env var first.")
    if ctx.args and ctx.args[0].lower() == "new":
        setS("admin_token", "")
    key = admin_key()
    await send(ctx, uid, f"🛡 <b>Admin API Key</b>\n\n<code>{key}</code>\n\nPaste it in the app login → the Admin Panel opens.\n"
                         "⚠️ Never share it. Generate a new one (old one stops working): <code>/adminkey new</code>",
               IK([[B("📋 Copy Key", st="s", copy=key)], CLOSE]))


# (key, label, type[, options])   types: toggle int float text area list(comma/newline) lines(newline) choice secret
ADM_SCHEMA = [
    ("🔌 API / Provider", [
        ("api_key", "ArzenSms API key", "secret"), ("api_base", "Base URL", "text"),
        ("api_services", "Only these services (comma / new line, empty = all)", "list"),
        ("api_countries", "Only these countries (comma / new line, empty = all)", "list"),
        ("otp_reward", "Default OTP reward", "float"), ("svc_rewards", "Service rewards, one per line: WhatsApp=0.8", "lines"),
        ("app_on", "📱 App API", "toggle"), ("bubble_on", "🫧 Floating logo for users", "toggle")]),
    ("💰 Money & Limits", [
        ("withdraw_on", "💳 Withdraw", "toggle"), ("min_withdraw", "Minimum withdraw", "float"),
        ("refer_reward", "Referral reward", "float"), ("cooldown", "Cooldown between numbers (sec)", "int"),
        ("w_methods", "Withdraw methods (comma / new line)", "list"), ("w_group", "Withdraw request group ID (0 = admins)", "int"),
        ("currency", "Currency", "text")]),
    ("📡 OTP Group", [
        ("otp_format", "Format", "choice", ["normal", "compact", "detailed"]),
        ("otp_btn_mode", "Buttons", "choice", ["normal", "table"]),
        ("otp_btn_link", "Button link", "text"), ("number_mask", "Number mask", "text"),
        ("fwd_groups", "Forward group IDs (one per line)", "lines")]),
    ("📨 Fake OTP", [
        ("fake_on", "Fake OTP", "toggle"), ("fake_interval", "Interval (sec)", "int"), ("fake_len", "Code length (4-8)", "int"),
        ("fake_services", "Services (comma / new line)", "list"), ("fake_prefixes", "Number prefixes (comma / new line)", "list"),
        ("fake_templates", "SMS templates, one per line ({service} {code})", "lines")]),
    ("🛟 Support / Temp Mail", [
        ("support_on", "Support", "toggle"), ("support_link", "Support link", "text"),
        ("support_chat", "Support chat ID (0 = admins)", "int"), ("tm_on", "📧 Temp Mail", "toggle")]),
    ("🛠 System / Leaderboard", [
        ("maint", "🛠 Maintenance mode", "toggle"), ("force_on", "🔗 Force join", "toggle"),
        ("cols", "Country columns", "choice", ["1", "2", "3"]), ("lb_photos", "Leaderboard photos", "toggle"),
        ("lb_yday", "Show yesterday", "toggle"), ("rules_text", "Leaderboard rules text", "area")]),
    ("🎨 Bot texts (HTML ok)", [
        ("start_text", "/start text", "area"), ("get_text", "Get number text", "area"), ("country_text", "Country text", "area"),
        ("traffic_text", "Traffic text", "area"), ("refer_text", "Refer text", "area"),
        ("withdraw_text", "Withdraw text", "area"), ("support_text", "Support text", "area")]),
]
ADM_FIELD = {f[0]: f for _g in ADM_SCHEMA for f in _g[1]}
ADMIN_ROUTES = []
_adm_fail = {}
_bg_tasks = set()


def aroute(method, path):
    def deco(fn):
        ADMIN_ROUTES.append((method, path, fn))
        return fn
    return deco


def admin_check(req):
    ip = (req.headers.get("X-Forwarded-For") or req.remote or "?").split(",")[0].strip()
    now = time.time()
    fails = [a for a in _adm_fail.get(ip, []) if now - a < 600]
    if len(fails) >= 10:
        raise ApiErr("rate_limited", "Too many attempts. Try again later.", 429)
    tok = (req.headers.get("Authorization", "")[7:] or req.headers.get("X-Token", "")).strip()
    real = S("admin_token")
    if not real or len(tok) < 16 or not hmac.compare_digest(tok.encode(), real.encode()):
        _adm_fail[ip] = fails + [now]
        raise ApiErr("unauthorized", "Invalid admin key.", 401)


def mka(fn):
    async def h(req):
        try:
            admin_check(req)
            CUR_LANG.set("en")
            try:
                body = await req.json() if req.method == "POST" else {}
            except Exception:
                body = {}
            return web.json_response({"ok": True, "data": await fn(req, body or {})}, headers=CORS)
        except ApiErr as e:
            return web.json_response({"ok": False, "error": {"code": e.code, "message": e.msg, **e.extra}},
                                     status=e.status, headers=CORS)
        except Exception as e:
            log.exception("admin api: %s", e)
            return web.json_response({"ok": False, "error": {"code": "server_error", "message": "Server error"}},
                                     status=500, headers=CORS)
    return h


def user_json(u):
    return {"id": u["id"], "name": u["name"] or "", "username": u["username"] or "", "balance": u["balance"] or 0,
            "otp_count": u["otp_count"] or 0, "refs": u["refs"] or 0, "banned": bool(u["banned"])}


@aroute("GET", "/api/admin/me")
async def ad_me(req, b):
    return {"admin": True, "brand": BRAND, "currency": CUR()}


@aroute("GET", "/api/admin/stats")
async def ad_stats(req, b):
    u = q1("SELECT COUNT(*) c, COALESCE(SUM(balance),0) bal, COALESCE(SUM(banned),0) bn FROM users")
    o = q1("SELECT COUNT(*) c, COALESCE(SUM(status='done'),0) s FROM orders WHERE ts>=?", (day_start(),))
    w = q1("SELECT COUNT(*) c, COALESCE(SUM(amount),0) a FROM withdrawals WHERE status='pending'")
    return {"users": u["c"], "banned": u["bn"], "balance": u["bal"], "numbers_today": o["c"], "otp_today": o["s"],
            "pending_wd": w["c"], "pending_wd_amount": w["a"], "currency": CUR(), "api_key_set": bool(S("api_key")),
            "app_on": ST("app_on"), "maint": ST("maint")}


@aroute("GET", "/api/admin/settings")
async def ad_settings(req, b):
    out = []
    for title, fields in ADM_SCHEMA:
        fs = []
        for f in fields:
            k, label, typ = f[:3]
            v = S(k)
            d = {"key": k, "label": label, "type": typ, "value": "" if typ == "secret" else v}
            if typ == "secret":
                d["hint"] = ("••••" + v[-4:]) if v else ""
            if typ == "choice":
                d["options"] = f[3]
            fs.append(d)
        out.append({"title": title, "fields": fs})
    return out


@aroute("POST", "/api/admin/settings")
async def ad_save(req, b):
    vals = b.get("values")
    if not isinstance(vals, dict):
        raise ApiErr("bad_request", "values is required.")
    clean = {}
    for k, v in vals.items():
        f = ADM_FIELD.get(k)
        if not f:
            continue
        typ, v = f[2], str(v).replace("\r", "")
        try:
            if typ == "toggle":
                v = "1" if v in ("1", "true", "on") else "0"
            elif typ == "int":
                v = str(int(float(v)))
                if k == "fake_len":
                    v = str(min(8, max(4, int(v))))
            elif typ == "float":
                v = str(float(v))
            elif typ == "choice":
                if v not in f[3]:
                    raise ValueError
            elif typ == "secret":
                v = v.strip()
                if not v:
                    continue
            elif typ == "list":
                v = "\n".join(i.strip() for i in re.split(r"[,\n]", v) if i.strip())
            elif typ == "lines":
                v = "\n".join(i.strip() for i in v.split("\n") if i.strip())
                if k == "fwd_groups":
                    [int(i) for i in v.split("\n") if i]
                if k == "svc_rewards":
                    [float(i.partition("=")[2]) for i in v.split("\n") if i]
            else:
                v = v.strip()[:3000]
                if k == "currency":
                    v = v.upper()[:8]
                if k == "number_mask":
                    v = v[:20]
        except (ValueError, TypeError):
            raise ApiErr("bad_request", f"Invalid value for: {f[1]}")
        clean[k] = v
    for k, v in clean.items():
        setS(k, v)
        if k == "api_key":
            setS("otp_cursor", "")
    return {"saved": list(clean)}


@aroute("GET", "/api/admin/users")
async def ad_users(req, b):
    s_ = req.query.get("q", "").strip().lstrip("@")
    if s_:
        like = f"%{s_}%"
        rows = q("SELECT * FROM users WHERE CAST(id AS TEXT)=? OR name LIKE ? OR username LIKE ? ORDER BY joined DESC LIMIT 30",
                 (s_, like, like))
    else:
        rows = q("SELECT * FROM users ORDER BY joined DESC LIMIT 30")
    return [user_json(u) for u in rows]


@aroute("POST", "/api/admin/user")
async def ad_user(req, b):
    try:
        uid = int(b.get("id"))
    except (TypeError, ValueError):
        raise ApiErr("bad_request", "User id is required.")
    if not q1("SELECT 1 FROM users WHERE id=?", (uid,)):
        raise ApiErr("not_found", "User not found.", 404)
    a = b.get("action")
    if a in ("ban", "unban"):
        x("UPDATE users SET banned=? WHERE id=?", (1 if a == "ban" else 0, uid))
    elif a in ("add", "deduct"):
        try:
            amt = round(float(b.get("amount")), 2)
        except (TypeError, ValueError):
            raise ApiErr("bad_amount", "Invalid amount.")
        if amt <= 0:
            raise ApiErr("bad_amount", "Invalid amount.")
        if a == "add":
            x("UPDATE users SET balance=balance+? WHERE id=?", (amt, uid))
        else:
            x("UPDATE users SET balance=MAX(0,balance-?) WHERE id=?", (amt, uid))
    else:
        raise ApiErr("bad_request", "Unknown action.")
    return user_json(q1("SELECT * FROM users WHERE id=?", (uid,)))


@aroute("GET", "/api/admin/withdrawals")
async def ad_wds(req, b):
    st = req.query.get("status", "pending")
    if st not in ("pending", "approved", "rejected"):
        st = "pending"
    return [{"id": w["id"], "uid": w["uid"], "name": w["name"] or "", "method": w["method"], "account": w["account"],
             "amount": w["amount"], "status": w["status"], "ts": w["ts"]}
            for w in q("""SELECT w.*, u.name FROM withdrawals w LEFT JOIN users u ON u.id=w.uid
                          WHERE w.status=? ORDER BY w.id DESC LIMIT 50""", (st,))]


@aroute("POST", "/api/admin/withdrawal")
async def ad_wd(req, b):
    w = q1("SELECT * FROM withdrawals WHERE id=?", (int(b.get("id") or 0),))
    ok = b.get("action") == "approve"
    if b.get("action") not in ("approve", "reject"):
        raise ApiErr("bad_request", "Unknown action.")
    if not w or x("UPDATE withdrawals SET status=? WHERE id=? AND status='pending'",
                  ("approved" if ok else "rejected", w["id"])).rowcount != 1:
        raise ApiErr("not_found", "Already processed.", 404)
    if ok:
        note = f"✅ Your withdrawal #{w['id']} of {money(w['amount'])} was <b>approved</b>!"
    else:
        x("UPDATE users SET balance=balance+? WHERE id=?", (w["amount"], w["uid"]))
        note = f"❌ Your withdrawal #{w['id']} was <b>rejected</b>. Amount refunded."
    try:
        await send(req.app["tg"], w["uid"], note)
    except TelegramError:
        pass
    return {"id": w["id"], "status": "approved" if ok else "rejected"}


@aroute("POST", "/api/admin/broadcast")
async def ad_bc(req, b):
    text = str(b.get("text", "")).strip()[:3500]
    if not text:
        raise ApiErr("bad_request", "Message is empty.")
    users, tg = [r["id"] for r in q("SELECT id FROM users WHERE banned=0")], req.app["tg"]

    async def run():
        ok = bad = 0
        for uid in users:
            try:
                await send(tg, uid, text)
                ok += 1
            except TelegramError:
                bad += 1
            await asyncio.sleep(0.05)
        for a in all_admins():
            try:
                await send(tg, a, f"✅ <b>Broadcast finished</b>\nSent: {ok}\nFailed: {bad}")
            except TelegramError:
                pass
    t = asyncio.create_task(run())
    _bg_tasks.add(t)
    t.add_done_callback(_bg_tasks.discard)
    return {"queued": len(users)}


@aroute("POST", "/api/admin/test_api")
async def ad_test(req, b):
    ok, me = await api("GET", "/me")
    if not ok:
        return {"ok": False, "code": me["code"], "message": me["message"]}
    r = {"ok": True, "username": me.get("username"), "balance": me.get("balance")}
    ok2, lim = await api("GET", "/limits")
    if ok2:
        r.update(active=lim.get("active"), max_active=lim.get("max_active"))
    return r


@aroute("GET", "/api/admin/lists")
async def ad_lists(req, b):
    return {"channels": [{"id": c["id"], "chat": c["chat"], "link": c["link"] or ""} for c in q("SELECT * FROM channels")],
            "admins": [r["id"] for r in q("SELECT id FROM admins")], "owners": sorted(OWNER_IDS)}


@aroute("POST", "/api/admin/channel")
async def ad_channel(req, b):
    if b.get("action") == "del":
        x("DELETE FROM channels WHERE id=?", (int(b.get("id") or 0),))
    else:
        chat, link = str(b.get("chat", "")).strip(), str(b.get("link", "")).strip()[:300]
        if not (chat.startswith("@") or re.match(r"^-?\d+$", chat)):
            raise ApiErr("bad_request", "Use @username or -100id.")
        x("INSERT INTO channels(chat,link) VALUES(?,?)", (chat, link))
    return {}


@aroute("POST", "/api/admin/admin")
async def ad_admin(req, b):
    try:
        i = int(b.get("id"))
    except (TypeError, ValueError):
        raise ApiErr("bad_request", "User id is required.")
    if b.get("action") == "del":
        x("DELETE FROM admins WHERE id=?", (i,))
    else:
        x("INSERT OR IGNORE INTO admins(id) VALUES(?)", (i,))
    return {}


@aroute("POST", "/api/admin/logo")
async def ad_logo(req, b):
    d = str(b.get("data", ""))
    if not d:                                              # remove logo
        setS("logo", "")
    else:
        m = re.match(r"data:image/(?:png|jpeg|webp|gif);base64,([A-Za-z0-9+/=]+)$", d)
        if not m or len(d) > 600000:
            raise ApiErr("bad_request", "Invalid image (png/jpg/webp/gif, max ~400 KB).")
        try:
            base64.b64decode(m.group(1), validate=True)
        except Exception:
            raise ApiErr("bad_request", "Invalid image data.")
        setS("logo", d)
    setS("logo_v", int(time.time()))
    return {"logo": logo_path()}


async def logo_h(req):
    m = re.match(r"data:(image/[a-z]+);base64,(.*)$", S("logo"), re.S)
    if not m:
        return web.Response(status=404, headers=CORS)
    return web.Response(body=base64.b64decode(m.group(2)), content_type=m.group(1),
                        headers={**CORS, "Cache-Control": "public, max-age=300"})


async def preflight(req):
    return web.Response(headers=CORS)


async def start_web(tg):
    w = web.Application()
    w["tg"] = tg
    for method, path, fn in ROUTES:
        w.router.add_route(method, path, mk(fn))
    for method, path, fn in ADMIN_ROUTES:
        w.router.add_route(method, path, mka(fn))
    w.router.add_get("/logo", logo_h)
    w.router.add_route("OPTIONS", "/{tail:.*}", preflight)
    page = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.html")
    if os.path.exists(page):
        w.router.add_get("/", lambda r: web.FileResponse(page))
    w.router.add_get("/ping", lambda r: web.Response(text="ok"))
    runner = web.AppRunner(w)
    await runner.setup()
    port = WEB_PORT
    await web.TCPSite(runner, "0.0.0.0", port).start()
    log.info("App API listening on :%s", port)


# ───────────────────────────── FAKE OTP + DAILY JOBS ─────────────────────────────
def fake_message():
    svc = random.choice(SL("fake_services") or ["Facebook"])
    pre = random.choice(SL("fake_prefixes") or ["88017"])
    num = pre + "".join(random.choices("0123456789", k=max(0, 13 - len(pre))))
    code = "".join(random.choices("0123456789", k=min(8, max(4, SI("fake_len")))))
    tpl = random.choice(SL("fake_templates") or ["{service} code: {code}"])
    raw = tpl.replace("{service}", svc).replace("{code}", code)
    return group_text(svc, "Fake", num, code, raw), svc


async def fake_loop(app):
    while True:
        try:
            await asyncio.sleep(max(1, SI("fake_interval")))
            if ST("fake_on"):
                await push_groups(app, fake_message()[0])
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("fake loop: %s", e)


async def day_loop(app):
    if not S("lb_last_day"):
        setS("lb_last_day", now_day())
    while True:
        try:
            await asyncio.sleep(60)
            if S("lb_last_day") != now_day():
                x("INSERT INTO lb_history(day,text) VALUES(?,?)",
                  (S("lb_last_day"), board_block(day_start(-1), day_start())))
                setS("lb_last_day", now_day())
                setS("lb_cut", day_start())
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("day loop: %s", e)


async def keepalive_loop(app):
    """Render's free plan sleeps without web traffic; a self-ping every 10 min keeps the bot awake."""
    url = os.getenv("RENDER_EXTERNAL_URL")
    while url:
        await asyncio.sleep(600)
        try:
            async with httpx.AsyncClient(timeout=15) as c:
                await c.get(url.rstrip("/") + "/ping")
        except Exception:
            pass


async def post_init(app: Application):
    me = await app.bot.get_me()
    app.bot_data["uname"] = me.username
    app.bot_data["bg"] = [asyncio.create_task(f(app)) for f in (fake_loop, day_loop, otp_worker, expire_loop, keepalive_loop)]
    await detect_base()
    await start_web(app)
    log.info("Bot @%s started | app address: %s", me.username, APP_BASE or "unknown")


def main():
    if BOT_TOKEN.startswith("PUT_"):
        raise SystemExit("❌ BOT_TOKEN সেট করো (env var BOT_TOKEN অথবা bot.py এর উপরে)")
    app = Application.builder().token(BOT_TOKEN).post_init(post_init).concurrent_updates(True).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("admin", cmd_admin))
    app.add_handler(CommandHandler("cancel", cmd_cancel))
    app.add_handler(CommandHandler("adminkey", cmd_adminkey))
    app.add_handler(CallbackQueryHandler(on_cb))
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & ~filters.COMMAND, on_private))
    app.run_polling(allowed_updates=["message", "callback_query"])


if __name__ == "__main__":
    main()
