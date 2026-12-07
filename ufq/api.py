import asyncio
import hmac
import logging
import os
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from . import accounts, auction, auth, bot, deals
from .config import Settings
from .db import Context, connect, many, one
from .errors import UfqError
from .geo import REGIONS

TOKEN_TTL = 7 * 86400


class EvidenceIn(BaseModel):
    kind: str = Field(min_length=1, max_length=32)
    file_ref: str = Field(min_length=1, max_length=2048)


class ListingIn(BaseModel):
    model: str = Field(min_length=1, max_length=120)
    storage_gb: int | None = Field(default=None, ge=1, le=4096)
    imei: str = Field(min_length=15, max_length=15, pattern=r"^\d{15}$")
    condition_text: str = Field(min_length=1, max_length=3000)
    start_price: int = Field(gt=0, le=10**12)
    duration_s: int = Field(gt=0, le=604800)
    evidence: list[EvidenceIn] = Field(min_length=1, max_length=12)
    region: str | None = None
    delivery_mode: str = "meet_only"
    reserve_price: int | None = None
    buy_now_price: int | None = None


class BidIn(BaseModel):
    amount: int = Field(gt=0, le=10**12)


class AuthIn(BaseModel):
    init_data: str


class PhoneIn(BaseModel):
    phone: str


class RegionIn(BaseModel):
    region: str


class CompleteIn(BaseModel):
    rating: int | None = None


class CancelIn(BaseModel):
    reason: str = "bekor qilindi"


class ReportIn(BaseModel):
    kind: str
    text: str = ""
    evidence: list[EvidenceIn] = Field(default_factory=list)


class PayConfirmIn(BaseModel):
    provider_ref: str
    amount: int


class ResolveIn(BaseModel):
    decision: str
    refund_fee: bool = False
    enforce_user: int | None = None
    reason: str = ""
    intentional: bool = False
    severe: bool = False


class EnforceIn(BaseModel):
    user_id: int
    reason: str
    intentional: bool = False
    severe: bool = False


class LevelIn(BaseModel):
    level: int


class RejectIn(BaseModel):
    reason: str


def create_app(ctx: Context | None = None, run_scheduler: bool = False, run_bot: bool = False) -> FastAPI:
    ctx = ctx or connect(Settings())
    cfg = ctx.cfg

    @asynccontextmanager
    async def lifespan(app):
        tasks = []
        if run_scheduler:
            async def loop():
                while True:
                    try:
                        await asyncio.to_thread(deals.tick, ctx)
                    except Exception:
                        logging.exception("tick failed")
                    await asyncio.sleep(cfg.tick_s)
            tasks.append(asyncio.create_task(loop()))
        if run_bot and cfg.bot_token:
            async def bot_loop():
                while True:
                    try:
                        await bot.run(ctx)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logging.exception("bot crashed, restarting in 10s")
                        await asyncio.sleep(10)
            tasks.append(asyncio.create_task(bot_loop()))
        yield
        for t in tasks:
            t.cancel()

    app = FastAPI(title="UFQ", lifespan=lifespan,
                  docs_url="/docs" if cfg.dev_mode else None,
                  redoc_url=None, openapi_url="/openapi.json" if cfg.dev_mode else None)
    app.state.ctx = ctx

    @app.exception_handler(UfqError)
    async def _err(_: Request, e: UfqError):
        return JSONResponse({"code": e.code, "message": e.message}, status_code=e.status)

    def me(authorization: str = Header(default=""), x_dev_telegram_id: str | None = Header(default=None)) -> int:
        if cfg.dev_mode and x_dev_telegram_id:       # local testing only; never enable in production
            return accounts.upsert_user(ctx, int(x_dev_telegram_id))["id"]
        if not authorization.startswith("Bearer "):
            raise UfqError("no_auth", "Kirish talab qilinadi.", 401)
        uid = auth.read_token(cfg.secret, authorization[7:], ctx.now())
        accounts.get_user(ctx, uid)
        return uid

    def admin(x_admin_key: str = Header(default="")):
        if not cfg.admin_key or not hmac.compare_digest(x_admin_key, cfg.admin_key):
            raise UfqError("forbidden", "Admin kaliti noto'g'ri.", 403)
        return "admin"

    @app.get("/health")
    def health():
        one(ctx, "SELECT 1 x")
        return {"ok": True, "time": ctx.now(), "dev_mode": cfg.dev_mode, "bot_configured": bool(cfg.bot_token)}

    @app.get("/", response_class=HTMLResponse)
    def home():
        page = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "index.html")
        if os.path.isfile(page):
            return FileResponse(page)
        return ("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                "<title>UFQ</title><body style='font-family:system-ui;padding:2rem'><h2>UFQ ishlayapti</h2>"
                "<p>Server javob beryapti.</p>")

    # ---------- public / user ----------
    @app.get("/regions")
    def regions():
        return REGIONS

    @app.post("/auth")
    def login(body: AuthIn):
        tg = auth.verify_init_data(body.init_data, cfg.bot_token, ctx.now())
        u = accounts.upsert_user(ctx, tg["id"], tg.get("username"))
        return {"token": auth.make_token(cfg.secret, u["id"], ctx.now() + TOKEN_TTL), "user": accounts.public_profile(u)}

    @app.get("/me")
    def profile(uid: int = Depends(me)):
        u = accounts.get_user(ctx, uid)
        return {**accounts.public_profile(u), "status": u["status"], "phone_verified": bool(u["phone"])}

    @app.post("/me/region")
    def set_region(body: RegionIn, uid: int = Depends(me)):
        accounts.set_region(ctx, uid, body.region)
        return {"ok": True}

    @app.post("/me/phone")
    def set_phone(body: PhoneIn, uid: int = Depends(me)):
        # NOTE: in production the phone must come from Telegram's contact share (see bot.py), not free text.
        if not cfg.dev_mode:
            raise UfqError("use_bot", "Raqamni botdagi 'Kontaktni ulashish' tugmasi orqali tasdiqlang.", 403)
        accounts.set_phone(ctx, uid, body.phone)
        return {"ok": True}

    @app.get("/listings")
    def listings(scope: str = "region", q: str | None = None, limit: int = 30, offset: int = 0, uid: int = Depends(me)):
        if scope not in ("region", "near", "all"):
            raise UfqError("bad_scope", "scope: region | near | all")
        return auction.list_listings(ctx, uid, scope, q, max(1, min(limit, 100)), max(0, offset))

    @app.get("/listings/{lid}")
    def listing(lid: int, uid: int = Depends(me)):
        return auction.get_listing(ctx, lid, uid)

    @app.post("/listings")
    def new_listing(body: ListingIn, uid: int = Depends(me)):
        d = body.model_dump()
        return auction.create_listing(ctx, uid, **d)

    @app.delete("/listings/{lid}")
    def drop_listing(lid: int, uid: int = Depends(me)):
        auction.cancel_listing(ctx, uid, lid)
        return {"ok": True}

    @app.post("/listings/{lid}/bids")
    def bid(lid: int, body: BidIn, uid: int = Depends(me)):
        return auction.place_bid(ctx, uid, lid, body.amount)

    @app.get("/deals")
    def my_deals(uid: int = Depends(me)):
        return deals.my_deals(ctx, uid)

    @app.post("/deals/{did}/invoice")
    def invoice(did: int, uid: int = Depends(me)):
        return deals.request_fee_invoice(ctx, did, uid)

    @app.get("/deals/{did}/contact")
    def contact(did: int, uid: int = Depends(me)):
        return deals.get_contact(ctx, did, uid)

    @app.post("/deals/{did}/reply")
    def reply(did: int, uid: int = Depends(me)):
        deals.buyer_reply(ctx, did, uid)
        return {"ok": True}

    @app.post("/deals/{did}/complete")
    def complete(did: int, body: CompleteIn, uid: int = Depends(me)):
        return deals.public_deal(deals.complete(ctx, did, uid, body.rating), uid)

    @app.post("/deals/{did}/cancel")
    def cancel(did: int, body: CancelIn, uid: int = Depends(me)):
        deals.cancel(ctx, did, uid, body.reason)
        return {"ok": True}

    @app.post("/deals/{did}/report")
    def report(did: int, body: ReportIn, uid: int = Depends(me)):
        return deals.report(ctx, did, uid, body.kind, body.text, [e.model_dump() for e in body.evidence])

    # ---------- admin (header X-Admin-Key) ----------
    @app.get("/admin/pending")
    def pending(_: str = Depends(admin)):
        rows = many(ctx, "SELECT * FROM listings WHERE status='pending_review' ORDER BY id")
        for r in rows:
            r["flags"] = many(ctx, "SELECT rule,severity,detail FROM risk_flags WHERE listing_id=?", (r["id"],))
            r["evidence"] = many(ctx, "SELECT kind,file_ref FROM evidence WHERE listing_id=?", (r["id"],))
        return rows

    @app.post("/admin/listings/{lid}/approve")
    def approve(lid: int, a: str = Depends(admin)):
        auction.approve_listing(ctx, lid, a)
        return {"ok": True}

    @app.post("/admin/listings/{lid}/reject")
    def reject(lid: int, body: RejectIn, a: str = Depends(admin)):
        auction.reject_listing(ctx, lid, body.reason, a)
        return {"ok": True}

    @app.post("/admin/payments/confirm")
    def confirm(body: PayConfirmIn, a: str = Depends(admin)):
        return deals.public_deal(deals.confirm_payment(ctx, body.provider_ref, body.amount, a), 0)

    @app.get("/admin/disputes")
    def disputes(_: str = Depends(admin)):
        rows = many(ctx, "SELECT * FROM disputes WHERE status='open' ORDER BY id")
        for r in rows:
            d = one(ctx, "SELECT * FROM deals WHERE id=?", (r["deal_id"],))
            r["listing"] = one(ctx, "SELECT * FROM listings WHERE id=?", (d["listing_id"],))
            r["listing_evidence"] = many(ctx, "SELECT kind,file_ref,created_at FROM evidence WHERE listing_id=?", (d["listing_id"],))
            r["dispute_evidence"] = many(ctx, "SELECT uploader_id,kind,file_ref,created_at FROM evidence WHERE dispute_id=?", (r["id"],))
        return rows

    @app.post("/admin/disputes/{did}/resolve")
    def resolve(did: int, body: ResolveIn, a: str = Depends(admin)):
        deals.resolve_dispute(ctx, did, body.decision, body.refund_fee, body.enforce_user, body.reason,
                              body.intentional, body.severe, a)
        return {"ok": True}

    @app.get("/admin/refunds")
    def refunds(_: str = Depends(admin)):
        return many(ctx, "SELECT * FROM payments WHERE kind='refund' AND status='pending'")

    @app.post("/admin/users/{uid}/level")
    def level(uid: int, body: LevelIn, a: str = Depends(admin)):
        accounts.set_level(ctx, uid, body.level, a)
        return {"ok": True}

    @app.post("/admin/enforce")
    def enforce(body: EnforceIn, a: str = Depends(admin)):
        return {"action": accounts.apply_enforcement(ctx, body.user_id, body.reason, body.intentional, body.severe, a)}

    @app.get("/admin/users")
    def users(_: str = Depends(admin)):
        return accounts.list_users(ctx)

    @app.post("/admin/tick")
    def tick(_: str = Depends(admin)):
        return deals.tick(ctx)

    return app


def app_factory() -> FastAPI:
    return create_app(run_scheduler=True, run_bot=os.getenv("UFQ_RUN_BOT", "1") == "1")
