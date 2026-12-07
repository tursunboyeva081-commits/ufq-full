from .accounts import assert_can_trade, get_user
from .db import audit, many, notify, one, tx
from .errors import UfqError
from .geo import REGIONS, can_reach, near
from . import risk

EVIDENCE_KINDS = {"photo", "video", "imei_screenshot", "receipt"}
DELIVERY = {"meet_only", "delivers"}


def min_step(cfg, price: int) -> int:
    for limit, step in cfg.step_tiers:
        if limit is None or price < limit:
            return step


def _mask(imei: str) -> str:
    return "***********" + imei[-4:]


def public_listing(ctx, L: dict, viewer_id=None) -> dict:
    seller = get_user(ctx, L["seller_id"])
    n = one(ctx, "SELECT COUNT(*) c FROM bids WHERE listing_id=?", (L["id"],))["c"]
    out = {k: L[k] for k in ("id", "model", "storage_gb", "condition_text", "start_price", "current_price",
                             "buy_now_price", "region", "delivery_mode", "ends_at", "status")}
    out.update(imei_masked=_mask(L["imei"]), bid_count=n, reserve_set=L["reserve_price"] is not None,
               seller={"id": seller["id"], "trust_score": seller["trust_score"], "level": seller["level"]},
               min_next_bid=(L["start_price"] if n == 0 else L["current_price"] + min_step(ctx.cfg, L["current_price"])))
    out["evidence"] = many(ctx, "SELECT kind,file_ref FROM evidence WHERE listing_id=?", (L["id"],))
    return out


def create_listing(ctx, seller_id, model, storage_gb, imei, condition_text, start_price, duration_s,
                   evidence, region=None, delivery_mode="meet_only", reserve_price=None, buy_now_price=None) -> dict:
    cfg = ctx.cfg
    with tx(ctx):
        seller = assert_can_trade(ctx, seller_id, need_level=1)
        region = region or seller["region"]
        if region not in REGIONS:
            raise UfqError("bad_region", "Viloyat noto'g'ri.")
        if delivery_mode not in DELIVERY:
            raise UfqError("bad_delivery", "Yetkazish turi noto'g'ri.")
        if not model.strip() or not condition_text.strip():
            raise UfqError("missing_fields", "Model va holat tavsifi majburiy.")
        if start_price <= 0 or (reserve_price is not None and reserve_price < start_price) or \
           (buy_now_price is not None and buy_now_price <= start_price) or \
           (buy_now_price is not None and reserve_price is not None and buy_now_price < reserve_price):
            raise UfqError("bad_price", "Narxlar mos emas (boshlang'ich <= minimal <= hoziroq sotib olish).")
        if not (cfg.min_auction_s <= duration_s <= cfg.max_auction_s):
            raise UfqError("bad_duration", "Auksion muddati ruxsat etilgan oraliqda emas.")
        kinds = [e["kind"] for e in evidence]
        if any(k not in EVIDENCE_KINDS for k in kinds) or any(not e.get("file_ref") for e in evidence):
            raise UfqError("bad_evidence", "Dalil turi yoki fayl noto'g'ri.")
        if len(evidence) < cfg.min_evidence or "imei_screenshot" not in kinds:
            raise UfqError("need_evidence", f"Kamida {cfg.min_evidence} ta dalil va IMEI skrinshoti kerak.")

        flags = risk.check_listing(ctx, seller, imei, model, storage_gb, start_price)
        high = [f for f in flags if f[1] == risk.HIGH]
        if any(f[0] == "imei_duplicate_live" for f in high):
            raise UfqError("imei_duplicate", "Bu IMEI bilan faol e'lon allaqachon bor.")
        if any(f[0] == "imei_invalid" for f in high):
            raise UfqError("imei_invalid", "IMEI noto'g'ri (15 raqam, nazorat raqami mos kelmadi).")

        auto = seller["level"] >= cfg.auto_approve_level and not flags
        status = "active" if auto else "pending_review"
        now = ctx.now()
        cur = ctx.db.execute(
            """INSERT INTO listings(seller_id,model,storage_gb,imei,condition_text,start_price,reserve_price,
               buy_now_price,region,delivery_mode,duration_s,ends_at,status,current_price,created_at,activated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (seller_id, model.strip(), storage_gb, imei, condition_text.strip(), start_price, reserve_price,
             buy_now_price, region, delivery_mode, duration_s, now + duration_s if auto else None,
             status, start_price, now, now if auto else None))
        lid = cur.lastrowid
        for e in evidence:
            ctx.db.execute("INSERT INTO evidence(listing_id,uploader_id,kind,file_ref,created_at) VALUES(?,?,?,?,?)",
                           (lid, seller_id, e["kind"], e["file_ref"], now))
        for rule, sev, detail in flags:
            ctx.db.execute("INSERT INTO risk_flags(listing_id,user_id,rule,severity,detail,created_at) VALUES(?,?,?,?,?,?)",
                           (lid, seller_id, rule, sev, detail, now))
        audit(ctx, f"user:{seller_id}", "listing_created", f"listing:{lid}", status)
        return {"id": lid, "status": status, "flags": [f[0] for f in flags]}


def approve_listing(ctx, listing_id, actor="admin"):
    with tx(ctx):
        L = one(ctx, "SELECT * FROM listings WHERE id=?", (listing_id,))
        if not L or L["status"] != "pending_review":
            raise UfqError("not_pending", "E'lon tekshiruv holatida emas.", 404)
        now = ctx.now()
        ctx.db.execute("UPDATE listings SET status='active', activated_at=?, ends_at=? WHERE id=?",
                       (now, now + L["duration_s"], listing_id))
        audit(ctx, actor, "listing_approved", f"listing:{listing_id}")
        notify(ctx, L["seller_id"], f"E'loningiz ({L['model']}) tasdiqlandi, auksion boshlandi.")


def reject_listing(ctx, listing_id, reason, actor="admin"):
    with tx(ctx):
        L = one(ctx, "SELECT * FROM listings WHERE id=?", (listing_id,))
        if not L or L["status"] not in ("pending_review", "active"):
            raise UfqError("not_found", "E'lon topilmadi.", 404)
        ctx.db.execute("UPDATE listings SET status='rejected' WHERE id=?", (listing_id,))
        audit(ctx, actor, "listing_rejected", f"listing:{listing_id}", reason)
        notify(ctx, L["seller_id"], f"E'loningiz rad etildi: {reason}")


def cancel_listing(ctx, seller_id, listing_id):
    """Seller may cancel only before the first bid (rule: bids are binding on both sides)."""
    with tx(ctx):
        L = one(ctx, "SELECT * FROM listings WHERE id=? AND seller_id=?", (listing_id, seller_id))
        if not L or L["status"] not in ("pending_review", "active"):
            raise UfqError("not_found", "E'lon topilmadi.", 404)
        if one(ctx, "SELECT 1 x FROM bids WHERE listing_id=?", (listing_id,)):
            raise UfqError("has_bids", "Taklif tushgach e'lonni bekor qilib bo'lmaydi.")
        ctx.db.execute("UPDATE listings SET status='cancelled' WHERE id=?", (listing_id,))
        audit(ctx, f"user:{seller_id}", "listing_cancelled", f"listing:{listing_id}")


def list_listings(ctx, viewer_id, scope="region", q=None, limit=30, offset=0):
    """scope: region (own) | near (own + neighbours) | all (near + sellers who deliver)."""
    v = get_user(ctx, viewer_id)
    if not v["region"]:
        raise UfqError("no_region", "Avval viloyatingizni tanlang.")
    regions = {v["region"]} if scope == "region" else near(v["region"])
    ph = ",".join("?" * len(regions))
    sql = f"SELECT * FROM listings WHERE status='active' AND ends_at>? AND (region IN ({ph})"
    args = [ctx.now(), *regions]
    if scope == "all":
        sql += " OR delivery_mode='delivers'"
    sql += ")"
    if q:
        sql += " AND model LIKE ?"
        args.append(f"%{q}%")
    sql += " ORDER BY ends_at ASC LIMIT ? OFFSET ?"
    args += [limit, offset]
    return [public_listing(ctx, L, viewer_id) for L in many(ctx, sql, args)]


def get_listing(ctx, listing_id, viewer_id=None):
    L = one(ctx, "SELECT * FROM listings WHERE id=?", (listing_id,))
    if not L:
        raise UfqError("not_found", "E'lon topilmadi.", 404)
    return public_listing(ctx, L, viewer_id)


def place_bid(ctx, bidder_id, listing_id, amount: int) -> dict:
    # Pre-check that must persist its flag even though the bid is refused.
    pre = one(ctx, "SELECT l.seller_id, s.phone sp, b.phone bp FROM listings l "
                   "JOIN users s ON s.id=l.seller_id JOIN users b ON b.id=? WHERE l.id=?", (bidder_id, listing_id))
    if pre and (pre["seller_id"] == bidder_id or (pre["sp"] and pre["sp"] == pre["bp"])):
        with tx(ctx):
            ctx.db.execute("INSERT INTO risk_flags(listing_id,user_id,rule,severity,detail,created_at) VALUES(?,?,?,?,?,?)",
                           (listing_id, bidder_id, "self_bid_attempt", risk.HIGH, "Sotuvchi o'z auksioniga taklif berdi", ctx.now()))
        raise UfqError("own_listing", "O'z e'loningizga taklif bera olmaysiz.", 403)
    with tx(ctx):
        now, cfg = ctx.now(), ctx.cfg
        bidder = assert_can_trade(ctx, bidder_id, need_level=1)
        L = one(ctx, "SELECT * FROM listings WHERE id=?", (listing_id,))
        if not L or L["status"] != "active" or now >= L["ends_at"]:
            raise UfqError("not_active", "Auksion faol emas.", 404)
        if not can_reach(bidder["region"], L["region"], L["delivery_mode"]):
            raise UfqError("out_of_reach", "Bu e'lon faqat o'z viloyatida uchrashuv uchun, sizga mos emas.", 403)
        top = one(ctx, "SELECT * FROM bids WHERE listing_id=? ORDER BY amount DESC, id ASC LIMIT 1", (listing_id,))
        if top and top["bidder_id"] == bidder_id:
            raise UfqError("already_highest", "Siz allaqachon eng yuqori taklif berdingiz.")
        need = L["start_price"] if not top else L["current_price"] + min_step(cfg, L["current_price"])
        buy_now = L["buy_now_price"] is not None and amount >= L["buy_now_price"]
        if buy_now:
            amount = L["buy_now_price"]
        elif amount < need:
            raise UfqError("bid_too_low", f"Minimal taklif: {need} so'm.")
        ctx.db.execute("INSERT INTO bids(listing_id,bidder_id,amount,created_at) VALUES(?,?,?,?)",
                       (listing_id, bidder_id, amount, now))
        ends_at, ext = L["ends_at"], L["extensions"]
        if not buy_now and ends_at - now <= cfg.snipe_window_s and ext < cfg.max_extensions:
            ends_at, ext = max(ends_at, now + cfg.snipe_extend_s), ext + 1
        ctx.db.execute("UPDATE listings SET current_price=?, ends_at=?, extensions=? WHERE id=?",
                       (amount, ends_at, ext, listing_id))
        if top:
            notify(ctx, top["bidder_id"], f"Taklifingiz oshib ketdi: {L['model']} hozir {amount} so'm.")
        audit(ctx, f"user:{bidder_id}", "bid", f"listing:{listing_id}", str(amount))
        result = {"current_price": amount, "ends_at": ends_at, "extended": ext > L["extensions"], "won_now": False}
        if buy_now:
            close_listing(ctx, listing_id, force=True)
            result["won_now"] = True
        return result


def close_listing(ctx, listing_id, force=False):
    from .deals import create_deal
    with tx(ctx):
        L = one(ctx, "SELECT * FROM listings WHERE id=?", (listing_id,))
        if not L or L["status"] != "active" or (not force and ctx.now() < L["ends_at"]):
            return None
        top = one(ctx, "SELECT * FROM bids WHERE listing_id=? ORDER BY amount DESC, id ASC LIMIT 1", (listing_id,))
        if not top:
            ctx.db.execute("UPDATE listings SET status='expired' WHERE id=?", (listing_id,))
            notify(ctx, L["seller_id"], f"Auksion tugadi, taklif bo'lmadi: {L['model']}.")
            return None
        if L["reserve_price"] and top["amount"] < L["reserve_price"]:
            ctx.db.execute("UPDATE listings SET status='no_sale_reserve' WHERE id=?", (listing_id,))
            notify(ctx, L["seller_id"], f"Minimal narxga yetilmadi: {L['model']}.")
            notify(ctx, top["bidder_id"], f"Auksion yopildi, minimal narxga yetilmadi: {L['model']}.")
            return None
        ctx.db.execute("UPDATE listings SET status='sold' WHERE id=?", (listing_id,))
        return create_deal(ctx, L, top["bidder_id"], top["amount"])


def close_due_auctions(ctx) -> int:
    ids = [r["id"] for r in many(ctx, "SELECT id FROM listings WHERE status='active' AND ends_at<=?", (ctx.now(),))]
    n = 0
    for i in ids:
        if close_listing(ctx, i) is not None:
            n += 1
    return n
