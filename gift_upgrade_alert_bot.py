#!/usr/bin/env python3
"""Telegram bot: alerts when Telegram gifts receive upgrade options.

Install: pip install python-telegram-bot==22.5 requests python-dotenv
Create .env with BOT_TOKEN=... and run python gift_upgrade_alert_bot.py
"""
import os
import json
import logging
import asyncio
from pathlib import Path
from urllib.parse import urlencode

import requests
from dotenv import load_dotenv
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes



load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
API_BASE = "https://api.changes.tg"
POLL_SECONDS = int(os.getenv("POLL_SECONDS", "30"))
STATE_FILE = Path("gift_upgrade_state.json")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("gift-upgrade-alert")



def load_state():
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            log.warning("State file unreadable; starting fresh")
    return {"cursor": None, "subscribers": []}



def save_state(state):
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def fetch_changes(cursor=None):
    params = {"types": "gift.upgrades_added", "limit": 100}
    if cursor is not None:
        params["since"] = cursor
    url = f"{API_BASE}/changes?{urlencode(params)}"
    r = requests.get(url, timeout=20)
    r.raise_for_status()
    payload = r.json()
    if isinstance(payload, list):
        events = payload
        next_cursor = None
    elif isinstance(payload, dict):
        events = payload.get("changes", payload.get("events", payload.get("results", [])))
        next_cursor = payload.get("next")
    else:
        raise ValueError("Unexpected API response format")
    if not isinstance(events, list):
        raise ValueError("API response does not contain an event list")
    return events, next_cursor


def event_key(event):
    return str(event.get("id", event.get("at", "")))


def gift_name(event):
    return str(event.get("gift") or event.get("giftName") or event.get("giftId") or "Unknown gift")


def format_event(event):
    name = gift_name(event)
    gift_id = event.get("giftId")
    at = event.get("at")
    text = f"🎁 <b>Появилось улучшение подарка!</b>\n\n<b>Подарок:</b> {name}"
    if gift_id:
        text += f"\n<b>ID:</b> <code>{gift_id}</code>"
    if at:
        text += f"\n<b>Время события:</b> {at}"
    text += "\n\nИсточник: GiftChanges API"
    return text


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    state = load_state()
    subscribers = set(state.get("subscribers", []))
    subscribers.add(chat_id)
    state["subscribers"] = list(subscribers)
    save_state(state)
    await update.message.reply_text(
        "Готово! Буду присылать сюда уведомления, когда у подарков появятся новые улучшения.\n\n"
        "Команды:\n/start — включить уведомления\n/stop — отключить уведомления\n/status — статус подписки"
    )


async def stop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    state = load_state()
    state["subscribers"] = [x for x in state.get("subscribers", []) if x != chat_id]
    save_state(state)
    await update.message.reply_text("Уведомления отключены. Чтобы снова включить — /start")


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    state = load_state()
    subscribed = update.effective_chat.id in state.get("subscribers", [])
    await update.message.reply_text("Уведомления включены ✅" if subscribed else "Уведомления выключены. Напиши /start для включения.")


async def poll_job(context: ContextTypes.DEFAULT_TYPE):
    state = load_state()
    cursor = state.get("cursor")
    try:
        events, next_cursor = await asyncio.to_thread(fetch_changes, cursor)
        # On the first run, establish a baseline and don't send old events.
        if cursor is None:
            latest = max((event_key(e) for e in events), default=None)
            state["cursor"] = next_cursor if next_cursor is not None else latest
            save_state(state)
            log.info("Baseline initialized; existing events will not be announced")
            return
        events = sorted(events, key=lambda e: str(e.get("id", e.get("at", ""))))
        for event in events:
            event_id = event_key(event)
            if not event_id:
                continue
            for chat_id in list(state.get("subscribers", [])):
                try:
                    await context.bot.send_message(chat_id=int(chat_id), text=format_event(event), parse_mode="HTML")
                except Exception as exc:
                    log.warning("Failed to send to %s: %s", chat_id, exc)
        if next_cursor is not None:
            state["cursor"] = next_cursor
        elif events:
            state["cursor"] = event_key(events[-1])
        save_state(state)
    except Exception:
        log.exception("Polling failed; will retry next cycle")


def main():
    if not BOT_TOKEN:
        raise SystemExit("Missing BOT_TOKEN. Put your bot token in a .env file.")
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("stop", stop))
    app.add_handler(CommandHandler("status", status))
    app.job_queue.run_repeating(poll_job, interval=POLL_SECONDS, first=5)
    log.info("Bot started. Polling every %s seconds", POLL_SECONDS)
    app.run_polling()


if __name__ == "__main__":
    main()
