import asyncio
import uuid
import os
import json
from datetime import datetime, timedelta
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, ContextTypes
from solana.rpc.api import Client
from solana.publickey import PublicKey
import sqlite3

# ============ KONFIGURÁCIÓ ============
TELEGRAM_TOKEN = "8925644957:AAHIG4TuQYft7EGtRZ2RFsF6VeJkZWc7xU0"
SOLANA_RPC = "https://api.mainnet-beta.solana.com"
SOLANA_WALLET = "BinMSQsigtYuE48oJ2XxNQ4FnjVPDYFWAbySSUN8kovD"
PAYMENT_TIMEOUT = 15
MIN_CONFIRMATIONS = 32

# ============ HELYSZÍNEK ============
HELYSZINEK = {
    "budapest": {"name": "Budapest", "cim": "VII. kerület, Erzsébet körút 12.", "emoji": "🏙️"},
    "debrecen": {"name": "Debrecen", "cim": "Piac utca 23.", "emoji": "🏛️"},
    "szeged": {"name": "Szeged", "cim": "Kárász utca 8.", "emoji": "🌊"},
    "miskolc": {"name": "Miskolc", "cim": "Szent István út 45.", "emoji": "⛰️"},
    "veszprem": {"name": "Veszprém", "cim": "Fő tér 5.", "emoji": "🏰"}
}

# ============ KATALÓGUS ============
KATALOGUS = {
    "1": {"name": "Bob Marley Póló", "price": 0.5, "emoji": "👕", "desc": "Eredeti Bob Marley design"},
    "2": {"name": "Marley Kárpát", "price": 1.0, "emoji": "🖼️", "desc": "Kézzel festett kárpát"},
    "3": {"name": "Raszta Karkötő", "price": 0.3, "emoji": "📿", "desc": "Kézzel készített"},
    "4": {"name": "Bob Marley Naptár", "price": 0.7, "emoji": "📅", "desc": "2026-os limitált kiadás"},
    "5": {"name": "Marley Füzet", "price": 0.4, "emoji": "📓", "desc": "Exkluzív design"},
    "6": {"name": "Egyedi Kép", "price": 2.0, "emoji": "🎨", "desc": "Személyre szabott"}
}

# ============ ADATBÁZIS ============
def init_db():
    conn = sqlite3.connect('bob_marley.db')
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS orders (
            order_id TEXT PRIMARY KEY,
            user_id INTEGER,
            helyszin TEXT,
            product_id TEXT,
            amount REAL,
            wallet_address TEXT,
            status TEXT DEFAULT 'pending',
            tx_signature TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    conn.close()

def save_order(order_id, user_id, helyszin, product_id, amount, wallet):
    conn = sqlite3.connect('bob_marley.db')
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO orders (order_id, user_id, helyszin, product_id, amount, wallet_address) VALUES (?, ?, ?, ?, ?, ?)",
        (order_id, user_id, helyszin, product_id, amount, wallet)
    )
    conn.commit()
    conn.close()

def get_order(order_id):
    conn = sqlite3.connect('bob_marley.db')
    cur = conn.cursor()
    cur.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,))
    result = cur.fetchone()
    conn.close()
    return result

def update_order_status(order_id, status, tx_sig=None):
    conn = sqlite3.connect('bob_marley.db')
    cur = conn.cursor()
    if tx_sig:
        cur.execute("UPDATE orders SET status = ?, tx_signature = ? WHERE order_id = ?", (status, tx_sig, order_id))
    else:
        cur.execute("UPDATE orders SET status = ? WHERE order_id = ?", (status, order_id))
    conn.commit()
    conn.close()

def get_user_orders(user_id):
    conn = sqlite3.connect('bob_marley.db')
    cur = conn.cursor()
    cur.execute("SELECT * FROM orders WHERE user_id = ? ORDER BY created_at DESC", (user_id,))
    result = cur.fetchall()
    conn.close()
    return result

# ============ SOLANA ============
solana_client = Client(SOLANA_RPC)

async def get_solana_balance(wallet_address):
    try:
        pubkey = PublicKey(wallet_address)
        response = solana_client.get_balance(pubkey)
        if response['result']:
            return response['result']['value'] / 1_000_000_000
        return 0.0
    except:
        return 0.0

async def check_incoming_payment(wallet_address, expected_amount):
    try:
        pubkey = PublicKey(wallet_address)
        response = solana_client.get_signatures_for_address(pubkey, limit=20)
        if not response['result']:
            return None, 0
        for tx in response['result']:
            tx_time = datetime.fromtimestamp(tx['blockTime'])
            if datetime.now() - tx_time > timedelta(minutes=PAYMENT_TIMEOUT):
                continue
            if tx['confirmationStatus'] in ['finalized', 'confirmed']:
                if tx['confirmationCount'] and tx['confirmationCount'] >= MIN_CONFIRMATIONS:
                    tx_detail = solana_client.get_transaction(tx['signature'])
                    if tx_detail['result']:
                        meta = tx_detail['result'].get('meta', {})
                        pre_balance = meta.get('preBalances', [0])[0] / 1_000_000_000
                        post_balance = meta.get('postBalances', [0])[0] / 1_000_000_000
                        received_amount = post_balance - pre_balance
                        if received_amount >= expected_amount:
                            return tx['signature'], received_amount
        return None, 0
    except:
        return None, 0

async def monitor_payment(order_id, wallet_address, expected_amount, context, user_id, helyszin, product_id):
    for i in range(PAYMENT_TIMEOUT * 6):
        await asyncio.sleep(10)
        tx_sig, received_amount = await check_incoming_payment(wallet_address, expected_amount)
        if tx_sig:
            order = get_order(order_id)
            if order and order[6] == 'pending':
                update_order_status(order_id, 'paid', tx_sig)
                helyszin_nev = HELYSZINEK[helyszin]['name']
                helyszin_cim = HELYSZINEK[helyszin]['cim']
                termek_nev = KATALOGUS[product_id]['name']
                extra = received_amount - expected_amount
                extra_text = f"\n💰 *Többlet:* `{extra:.4f} SOL`" if extra > 0 else ""
                await context.bot.send_message(
                    chat_id=user_id,
                    text=f"✅ *FIZETÉS MEGERKEZETT!* 🎉\n\n"
                         f"📦 *Termék:* {termek_nev}\n"
                         f"💰 *Kért összeg:* `{expected_amount} SOL`\n"
                         f"💵 *Beérkezett:* `{received_amount:.4f} SOL`{extra_text}\n"
                         f"🆔 *Rendelés:* #{order_id}\n\n"
                         f"🏠 *ÁTVÉTELI HELYSZÍN:*\n"
                         f"📍 *Város:* {helyszin_nev}\n"
                         f"📌 *Cím:* {helyszin_cim}\n\n"
                         f"🙏 Köszönjük a vásárlást!",
                    parse_mode='Markdown'
                )
                return True
    update_order_status(order_id, 'timeout')
    await context.bot.send_message(
        chat_id=user_id,
        text="❌ *IDŐTÚLLÉPÉS*\n\nA fizetési határidő lejárt! Kérlek, indíts új rendelést.",
        parse_mode='Markdown'
    )
    return False

# ============ TELEGRAM BOT ============

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [
        [InlineKeyboardButton("📦 KATALÓGUS", callback_data="menu_katalogus")],
        [InlineKeyboardButton("📍 HELYSZÍNEK", callback_data="menu_helyszinek")],
        [InlineKeyboardButton("📋 RENDELÉSEIM", callback_data="menu_rendelesek")],
        [InlineKeyboardButton("💬 ÜGYFÉLSZOLGÁLAT", callback_data="menu_ugyfelszolg")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    await update.message.reply_text(
        f"🇯🇲 *BOB MARLEY SHOP* 🇯🇲\n\n"
        f"*Miért válassz minket?*\n"
        f"✅ A legjobb árak a piacon\n"
        f"✅ Gondosan válogatott minőség\n"
        f"✅ Exkluzív kedvezmények\n"
        f"✅ Gyors és segítőkész támogatás\n\n"
        f"*Válassz egy menüpontot:*",
        reply_markup=reply_markup,
        parse_mode='Markdown'
    )

async def menu_kezelo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    user_id = query.message.chat_id

    if data == "menu_katalogus":
        keyboard = []
        for key, item in KATALOGUS.items():
            keyboard.append([InlineKeyboardButton(
                f"{item['emoji']} {item['name']} - {item['price']} SOL",
                callback_data=f"termek_{key}"
            )])
        keyboard.append([InlineKeyboardButton("🔙 Vissza", callback_data="menu_fomenu")])
        reply_markup = InlineKeyboardMarkup(keyboard)
        await query.edit_message_text("📦 *KATALÓGUS*\n\nVálassz egy terméket:", reply_markup=reply_markup, parse_mode='Markdown')

    elif data.startswith("termek_"):
        product_id = data.split('_')[1]
        context.user_data['product_id'] = product_id
        item = KATALOGUS[product_id]
        keyboard = [
            [InlineKeyboardButton("📍 Helyszín kiválasztása", callback_data="menu_helyszinek")],
            [InlineKeyboardButton("🔙 Vissza", callback_data="menu_katalogus")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await query.edit_message_text(
            f"✅ *{item['name']}*\n\n📝 *Leírás:* {item['desc']}\n💰 *Ár:* {item['price']} SOL\n\n📌 *Most válassz helyszínt!*",
            reply_markup=reply_markup,
            parse_mode='Markdown'
        )

    elif data == "menu_helyszinek":
        keyboard = []
        for key, hely in HELYSZINEK.items():
            keyboard.append([InlineKeyboardButton(f"{hely['emoji']} {hely['name']}", callback_data=f"hely_{key}")])
        keyboard.append([InlineKeyboardButton("🔙 Vissza", callback_data="menu_fomenu")])
        reply_markup = InlineKeyboardMarkup(keyboard)
        await query.edit_message_text("📍 *HELYSZÍNEK*\n\nVálassz egy átvételi helyszínt:", reply_markup=reply_markup, parse_mode='Markdown')

    elif data.startswith("hely_"):
        hely_key = data.split('_')[1]
        context.user_data['helyszin'] = hely_key
        if context.user_data.get('product_id'):
            keyboard = [[InlineKeyboardButton("💳 FIZETÉS", callback_data="menu_fizetes")]]
            reply_markup = InlineKeyboardMarkup(keyboard)
            termek = KATALOGUS[context.user_data['product_id']]
            await query.edit_message_text(
                f"✅ Helyszín: *{HELYSZINEK[hely_key]['name']}*\n📦 Termék: *{termek['name']}*\n💰 Összeg: *{termek['price']} SOL*\n\nNyomd meg a FIZETÉS gombot!",
                reply_markup=reply_markup,
                parse_mode='Markdown'
            )
        else:
            keyboard = [[InlineKeyboardButton("📦 Katalógus", callback_data="menu_katalogus")]]
            reply_markup = InlineKeyboardMarkup(keyboard)
            await query.edit_message_text(f"✅ Helyszín: *{HELYSZINEK[hely_key]['name']}*\n\nMost válassz terméket!", reply_markup=reply_markup, parse_mode='Markdown')

    elif data == "menu_fizetes":
        await fizetes_inditas(update, context)

    elif data == "menu_rendelesek":
        orders = get_user_orders(user_id)
        if not orders:
            text = "📋 *RENDELÉSEK*\n\nNincs még egyetlen rendelésed sem."
        else:
            text = "📋 *RENDELÉSEIM*\n\n"
            for order in orders[:5]:
                status_emoji = "✅" if order[6] == 'paid' else "⏳" if order[6] == 'pending' else "❌"
                text += f"{status_emoji} #{order[0]} - {KATALOGUS[order[3]]['name']}\n"
        keyboard = [[InlineKeyboardButton("🔙 Vissza", callback_data="menu_fomenu")]]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await query.edit_message_text(text, reply_markup=reply_markup, parse_mode='Markdown')

    elif data == "menu_ugyfelszolg":
        text = "💬 *ÜGYFÉLSZOLGÁLAT*\n\n📧 Email: bobmarleyshop@gmail.com\n💬 Telegram: @BobMarleySupport\n\n⏰ Elérhetőség: Hétfő-Péntek 9:00-18:00"
        keyboard = [[InlineKeyboardButton("🔙 Vissza", callback_data="menu_fomenu")]]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await query.edit_message_text(text, reply_markup=reply_markup, parse_mode='Markdown')

    elif data == "menu_fomenu":
        keyboard = [
            [InlineKeyboardButton("📦 KATALÓGUS", callback_data="menu_katalogus")],
            [InlineKeyboardButton("📍 HELYSZÍNEK", callback_data="menu_helyszinek")],
            [InlineKeyboardButton("📋 RENDELÉSEIM", callback_data="menu_rendelesek")],
            [InlineKeyboardButton("💬 ÜGYFÉLSZOLGÁLAT", callback_data="menu_ugyfelszolg")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await query.edit_message_text("🇯🇲 *BOB MARLEY SHOP* 🇯🇲\n\n*Válassz egy menüpontot:*", reply_markup=reply_markup, parse_mode='Markdown')

async def fizetes_inditas(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user_id = query.message.chat_id
    product_id = context.user_data.get('product_id')
    helyszin = context.user_data.get('helyszin')
    if not product_id or not helyszin:
        await query.edit_message_text("❌ *HIBA*\n\nElőbb válassz terméket és helyszínt!", parse_mode='Markdown')
        return
    termek = KATALOGUS[product_id]
    amount = termek['price']
    wallet = SOLANA_WALLET
    order_id = str(uuid.uuid4())[:8]
    save_order(order_id, user_id, helyszin, product_id, amount, wallet)
    context.user_data['order_id'] = order_id
    balance = await get_solana_balance(wallet)
    text = (
        f"💳 *FIZETÉS*\n\n"
        f"📍 *Helyszín:* {HELYSZINEK[helyszin]['name']}\n"
        f"📦 *Termék:* {termek['name']}\n"
        f"💰 *Összeg:* `{amount} SOL`\n"
        f"🆔 *Rendelés:* #{order_id}\n\n"
        f"🏦 *Címzett Solana címe:*\n`{wallet}`\n\n"
        f"📊 *Aktuális egyenleg:* `{balance:.4f} SOL`\n\n"
        f"⏳ *Fizetési határidő:* {PAYMENT_TIMEOUT} perc\n"
        f"📌 *Pontosan {amount} SOL-t utalj!*"
    )
    keyboard = [[InlineKeyboardButton("🔙 Vissza", callback_data="menu_fomenu")]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode='Markdown')
    asyncio.create_task(monitor_payment(order_id, wallet, amount, context, user_id, helyszin, product_id))

# ============ MAIN ============
def main():
    init_db()
    application = Application.builder().token(TELEGRAM_TOKEN).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CallbackQueryHandler(menu_kezelo))
    print("🤖 Bob Marley Shop Bot elindult!")
    print(f"💰 Wallet: {SOLANA_WALLET}")
    print("📡 Fizetés figyelés aktív...")
    application.run_polling()

if __name__ == "__main__":
    main()
