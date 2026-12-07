import pytest
from conftest import make_user, make_listing, GOOD_IMEI, EVID
from ufq import auction, deals, accounts as A, risk
from ufq.errors import UfqError
from ufq.db import one, many


def err(fn, *a, **k):
    with pytest.raises(UfqError) as e:
        fn(*a, **k)
    return e.value.code


def test_luhn():
    assert risk.valid_imei(GOOD_IMEI)
    assert not risk.valid_imei("490154203237519")
    assert not risk.valid_imei("12345")


def test_listing_rules(ctx):
    s = make_user(ctx, 1, "+998901111111")
    assert err(make_listing, ctx, s, imei="123456789012345") == "imei_invalid"
    assert err(make_listing, ctx, s, evidence=EVID[:2]) == "need_evidence"
    assert err(make_listing, ctx, s, evidence=[{"kind": "photo", "file_ref": "x"}] * 3) == "need_evidence"
    assert err(make_listing, ctx, s, reserve_price=1) == "bad_price"
    r = make_listing(ctx, s)
    assert r["status"] == "active"
    assert err(make_listing, ctx, s) == "imei_duplicate"


def test_level1_goes_to_review_then_admin_approves(ctx, clock):
    s = make_user(ctx, 1, "+998901111111", level=1)
    r = make_listing(ctx, s)
    assert r["status"] == "pending_review"
    clock.advance(500)
    auction.approve_listing(ctx, r["id"])
    L = one(ctx, "SELECT * FROM listings WHERE id=?", (r["id"],))
    assert L["status"] == "active" and L["ends_at"] == clock() + 3600


def test_bidding_rules_and_sniping(ctx, clock):
    s = make_user(ctx, 1, "+998901111111")
    b1 = make_user(ctx, 2, "+998902222222")
    b2 = make_user(ctx, 3, "+998903333333", region="surxondaryo")
    far = make_user(ctx, 4, "+998904444444", region="xorazm")
    lid = make_listing(ctx, s)["id"]
    assert err(auction.place_bid, ctx, s, lid, 4_000_000) == "own_listing"
    assert one(ctx, "SELECT COUNT(*) c FROM risk_flags WHERE rule='self_bid_attempt'")["c"] == 1
    assert err(auction.place_bid, ctx, b1, lid, 2_999_999) == "bid_too_low"
    assert err(auction.place_bid, ctx, far, lid, 3_100_000) == "out_of_reach"
    auction.place_bid(ctx, b1, lid, 3_000_000)
    assert err(auction.place_bid, ctx, b1, lid, 3_500_000) == "already_highest"
    assert err(auction.place_bid, ctx, b2, lid, 3_005_000) == "bid_too_low"  # step is 50k above 1M
    auction.place_bid(ctx, b2, lid, 3_050_000)
    assert "oshib ketdi" in one(ctx, "SELECT text FROM outbox WHERE user_id=? ORDER BY id DESC", (b1,))["text"]
    # sniping: bid in last minute extends
    clock.advance(3600 - 60)
    r = auction.place_bid(ctx, b1, lid, 3_100_000)
    assert r["extended"] and r["ends_at"] == clock() + ctx.cfg.snipe_extend_s
    # extensions are capped: keep sniping until the cap, then one more bid must not extend
    n = 0
    while one(ctx, "SELECT extensions e FROM listings WHERE id=?", (lid,))["e"] < ctx.cfg.max_extensions:
        who = b2 if n % 2 == 0 else b1
        clock.advance(ctx.cfg.snipe_extend_s - 10)
        auction.place_bid(ctx, who, lid, 3_200_000 + n * 50_000)
        n += 1
    end_before = one(ctx, "SELECT ends_at e FROM listings WHERE id=?", (lid,))["e"]
    clock.advance(ctx.cfg.snipe_extend_s - 10)
    r = auction.place_bid(ctx, b1 if n % 2 else b2, lid, 3_200_000 + n * 50_000)
    assert not r["extended"] and r["ends_at"] == end_before


def test_bids_are_immutable(ctx):
    s = make_user(ctx, 1, "+998901111111"); b = make_user(ctx, 2, "+998902222222")
    lid = make_listing(ctx, s)["id"]
    auction.place_bid(ctx, b, lid, 3_000_000)
    import sqlite3
    with pytest.raises(sqlite3.DatabaseError):
        ctx.db.execute("UPDATE bids SET amount=1")
    with pytest.raises(sqlite3.DatabaseError):
        ctx.db.execute("DELETE FROM bids")
    assert err(auction.cancel_listing, ctx, s, lid) == "has_bids"


def test_region_scopes(ctx):
    s = make_user(ctx, 1, "+998901111111", region="surxondaryo")
    s2 = make_user(ctx, 5, "+998905555555", region="xorazm")
    v = make_user(ctx, 2, "+998902222222", region="qashqadaryo")
    make_listing(ctx, s)                                   # neighbour, meet_only
    make_listing(ctx, s2, imei="356938035643809", delivery_mode="delivers")  # far, delivers
    assert auction.list_listings(ctx, v, "region") == []
    assert len(auction.list_listings(ctx, v, "near")) == 1
    assert len(auction.list_listings(ctx, v, "all")) == 2


def _won_deal(ctx, clock, fee_free=False):
    s = make_user(ctx, 1, "+998901111111"); b = make_user(ctx, 2, "+998902222222")
    lid = make_listing(ctx, s)["id"]
    auction.place_bid(ctx, b, lid, 3_000_000)
    clock.advance(3601)
    deals.tick(ctx)
    return s, b, one(ctx, "SELECT * FROM deals WHERE listing_id=?", (lid,)), lid


def test_full_happy_path_with_fee(ctx, clock):
    s, b, d, lid = _won_deal(ctx, clock)
    assert d["status"] == "winner_found" and d["fee_amount"] == 10000
    assert err(deals.get_contact, ctx, d["id"], s) == "locked"
    assert err(deals.request_fee_invoice, ctx, d["id"], b) == "forbidden"
    inv = deals.request_fee_invoice(ctx, d["id"], s)
    assert deals.request_fee_invoice(ctx, d["id"], s)["provider_ref"] == inv["provider_ref"]   # idempotent
    assert err(deals.confirm_payment, ctx, inv["provider_ref"], 5) == "amount_mismatch"
    deals.confirm_payment(ctx, inv["provider_ref"], 10000)
    deals.confirm_payment(ctx, inv["provider_ref"], 10000)                                        # replay is harmless
    assert deals.get_contact(ctx, d["id"], s)["phone"] == "+998902222222"
    assert deals.get_contact(ctx, d["id"], b)["phone"] == "+998901111111"
    deals.buyer_reply(ctx, d["id"], b)
    deals.complete(ctx, d["id"], s, rating=5)
    assert one(ctx, "SELECT status FROM deals WHERE id=?", (d["id"],))["status"] == "replied"
    deals.complete(ctx, d["id"], b, rating=4)
    assert one(ctx, "SELECT status FROM deals WHERE id=?", (d["id"],))["status"] == "completed"
    assert one(ctx, "SELECT trust_score t FROM users WHERE id=?", (s,))["t"] > 50


def test_seller_never_pays_deal_cancels(ctx, clock):
    s, b, d, lid = _won_deal(ctx, clock)
    clock.advance(ctx.cfg.fee_window_s + 1)
    assert deals.tick(ctx)["no_fee"] == 1
    assert one(ctx, "SELECT status FROM listings WHERE id=?", (lid,))["status"] == "unsold"
    inv_ref = None
    assert err(deals.request_fee_invoice, ctx, d["id"], s) == "bad_state"


def test_buyer_silent_refunds_fee_and_sanctions(ctx, clock):
    s, b, d, lid = _won_deal(ctx, clock)
    inv = deals.request_fee_invoice(ctx, d["id"], s)
    deals.confirm_payment(ctx, inv["provider_ref"], 10000)
    clock.advance(ctx.cfg.reply_window_s + 1)
    assert deals.tick(ctx)["no_reply"] == 1
    assert one(ctx, "SELECT status FROM deals WHERE id=?", (d["id"],))["status"] == "refunded_no_reply"
    assert one(ctx, "SELECT status FROM payments WHERE kind='refund'")["status"] == "pending"
    assert one(ctx, "SELECT action FROM enforcement_log WHERE user_id=?", (b,))["action"] == "warning"


def test_free_first_deals(ctx, clock):
    ctx.cfg.free_first_deals = 1
    s, b, d, lid = _won_deal(ctx, clock)
    assert d["fee_amount"] == 0 and d["status"] == "unlocked"
    assert deals.get_contact(ctx, d["id"], b)["phone"]


def test_reserve_not_met_and_buy_now(ctx, clock):
    s = make_user(ctx, 1, "+998901111111"); b = make_user(ctx, 2, "+998902222222")
    lid = make_listing(ctx, s, reserve_price=4_000_000, buy_now_price=5_000_000)["id"]
    auction.place_bid(ctx, b, lid, 3_000_000)
    clock.advance(3601); deals.tick(ctx)
    assert one(ctx, "SELECT status FROM listings WHERE id=?", (lid,))["status"] == "no_sale_reserve"
    lid2 = make_listing(ctx, s, imei="356938035643809", buy_now_price=5_000_000)["id"]
    r = auction.place_bid(ctx, b, lid2, 9_000_000)
    assert r["won_now"] and r["current_price"] == 5_000_000
    assert one(ctx, "SELECT final_price p FROM deals WHERE listing_id=?", (lid2,))["p"] == 5_000_000


def test_progressive_enforcement(ctx):
    u = make_user(ctx, 1, "+998901111111")
    assert A.apply_enforcement(ctx, u, "kichik xato") == "warning"
    assert A.apply_enforcement(ctx, u, "takror") == "temp_restriction"
    assert err(A.assert_can_trade, ctx, u) == "restricted"
    ctx.now_adv = None
    assert A.apply_enforcement(ctx, u, "yana") == "trade_limited"
    assert A.apply_enforcement(ctx, u, "firibgarlik", severe=True) == "blocked"
    w = make_user(ctx, 2, "+998902222222")
    assert A.apply_enforcement(ctx, w, "qasddan yolg'on", intentional=True) == "trade_limited"


def test_temp_restriction_expires(ctx, clock):
    u = make_user(ctx, 1, "+998901111111")
    A.apply_enforcement(ctx, u, "a"); A.apply_enforcement(ctx, u, "b")
    clock.advance(ctx.cfg.restriction_s + 1)
    # status was moved to trade_limited? no: second call = temp_restriction
    assert A.assert_can_trade(ctx, u)["status"] == "active"


def test_dispute_resolution_refunds_and_sanctions(ctx, clock):
    s, b, d, lid = _won_deal(ctx, clock)
    inv = deals.request_fee_invoice(ctx, d["id"], s)
    deals.confirm_payment(ctx, inv["provider_ref"], 10000)
    r = deals.report(ctx, d["id"], s, "off_platform_payment_offer", "tashqarida to'lashni so'radi",
                     [{"kind": "photo", "file_ref": "chat.png"}])
    deals.resolve_dispute(ctx, r["dispute_id"], "xaridor aybdor", refund_fee=False, enforce_user=b, reason="chetlab o'tish")
    assert one(ctx, "SELECT action FROM enforcement_log WHERE user_id=?", (b,))["action"] == "warning"
    assert one(ctx, "SELECT status FROM deals WHERE id=?", (d["id"],))["status"] == "resolved"
