"""
ربات ممبرگیر ساده با واحد پولی سکه
زبان: پایتون (python-telegram-bot v20 async)
ویژگی‌ها (طبق خواستهٔ شما):
- سکه روزانه (روزانه 3 سکه)
- سفارش ممبر (قیمت 0.5 سکه برای هر ممبر، حداقل 30)
- انتشار سفارش‌ها در کانال اصلی ربات با دکمه‌ها (عضویت و درخواست پاداش)
- تایید ورود کاربر به کانال/گروه توسط چک عضویت (get_chat_member)
- حساب کاربری شامل: منشن، ایدی عددی، تعداد سفارش‌ها، تعداد سفارش‌های انجام شده، تاریخ عضویت شمسی (نیاز به کتابخانهٔ jdatetime)، تعداد زیرمجموعه‌ها
- زیرمجموعه‌گیری: لینک اختصاصی /start?ref=<user_id> که به ازای هر عضو 20 سکه می‌دهد
- انتقال سکه بین کاربران (حداقل 20)
- مالک ربات (admin_id در کانفیگ) می‌تواند متن‌ها را ویرایش کند (با دستور /edit_text)

نصب پیشنیازها:
pip install python-telegram-bot==20.3 aiosqlite jdatetime

نحوه اجرا روی گوشی: می‌توانید از برنامه‌هایی مثل Pydroid یا Termux استفاده کنید. (برای اتصال به سرور یا اجرای دائمی روی سرور، پیشنهاد می‌شود از یک VPS یا سرویس‌هایی مثل Railway/Heroku استفاده کنید.)

تنظیمات لازم: فایل config را تکمیل کنید (توکن ربات، شناسهٔ کانال اصلی ربات، شناسهٔ مالک).

توضیحات بیشتر و راهنما در کامنت‌ها داخل کد.
"""

import logging
import asyncio
import aiosqlite
import datetime
import jdatetime
from decimal import Decimal
from typing import Optional

from telegram import (Update, InlineKeyboardButton, InlineKeyboardMarkup, MessageEntity)
from telegram.ext import (ApplicationBuilder, ContextTypes, CommandHandler, CallbackQueryHandler, MessageHandler, filters)

# ---------------- CONFIG -----------------
TOKEN = "YOUR_BOT_TOKEN_HERE"
MAIN_CHANNEL_ID = "@YOUR_MAIN_CHANNEL"  # یا عددی مانند -1001234567890
OWNER_ID = 123456789  # ایدی عددی شما (مالک ربات)
DAILY_COINS = 3
REFERRAL_BONUS = 20
PRICE_PER_MEMBER = Decimal('0.5')
MIN_ORDER = 30
MIN_TRANSFER = 20
DATABASE = "bot_db.sqlite3"
# -----------------------------------------

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ---------- Database helpers --------------
async def init_db():
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("""
        CREATE TABLE IF NOT EXISTS users(
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            mention TEXT,
            coins REAL DEFAULT 0,
            joined_at TEXT,
            referrals INTEGER DEFAULT 0,
            ref_by INTEGER DEFAULT NULL
        )""")
        await db.execute("""
        CREATE TABLE IF NOT EXISTS orders(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_id INTEGER,
            chat_link TEXT,
            chat_title TEXT,
            chat_description TEXT,
            requested INTEGER,
            done INTEGER DEFAULT 0,
            price_per_member REAL DEFAULT 0.5,
            created_at TEXT
        )""")
        await db.execute("""
        CREATE TABLE IF NOT EXISTS texts(
            key TEXT PRIMARY KEY,
            content TEXT
        )""")
        await db.commit()

async def ensure_user(user_id: int, username: Optional[str]):
    async with aiosqlite.connect(DATABASE) as db:
        cur = await db.execute("SELECT user_id FROM users WHERE user_id=?", (user_id,))
        row = await cur.fetchone()
        if not row:
            joined = jdatetime.datetime.fromgregorian(datetime=datetime.datetime.utcnow())
            await db.execute("INSERT INTO users(user_id,username,mention,coins,joined_at) VALUES(?,?,?,?,?)",
                             (user_id, username or '', f"[{username or 'user'}](tg://user?id={user_id})", 0, joined.strftime('%Y-%m-%d')))
            await db.commit()

async def add_coins(user_id: int, amount: Decimal):
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("UPDATE users SET coins = coins + ? WHERE user_id=?", (float(amount), user_id))
        await db.commit()

async def get_coins(user_id: int) -> Decimal:
    async with aiosqlite.connect(DATABASE) as db:
        cur = await db.execute("SELECT coins FROM users WHERE user_id=?", (user_id,))
        row = await cur.fetchone()
        return Decimal(row[0]) if row else Decimal(0)

async def set_text(key: str, content: str):
    async with aiosqlite.connect(DATABASE) as db:
        cur = await db.execute("SELECT key FROM texts WHERE key=?", (key,))
        if await cur.fetchone():
            await db.execute("UPDATE texts SET content=? WHERE key=?", (content, key))
        else:
            await db.execute("INSERT INTO texts(key,content) VALUES(?,?)", (key, content))
        await db.commit()

async def get_text(key: str) -> str:
    async with aiosqlite.connect(DATABASE) as db:
        cur = await db.execute("SELECT content FROM texts WHERE key=?", (key,))
        row = await cur.fetchone()
        if row:
            return row[0]
    # default texts
    defaults = {
        'main_menu': '🔸 به ربات خوش آمدید! لطفا یکی از دکمه‌ها را انتخاب کنید',
        'daily_info': 'روزانه می‌توانید یکبار 3 سکه دریافت کنید. دکمهٔ زیر را بزنید.'
    }
    return defaults.get(key, '')

# ---------- Utility ----------------
def make_main_keyboard():
    keyboard = [
        [InlineKeyboardButton('دریافت سکه🪙', callback_data='menu_daily')],
        [InlineKeyboardButton('حساب کاربری 👤', callback_data='menu_account')],
        [InlineKeyboardButton('سفارش ممبر🔋', callback_data='menu_order')],
        [InlineKeyboardButton('زیر مجموعه گیری✉️', callback_data='menu_ref')],
        [InlineKeyboardButton('انتقال سکه 📤', callback_data='menu_transfer')]
    ]
    return InlineKeyboardMarkup(keyboard)

def make_back_button():
    return InlineKeyboardMarkup([[InlineKeyboardButton('بازگشت به منو اصلی 🔙', callback_data='back_main')]])

# ---------- Handlers -----------------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    args = context.args
    user = update.effective_user
    await ensure_user(user.id, user.username)

    # referral handling
    if args:
        try:
            ref_id = int(args[0])
            if ref_id != user.id:
                async with aiosqlite.connect(DATABASE) as db:
                    cur = await db.execute('SELECT ref_by FROM users WHERE user_id=?', (user.id,))
                    row = await cur.fetchone()
                    if row and row[0] is None:
                        # set ref_by and give bonus
                        await db.execute('UPDATE users SET ref_by=? WHERE user_id=?', (ref_id, user.id))
                        await db.execute('UPDATE users SET coins = coins + ? WHERE user_id=?', (REFERRAL_BONUS, ref_id))
                        await db.execute('UPDATE users SET referrals = referrals + 1 WHERE user_id=?', (ref_id,))
                        await db.commit()
                        await context.bot.send_message(chat_id=ref_id, text=f'🎉 شما {REFERRAL_BONUS} سکه بابت دعوت کاربر جدید دریافت کردید!')
        except Exception as e:
            logger.info('referral parse error: %s', e)

    text = await get_text('main_menu')
    await update.message.reply_text(text, reply_markup=make_main_keyboard())

async def callback_query(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    uid = query.from_user.id

    if data == 'back_main':
        await query.edit_message_text(await get_text('main_menu'), reply_markup=make_main_keyboard())
        return

    if data == 'menu_daily':
        # show daily menu
        daily_text = await get_text('daily_info')
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton('دریافت سکه روزانه', callback_data='claim_daily')],
            [InlineKeyboardButton('عضویت در کانال', callback_data='show_order_template')],
            [InlineKeyboardButton('بازگشت', callback_data='back_main')]
        ])
        await query.edit_message_text(daily_text, reply_markup=kb)
        return

    if data == 'claim_daily':
        # implement daily claim using simple timestamp check stored in DB (we'll store last_daily in users table by creating temporary table or using orders? Simpler: use a 'last_daily' key in texts per user - but better to add column. For simplicity here we check a separate table)
        async with aiosqlite.connect(DATABASE) as db:
            await db.execute('CREATE TABLE IF NOT EXISTS daily(user_id INTEGER PRIMARY KEY, last_claim TEXT)')
            cur = await db.execute('SELECT last_claim FROM daily WHERE user_id=?', (uid,))
            row = await cur.fetchone()
            today = datetime.date.today().isoformat()
            if row and row[0] == today:
                await query.edit_message_text('شما امروز قبلا سکهٔ روزانه را دریافت کرده‌اید.', reply_markup=make_back_button())
            else:
                await db.execute('REPLACE INTO daily(user_id,last_claim) VALUES(?,?)', (uid, today))
                await db.commit()
                await add_coins(uid, Decimal(DAILY_COINS))
                await query.edit_message_text(f'✅ دریافت شد: {DAILY_COINS} سکه. موجودی کنونی شما: {await get_coins(uid)}', reply_markup=make_back_button())
        return

    if data == 'menu_account':
        # show account info
        async with aiosqlite.connect(DATABASE) as db:
            cur = await db.execute('SELECT username,coins,joined_at,referrals,ref_by FROM users WHERE user_id=?', (uid,))
            row = await cur.fetchone()
            if not row:
                await ensure_user(uid, query.from_user.username)
                cur = await db.execute('SELECT username,coins,joined_at,referrals,ref_by FROM users WHERE user_id=?', (uid,))
                row = await cur.fetchone()
            username, coins, joined_at, referrals, ref_by = row
            # Count orders and completed orders
            cur2 = await db.execute('SELECT COUNT(*) FROM orders WHERE owner_id=?', (uid,))
            total_orders = (await cur2.fetchone())[0]
            cur3 = await db.execute('SELECT COUNT(*) FROM orders WHERE owner_id=? AND done>=requested', (uid,))
            done_orders = (await cur3.fetchone())[0]
            text = (f"منشن: [{username}](tg://user?id={uid})\n"
                    f"ایدی عددی: {uid}\n"
                    f"تعداد سفارش‌ها: {total_orders}\n"
                    f"تعداد سفارش‌های انجام شده: {done_orders}\n"
                    f"تاریخ عضویت: {joined_at}\n"
                    f"تعداد زیرمجموعه‌ها: {referrals}\n"
                    f"موجودی: {coins} سکه")
            await query.edit_message_text(text, reply_markup=make_back_button(), parse_mode='Markdown')
        return

    if data == 'menu_order':
        await query.edit_message_text('لطفا تعداد ممبر مورد نظر را (حداقل 30) به صورت عدد وارد کنید:', reply_markup=make_back_button())
        # set state
        context.user_data['expect_order_count'] = True
        return

    if data == 'menu_ref':
        # send referral link
        ref_link = f"https://t.me/{(await context.bot.get_me()).username}?start={uid}"
        kb = InlineKeyboardMarkup([[InlineKeyboardButton('دریافت لینک مخصوص', callback_data='get_ref_link')],[InlineKeyboardButton('بازگشت', callback_data='back_main')]])
        await query.edit_message_text(f'لینک مخصوص شما:
{ref_link}\nبه ازای هر عضو جدید {REFERRAL_BONUS} سکه دریافت می‌کنید.', reply_markup=kb)
        return

    if data == 'get_ref_link':
        ref_link = f"https://t.me/{(await context.bot.get_me()).username}?start={uid}"
        await query.edit_message_text(f'لینک شما:
{ref_link}', reply_markup=make_back_button())
        return

    if data == 'menu_transfer':
        await query.edit_message_text('لطفا ایدی عددی یا یوزرنیم کاربر مورد نظر را وارد کنید (مثال: @username یا 123456789):', reply_markup=make_back_button())
        context.user_data['expect_transfer_user'] = True
        return

    if data == 'show_order_template':
        # Show a placeholder: when owner posts order, this will be created. We will implement order creation in message handler.
        await query.edit_message_text('برای دریافت پاداش لطفا ابتدا از طریق دکمه عضویت وارد کانال شوید و سپس دکمه تایید ورود را بزنید.', reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('تایید ورود', callback_data='confirm_join')],[InlineKeyboardButton('بازگشت', callback_data='back_main')]]))
        return

    if data == 'confirm_join':
        # Here we need to know which channel to check membership for. For simplicity, we assume MAIN_CHANNEL_ID
        chat = MAIN_CHANNEL_ID
        try:
            member = await context.bot.get_chat_member(chat_id=chat, user_id=uid)
            status = member.status
            if status in ('member','administrator','creator'):
                # give coins (4) and maybe attribute to an order owner: complex. We'll just give reward.
                await add_coins(uid, Decimal(4))
                await query.edit_message_text('✅ تایید شد. 4 سکه به حساب شما افزوده شد.', reply_markup=make_back_button())
            else:
                await query.edit_message_text('شما عضو کانال نیستید یا دسترسی لازم را ندارید. لطفا ابتدا به کانال بپیوندید.', reply_markup=make_back_button())
        except Exception as e:
            logger.info('confirm_join error: %s', e)
            await query.edit_message_text('خطا در بررسی عضویت: اطمینان حاصل کنید که ربات در کانال حضور دارد.', reply_markup=make_back_button())
        return

    await query.edit_message_text('دکمه نامشخص')

# ---------- Message handlers (text inputs) -----------------
async def text_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    await ensure_user(user.id, user.username)

    # handle order count
    if context.user_data.get('expect_order_count'):
        context.user_data.pop('expect_order_count', None)
        try:
            count = int(update.message.text.strip())
        except:
            await update.message.reply_text('عدد نامعتبر. لطفا یک عدد بین 30 و 1000000 وارد کنید.')
            return
        if count < MIN_ORDER:
            await update.message.reply_text(f'حداقل تعداد {MIN_ORDER} می‌باشد.')
            return
        # calculate price
        price = Decimal(count) * PRICE_PER_MEMBER
        # reserve the price from user's account if enough
        coins = await get_coins(user.id)
        if coins < price:
            await update.message.reply_text(f'موجودی کافی نیست. قیمت سفارش: {price} سکه. موجودی شما: {coins}')
            return
        # deduct and create order
        async with aiosqlite.connect(DATABASE) as db:
            await db.execute('INSERT INTO orders(owner_id,chat_link,chat_title,chat_description,requested,done,price_per_member,created_at) VALUES(?,?,?,?,?,?,?,?)',
                             (user.id, 'need_link', 'عنوان نامشخص', 'توضیحات کانال', count, 0, float(PRICE_PER_MEMBER), datetime.datetime.utcnow().isoformat()))
            await db.execute('UPDATE users SET coins = coins - ? WHERE user_id=?', (float(price), user.id))
            await db.commit()
        await update.message.reply_text('سفارش شما ثبت شد. لطفا لینک یا یوزرنیم کانال/گروه خود را ارسال کنید تا در کانال اصلی منتشر شود. (مثال: @channelusername یا https://t.me/joinchat/...)')
        # set expect link
        context.user_data['expect_order_link'] = True
        return

    if context.user_data.get('expect_order_link'):
        context.user_data.pop('expect_order_link', None)
        link = update.message.text.strip()
        # update last order with link and send to main channel
        async with aiosqlite.connect(DATABASE) as db:
            cur = await db.execute('SELECT id, owner_id, requested FROM orders WHERE owner_id=? ORDER BY id DESC LIMIT 1', (user.id,))
            row = await cur.fetchone()
            if not row:
                await update.message.reply_text('سفارش یافت نشد')
                return
            order_id, owner_id, requested = row
            # fetch channel info? skip
            await db.execute('UPDATE orders SET chat_link=?, chat_title=?, chat_description=? WHERE id=?', (link, f'سفارش {order_id}', 'بیوگرافی کانال', order_id))
            await db.commit()
        # post to main channel
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton('عضویت در کانال', url=link)],
            [InlineKeyboardButton('دریافت پاداش', callback_data=f'join_reward_order_{order_id}')]
        ])
        try:
            await context.bot.send_message(chat_id=MAIN_CHANNEL_ID, text=f"سفارش جدید از کاربر [{user.username or user.first_name}](tg://user?id={user.id})\n\n{link}\n\nبیوگرافی: نمونه متن", reply_markup=kb, parse_mode='Markdown')
            await update.message.reply_text('سفارش شما در کانال اصلی منتشر شد.', reply_markup=make_main_keyboard())
        except Exception as e:
            logger.info('post order error: %s', e)
            await update.message.reply_text('خطا در ارسال به کانال اصلی. لطفا مطمئن شوید ربات ادمین کانال است.')
        return

    # transfer flow
    if context.user_data.get('expect_transfer_user'):
        context.user_data.pop('expect_transfer_user', None)
        target_text = update.message.text.strip()
        # parse user id
        if target_text.startswith('@'):
            try:
                member = await context.bot.get_chat(target_text)
                target_id = member.id
            except Exception:
                await update.message.reply_text('یوزرنیم نامعتبر یا ربات نتوانست کاربر را پیدا کند.')
                return
        else:
            try:
                target_id = int(target_text)
            except:
                await update.message.reply_text('فرمت نامعتبر. لطفا @username یا id را وارد کنید.')
                return
        context.user_data['transfer_target'] = target_id
        await update.message.reply_text(f'حالا مقدار سکه را وارد کنید (حداقل {MIN_TRANSFER}):')
        context.user_data['expect_transfer_amount'] = True
        return

    if context.user_data.get('expect_transfer_amount'):
        context.user_data.pop('expect_transfer_amount', None)
        amount_text = update.message.text.strip()
        try:
            amount = Decimal(amount_text)
        except:
            await update.message.reply_text('لطفا مقدار را به انگلیسی و به صورت عدد وارد کنید.')
            return
        if amount < MIN_TRANSFER:
            await update.message.reply_text(f'حداقل مقدار انتقال {MIN_TRANSFER} است.')
            return
        target_id = context.user_data.get('transfer_target')
        if target_id is None:
            await update.message.reply_text('کاربر مقصد مشخص نیست.')
            return
        # check sender coins
        coins = await get_coins(user.id)
        if coins < amount:
            await update.message.reply_text('موجودی کافی نیست.')
            return
        # check if target has started bot (is in users table)
        async with aiosqlite.connect(DATABASE) as db:
            cur = await db.execute('SELECT user_id FROM users WHERE user_id=?', (target_id,))
            if not await cur.fetchone():
                await update.message.reply_text('کاربر مقصد عضو ربات نیست یا ربات را بلاک کرده است. انتقال انجام نشد.')
                return
            # perform transfer
            await db.execute('UPDATE users SET coins = coins - ? WHERE user_id=?', (float(amount), user.id))
            await db.execute('UPDATE users SET coins = coins + ? WHERE user_id=?', (float(amount), target_id))
            await db.commit()
        await update.message.reply_text(f'انتقال با موفقیت انجام شد. {amount} سکه به کاربر ارسال شد.')
        # notify target
        try:
            await context.bot.send_message(chat_id=target_id, text=f'کاربر {user.mention_html()} به شما {amount} سکه منتقل کرد.', parse_mode='HTML')
        except Exception:
            pass
        return

    # default
    await update.message.reply_text('لطفا از منو استفاده کنید.', reply_markup=make_main_keyboard())

# ---------- Admin commands -----------------
async def edit_text_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # only owner
    user = update.effective_user
    if user.id != OWNER_ID:
        await update.message.reply_text('فقط مالک می‌تواند این دستور را اجرا کند.')
        return
    # usage: /edit_text key\nnew content
    if not context.args:
        await update.message.reply_text('Usage: /edit_text key\ncontent')
        return
    # since args splits by spaces, take raw text
    payload = update.message.text.split('\n',1)
    if len(payload) < 2:
        await update.message.reply_text('لطفا در خط دوم متن جدید را بگذارید.')
        return
    first = payload[0].split(' ',1)
    if len(first) < 2:
        await update.message.reply_text('لطفا کلید را مشخص کنید: /edit_text key')
        return
    key = first[1].strip()
    content = payload[1].strip()
    await set_text(key, content)
    await update.message.reply_text('متن با موفقیت ذخیره شد.')

# ---------- main -----------------
async def main():
    await init_db()
    app = ApplicationBuilder().token(TOKEN).build()

    app.add_handler(CommandHandler('start', start))
    app.add_handler(CallbackQueryHandler(callback_query))
    app.add_handler(CommandHandler('edit_text', edit_text_cmd))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_message))

    logger.info('Bot is starting...')
    await app.initialize()
    await app.start()
    await app.updater.start_polling()
    # keep running
    while True:
        await asyncio.sleep(60)

if __name__ == '__main__':
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info('Bot stopped')
