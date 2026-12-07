import re

from .db import audit, many, notify, one, tx
from .errors import UfqError
from .geo import REGIONS

# Progressive enforcement ladder (spec section 6): warning -> temporary restriction
# -> trading limited -> block. Intentional lying jumps to at least 'trade_limited';
# serious/repeated fraud blocks.
LADDER = ["warning", "temp_restriction", "trade_limited", "blocked"]
STATUS_FOR = {"temp_restriction": "restricted", "trade_limited": "trade_limited", "blocked": "blocked"}
PHONE_RE = re.compile(r"^\+?998\d{9}$")


def normalize_phone(raw: str) -> str:
    p = re.sub(r"[\s\-()]", "", raw or "")
    if not PHONE_RE.match(p):
        raise UfqError("bad_phone", "Telefon raqami +998XXXXXXXXX ko'rinishida bo'lishi kerak.")
    return p if p.startswith("+") else "+" + p


def upsert_user(ctx, telegram_id: int, username: str | None = None) -> dict:
    with tx(ctx):
        u = one(ctx, "SELECT * FROM users WHERE telegram_id=?", (telegram_id,))
        if not u:
            ctx.db.execute("INSERT INTO users(telegram_id,tg_username,created_at) VALUES(?,?,?)",
                           (telegram_id, username, ctx.now()))
            u = one(ctx, "SELECT * FROM users WHERE telegram_id=?", (telegram_id,))
            audit(ctx, "system", "user_created", f"user:{u['id']}")
        elif username and username != u["tg_username"]:
            ctx.db.execute("UPDATE users SET tg_username=? WHERE id=?", (username, u["id"]))
            u["tg_username"] = username
        return u


def get_user(ctx, user_id: int) -> dict:
    u = one(ctx, "SELECT * FROM users WHERE id=?", (user_id,))
    if not u:
        raise UfqError("no_user", "Foydalanuvchi topilmadi.", 404)
    return u


def set_phone(ctx, user_id: int, phone: str):
    phone = normalize_phone(phone)
    with tx(ctx):
        dup = one(ctx, "SELECT id FROM users WHERE phone=? AND id!=?", (phone, user_id))
        if dup:
            raise UfqError("phone_taken", "Bu raqam boshqa akkauntga bog'langan.")
        ctx.db.execute("UPDATE users SET phone=?, level=MAX(level,1) WHERE id=?", (phone, user_id))
        recompute_trust(ctx, user_id)


def set_region(ctx, user_id: int, region: str):
    if region not in REGIONS:
        raise UfqError("bad_region", "Viloyat noto'g'ri.")
    with tx(ctx):
        ctx.db.execute("UPDATE users SET region=? WHERE id=?", (region, user_id))


def set_level(ctx, user_id: int, level: int, actor="admin"):
    if level not in (0, 1, 2):
        raise UfqError("bad_level", "Daraja 0, 1 yoki 2 bo'lishi kerak.")
    with tx(ctx):
        ctx.db.execute("UPDATE users SET level=? WHERE id=?", (level, user_id))
        audit(ctx, actor, "set_level", f"user:{user_id}", str(level))
        recompute_trust(ctx, user_id)


def refresh_status(ctx, u: dict) -> dict:
    """Lazily lift an expired temporary restriction."""
    if u["status"] == "restricted" and (u["restricted_until"] or 0) <= ctx.now():
        ctx.db.execute("UPDATE users SET status='active', restricted_until=NULL WHERE id=?", (u["id"],))
        u = {**u, "status": "active", "restricted_until": None}
    return u


def assert_can_trade(ctx, user_id: int, need_level=1, need_region=True) -> dict:
    u = refresh_status(ctx, get_user(ctx, user_id))
    if u["status"] == "blocked":
        raise UfqError("blocked", "Akkaunt bloklangan.", 403)
    if u["status"] == "trade_limited":
        raise UfqError("trade_limited", "Savdo huquqingiz cheklangan.", 403)
    if u["status"] == "restricted":
        raise UfqError("restricted", "Akkauntingiz vaqtincha cheklangan.", 403)
    if u["level"] < need_level:
        raise UfqError("verify_first", "Avval telefon raqamingizni tasdiqlang.", 403)
    if need_region and not u["region"]:
        raise UfqError("no_region", "Avval viloyatingizni tanlang.")
    return u


def apply_enforcement(ctx, user_id: int, reason: str, intentional=False, severe=False, actor="system") -> str:
    with tx(ctx):
        prior = one(ctx, "SELECT COUNT(*) c FROM enforcement_log WHERE user_id=?", (user_id,))["c"]
        step = min(prior, 2)
        if intentional:
            step = max(step, 2)
        if severe:
            step = 3
        action = LADDER[step]
        ctx.db.execute("INSERT INTO enforcement_log(user_id,action,reason,intentional,actor,created_at) VALUES(?,?,?,?,?,?)",
                       (user_id, action, reason, int(intentional), actor, ctx.now()))
        if action in STATUS_FOR:
            until = ctx.now() + ctx.cfg.restriction_s if action == "temp_restriction" else None
            ctx.db.execute("UPDATE users SET status=?, restricted_until=? WHERE id=?",
                           (STATUS_FOR[action], until, user_id))
        notify(ctx, user_id, {
            "warning": f"Ogohlantirish: {reason}",
            "temp_restriction": f"Akkauntingiz vaqtincha cheklandi: {reason}",
            "trade_limited": f"Savdo huquqingiz cheklandi: {reason}",
            "blocked": f"Akkauntingiz bloklandi: {reason}",
        }[action])
        audit(ctx, actor, f"enforce:{action}", f"user:{user_id}", reason)
        recompute_trust(ctx, user_id)
        return action


def recompute_trust(ctx, user_id: int) -> int:
    """Placeholder formula (0..100). Weights are guesses to be calibrated on real deals."""
    u = one(ctx, "SELECT level FROM users WHERE id=?", (user_id,))
    done = one(ctx, "SELECT COUNT(*) c FROM deals WHERE status='completed' AND (seller_id=? OR buyer_id=?)",
               (user_id, user_id))["c"]
    bad = one(ctx, "SELECT COUNT(*) c FROM enforcement_log WHERE user_id=?", (user_id,))["c"]
    score = {0: 10, 1: 30, 2: 50}[u["level"]] + min(done * 4, 30) - bad * 8
    score = max(0, min(100, score))
    ctx.db.execute("UPDATE users SET trust_score=? WHERE id=?", (score, user_id))
    return score


def public_profile(u: dict) -> dict:
    return {"id": u["id"], "level": u["level"], "trust_score": u["trust_score"], "region": u["region"]}


def list_users(ctx, limit=50):
    return many(ctx, "SELECT id,telegram_id,tg_username,level,trust_score,status,region FROM users ORDER BY id DESC LIMIT ?", (limit,))
