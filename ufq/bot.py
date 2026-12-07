"""Telegram bot: opens the Mini App, verifies phone via contact share, delivers outbox notifications.

handle_update() is pure (returns Telegram API calls) so it is unit-tested; run() is the thin network loop
and has NOT been exercised against the real Telegram API yet.
"""
import asyncio

import httpx

from . import accounts
from .db import Context, many, tx
from .errors import UfqError


def handle_update(ctx: Context, update: dict) -> list[tuple[str, dict]]:
    msg = update.get("message")
    if not msg:
        return []
    chat, frm = msg["chat"]["id"], msg["from"]
    user = accounts.upsert_user(ctx, frm["id"], frm.get("username"))
    contact = msg.get("contact")
    if contact:
        if contact.get("user_id") != frm["id"]:   # someone forwarding another person's contact
            return [("sendMessage", {"chat_id": chat, "text": "Faqat o'zingizning kontaktingizni ulashing."})]
        try:
            accounts.set_phone(ctx, user["id"], contact["phone_number"])
        except UfqError as e:
            return [("sendMessage", {"chat_id": chat, "text": e.message})]
        return [("sendMessage", {"chat_id": chat, "text": "Raqamingiz tasdiqlandi. Ilovani oching.",
                                 "reply_markup": _open_app(ctx)})]
    if (msg.get("text") or "").startswith("/start"):
        if not user["phone"]:
            return [("sendMessage", {"chat_id": chat, "text": "UFQ'ga xush kelibsiz. Davom etish uchun raqamingizni ulashing.",
                                     "reply_markup": {"keyboard": [[{"text": "Raqamni ulashish", "request_contact": True}]],
                                                      "resize_keyboard": True, "one_time_keyboard": True}})]
        return [("sendMessage", {"chat_id": chat, "text": "UFQ ilovasini oching.", "reply_markup": _open_app(ctx)})]
    return []


def _open_app(ctx):
    return {"inline_keyboard": [[{"text": "UFQ'ni ochish", "web_app": {"url": ctx.cfg.webapp_url}}]]}


def pending_notifications(ctx: Context, limit=50):
    rows = many(ctx, "SELECT o.id, u.telegram_id, o.text FROM outbox o JOIN users u ON u.id=o.user_id "
                     "WHERE o.sent_at IS NULL ORDER BY o.id LIMIT ?", (limit,))
    return rows


def mark_sent(ctx: Context, outbox_id: int):
    with tx(ctx):
        ctx.db.execute("UPDATE outbox SET sent_at=? WHERE id=?", (ctx.now(), outbox_id))


async def run(ctx: Context):
    base = f"https://api.telegram.org/bot{ctx.cfg.bot_token}"
    offset = 0
    async with httpx.AsyncClient(timeout=40) as http:
        async def call(method, payload):
            return await http.post(f"{base}/{method}", json=payload)

        async def poll():
            nonlocal offset
            while True:
                r = (await http.get(f"{base}/getUpdates", params={"timeout": 30, "offset": offset})).json()
                for upd in r.get("result", []):
                    offset = upd["update_id"] + 1
                    for method, payload in handle_update(ctx, upd):
                        await call(method, payload)

        async def push():
            while True:
                for n in pending_notifications(ctx):
                    resp = await call("sendMessage", {"chat_id": n["telegram_id"], "text": n["text"]})
                    if resp.status_code == 200 or resp.status_code in (400, 403):  # 403 = user blocked the bot
                        mark_sent(ctx, n["id"])
                await asyncio.sleep(3)

        await asyncio.gather(poll(), push())


if __name__ == "__main__":
    from .config import Settings
    from .db import connect
    asyncio.run(run(connect(Settings())))
