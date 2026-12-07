"""Deal lifecycle after an auction is won.

winner_found -> (seller pays unlock fee) -> unlocked -> replied -> completed
Side exits: cancelled_no_fee, refunded_no_reply, cancelled, reported -> resolved.
The phone's price is paid by the buyer to the seller directly; UFQ does NOT hold it.
"""
import uuid

from .accounts import apply_enforcement, recompute_trust, get_user
from .auction import close_due_auctions
from .db import audit, many, notify, one, tx
from .errors import UfqError

LIVE_AFTER_UNLOCK = ("unlocked", "replied")
REPORT_KINDS = {"off_platform_payment_offer", "swap_fraud", "misrepresentation", "no_show", "other"}


def _deal(ctx, deal_id):
    d = one(ctx, "SELECT * FROM deals WHERE id=?", (deal_id,))
    if not d:
        raise UfqError("no_deal", "Savdo topilmadi.", 404)
    return d


def _party(d, user_id):
    if user_id not in (d["seller_id"], d["buyer_id"]):
        raise UfqError("forbidden", "Bu savdo sizniki emas.", 403)


def _set(ctx, deal_id, status, **cols):
    sets = ", ".join(f"{k}=?" for k in cols)
    ctx.db.execute(f"UPDATE deals SET status=?, updated_at=?{', ' + sets if sets else ''} WHERE id=?",
                   (status, ctx.now(), *cols.values(), deal_id))


def public_deal(d: dict, user_id: int) -> dict:
    keys = ("id", "listing_id", "final_price", "fee_amount", "status", "fee_due_by", "reply_due_by")
    out = {k: d[k] for k in keys}
    out["role"] = "seller" if user_id == d["seller_id"] else "buyer"
    return out


def create_deal(ctx, L, buyer_id, price):
    with tx(ctx):
        cfg, now = ctx.cfg, ctx.now()
        used_free = one(ctx, "SELECT COUNT(*) c FROM deals WHERE seller_id=? AND unlocked_at IS NOT NULL",
                        (L["seller_id"],))["c"]
        fee = 0 if (cfg.unlock_fee_uzs == 0 or used_free < cfg.free_first_deals) else cfg.unlock_fee_uzs
        cur = ctx.db.execute(
            """INSERT INTO deals(listing_id,seller_id,buyer_id,final_price,fee_amount,status,fee_due_by,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (L["id"], L["seller_id"], buyer_id, price, fee, "winner_found", now + cfg.fee_window_s, now, now))
        deal = _deal(ctx, cur.lastrowid)
        audit(ctx, "system", "deal_created", f"deal:{deal['id']}", f"price={price} fee={fee}")
        if fee == 0:
            _unlock(ctx, deal, payer_id=L["seller_id"], payment_id=None, amount=0)
        else:
            notify(ctx, L["seller_id"], f"{L['model']} sotildi: {price} so'm. Xaridor aloqasini ochish uchun {fee} so'm "
                                        f"to'lang ({cfg.fee_window_s // 3600} soat ichida).")
            notify(ctx, buyer_id, f"Siz yutdingiz: {L['model']}, {price} so'm. Sotuvchi aloqani ochishi kutilmoqda.")
        return deal


def _unlock(ctx, deal, payer_id, payment_id, amount):
    now = ctx.now()
    ctx.db.execute("INSERT INTO contact_unlocks(deal_id,payer_id,amount,payment_id,unlocked_at) VALUES(?,?,?,?,?)",
                   (deal["id"], payer_id, amount, payment_id, now))
    _set(ctx, deal["id"], "unlocked", unlocked_at=now, reply_due_by=now + ctx.cfg.reply_window_s)
    audit(ctx, "system", "contacts_unlocked", f"deal:{deal['id']}", str(amount))
    msg = f"Aloqa ochildi (savdo #{deal['id']}). Telefon raqamini ilovada ko'ring."
    notify(ctx, deal["seller_id"], msg)
    notify(ctx, deal["buyer_id"], msg + f" {ctx.cfg.reply_window_s // 3600} soat ichida sotuvchiga javob bering.")


def request_fee_invoice(ctx, deal_id, user_id) -> dict:
    """Seller asks to pay. Returns/creates one pending invoice (idempotent)."""
    with tx(ctx):
        d = _deal(ctx, deal_id)
        if user_id != d["seller_id"]:
            raise UfqError("forbidden", "Haqni faqat sotuvchi to'laydi.", 403)
        if d["status"] != "winner_found":
            raise UfqError("bad_state", "Bu savdo uchun to'lov kerak emas yoki muddati o'tgan.")
        if ctx.now() > d["fee_due_by"]:
            raise UfqError("expired", "To'lov muddati tugagan.")
        inv = one(ctx, "SELECT * FROM payments WHERE deal_id=? AND kind='unlock_fee' AND status='pending'", (deal_id,))
        if not inv:
            ref = f"UFQ-{deal_id}-{uuid.uuid4().hex[:10]}"
            ctx.db.execute("INSERT INTO payments(deal_id,kind,amount,provider_ref,status,created_at) VALUES(?,?,?,?,?,?)",
                           (deal_id, "unlock_fee", d["fee_amount"], ref, "pending", ctx.now()))
            inv = one(ctx, "SELECT * FROM payments WHERE provider_ref=?", (ref,))
        return {"provider_ref": inv["provider_ref"], "amount": inv["amount"], "due_by": d["fee_due_by"]}


def confirm_payment(ctx, provider_ref, paid_amount, actor="provider"):
    """Called by the payment provider webhook adapter (Payme/Click: NOT implemented) or by an admin."""
    with tx(ctx):
        p = one(ctx, "SELECT * FROM payments WHERE provider_ref=?", (provider_ref,))
        if not p or p["kind"] != "unlock_fee":
            raise UfqError("no_payment", "To'lov topilmadi.", 404)
        if p["status"] == "paid":
            return _deal(ctx, p["deal_id"])  # idempotent
        if p["status"] != "pending":
            raise UfqError("bad_payment_state", "To'lov holati noto'g'ri.")
        if paid_amount != p["amount"]:
            raise UfqError("amount_mismatch", "To'lov summasi mos emas.")
        d = _deal(ctx, p["deal_id"])
        if d["status"] != "winner_found":
            raise UfqError("bad_state", "Savdo bu to'lovni qabul qilmaydi (muddati o'tgan bo'lishi mumkin).")
        ctx.db.execute("UPDATE payments SET status='paid', paid_at=? WHERE id=?", (ctx.now(), p["id"]))
        audit(ctx, actor, "fee_paid", f"deal:{d['id']}", provider_ref)
        _unlock(ctx, d, d["seller_id"], p["id"], p["amount"])
        return _deal(ctx, d["id"])


def get_contact(ctx, deal_id, user_id) -> dict:
    d = _deal(ctx, deal_id)
    _party(d, user_id)
    if d["status"] not in ("unlocked", "replied", "completed", "reported", "resolved") or d["unlocked_at"] is None:
        raise UfqError("locked", "Aloqa hali ochilmagan.", 403)
    other = get_user(ctx, d["buyer_id"] if user_id == d["seller_id"] else d["seller_id"])
    return {"phone": other["phone"], "telegram": other["tg_username"], "region": other["region"]}


def buyer_reply(ctx, deal_id, user_id):
    with tx(ctx):
        d = _deal(ctx, deal_id)
        if user_id != d["buyer_id"]:
            raise UfqError("forbidden", "Faqat xaridor javob beradi.", 403)
        if d["status"] != "unlocked":
            raise UfqError("bad_state", "Savdo holati mos emas.")
        _set(ctx, deal_id, "replied")
        notify(ctx, d["seller_id"], f"Xaridor aloqaga chiqdi (savdo #{deal_id}).")


def complete(ctx, deal_id, user_id, rating=None):
    with tx(ctx):
        d = _deal(ctx, deal_id)
        _party(d, user_id)
        if d["status"] not in LIVE_AFTER_UNLOCK:
            raise UfqError("bad_state", "Savdo holati mos emas.")
        col = "seller_done" if user_id == d["seller_id"] else "buyer_done"
        ctx.db.execute(f"UPDATE deals SET {col}=1, updated_at=? WHERE id=?", (ctx.now(), deal_id))
        if rating is not None:
            if not 1 <= rating <= 5:
                raise UfqError("bad_rating", "Baho 1 dan 5 gacha.")
            other = d["buyer_id"] if user_id == d["seller_id"] else d["seller_id"]
            ctx.db.execute("INSERT OR REPLACE INTO ratings(deal_id,rater_id,ratee_id,score) VALUES(?,?,?,?)",
                           (deal_id, user_id, other, rating))
        d = _deal(ctx, deal_id)
        if d["seller_done"] and d["buyer_done"]:
            _set(ctx, deal_id, "completed")
            recompute_trust(ctx, d["seller_id"])
            recompute_trust(ctx, d["buyer_id"])
            audit(ctx, "system", "deal_completed", f"deal:{deal_id}")
        return _deal(ctx, deal_id)


def _refund_fee(ctx, deal, reason):
    p = one(ctx, "SELECT * FROM payments WHERE deal_id=? AND kind='unlock_fee' AND status='paid'", (deal["id"],))
    if not p:
        return
    ctx.db.execute("UPDATE payments SET status='refund_pending' WHERE id=?", (p["id"],))
    ctx.db.execute("INSERT INTO payments(deal_id,kind,amount,provider_ref,status,created_at) VALUES(?,?,?,?,?,?)",
                   (deal["id"], "refund", p["amount"], f"RF-{p['provider_ref']}", "pending", ctx.now()))
    audit(ctx, "system", "fee_refund_queued", f"deal:{deal['id']}", reason)
    notify(ctx, deal["seller_id"], f"Xizmat haqi ({p['amount']} so'm) qaytariladi: {reason}")


def cancel(ctx, deal_id, user_id, reason="bekor qilindi"):
    """Buyer cancels after unlock -> seller's fee is refunded and buyer is sanctioned.
    Seller cancels -> no refund and seller is sanctioned. (Rule is a proposal; confirm in interviews.)"""
    with tx(ctx):
        d = _deal(ctx, deal_id)
        _party(d, user_id)
        if d["status"] not in LIVE_AFTER_UNLOCK:
            raise UfqError("bad_state", "Savdo holati mos emas.")
        _set(ctx, deal_id, "cancelled")
        other = d["seller_id"] if user_id == d["buyer_id"] else d["buyer_id"]
        if user_id == d["buyer_id"]:
            _refund_fee(ctx, d, "xaridor bekor qildi")
        apply_enforcement(ctx, user_id, f"yutilgan savdoni bekor qildi: {reason}")
        notify(ctx, other, f"Savdo #{deal_id} bekor qilindi.")
        audit(ctx, f"user:{user_id}", "deal_cancelled", f"deal:{deal_id}", reason)


def report(ctx, deal_id, user_id, kind, text="", evidence=()):
    with tx(ctx):
        d = _deal(ctx, deal_id)
        _party(d, user_id)
        if kind not in REPORT_KINDS:
            raise UfqError("bad_kind", "Shikoyat turi noto'g'ri.")
        if d["status"] not in ("unlocked", "replied", "completed"):
            raise UfqError("bad_state", "Bu bosqichda shikoyat qilib bo'lmaydi.")
        cur = ctx.db.execute("INSERT INTO disputes(deal_id,opened_by,kind,text,created_at) VALUES(?,?,?,?,?)",
                             (deal_id, user_id, kind, text, ctx.now()))
        for e in evidence:
            ctx.db.execute("INSERT INTO evidence(dispute_id,deal_id,uploader_id,kind,file_ref,created_at) VALUES(?,?,?,?,?,?)",
                           (cur.lastrowid, deal_id, user_id, e.get("kind", "photo"), e["file_ref"], ctx.now()))
        _set(ctx, deal_id, "reported")
        audit(ctx, f"user:{user_id}", "dispute_opened", f"deal:{deal_id}", kind)
        return {"dispute_id": cur.lastrowid}


def resolve_dispute(ctx, dispute_id, decision, refund_fee=False, enforce_user=None, reason="",
                    intentional=False, severe=False, actor="admin"):
    """Human decision. Evidence to compare: listing vs seller proof vs buyer proof vs handover record."""
    with tx(ctx):
        dp = one(ctx, "SELECT * FROM disputes WHERE id=?", (dispute_id,))
        if not dp or dp["status"] != "open":
            raise UfqError("no_dispute", "Ochiq shikoyat topilmadi.", 404)
        d = _deal(ctx, dp["deal_id"])
        if refund_fee:
            _refund_fee(ctx, d, "shikoyat bo'yicha qaror")
        if enforce_user:
            apply_enforcement(ctx, enforce_user, reason or dp["kind"], intentional, severe, actor)
        ctx.db.execute("UPDATE disputes SET status='resolved', decision=?, resolved_at=? WHERE id=?",
                       (decision, ctx.now(), dispute_id))
        _set(ctx, d["id"], "resolved")
        audit(ctx, actor, "dispute_resolved", f"dispute:{dispute_id}", decision)
        for uid in (d["seller_id"], d["buyer_id"]):
            notify(ctx, uid, f"Shikoyat #{dispute_id} bo'yicha qaror: {decision}")


def process_deadlines(ctx) -> dict:
    out = {"no_fee": 0, "no_reply": 0}
    now = ctx.now()
    with tx(ctx):
        for d in many(ctx, "SELECT * FROM deals WHERE status='winner_found' AND fee_due_by<?", (now,)):
            _set(ctx, d["id"], "cancelled_no_fee")
            ctx.db.execute("UPDATE listings SET status='unsold' WHERE id=?", (d["listing_id"],))
            ctx.db.execute("UPDATE payments SET status='failed' WHERE deal_id=? AND kind='unlock_fee' AND status='pending'", (d["id"],))
            notify(ctx, d["seller_id"], f"Haq to'lanmadi, savdo #{d['id']} bekor qilindi.")
            notify(ctx, d["buyer_id"], f"Sotuvchi aloqani ochmadi, savdo #{d['id']} bekor qilindi.")
            out["no_fee"] += 1
        for d in many(ctx, "SELECT * FROM deals WHERE status='unlocked' AND reply_due_by<?", (now,)):
            _set(ctx, d["id"], "refunded_no_reply")
            _refund_fee(ctx, d, "xaridor javob bermadi")
            apply_enforcement(ctx, d["buyer_id"], "yutgan auksionida sotuvchiga javob bermadi")
            out["no_reply"] += 1
    return out


def tick(ctx) -> dict:
    closed = close_due_auctions(ctx)
    return {"closed_with_winner": closed, **process_deadlines(ctx)}


def my_deals(ctx, user_id):
    return [public_deal(d, user_id) for d in many(
        ctx, "SELECT * FROM deals WHERE seller_id=? OR buyer_id=? ORDER BY id DESC", (user_id, user_id))]
