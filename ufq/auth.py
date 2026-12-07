import hashlib
import hmac
import json
from urllib.parse import parse_qsl

from .errors import UfqError


def verify_init_data(init_data: str, bot_token: str, now: int, max_age: int = 86400) -> dict:
    """Validates Telegram Mini App initData (HMAC-SHA256 per Telegram's documented scheme)."""
    if not bot_token:
        raise UfqError("auth_config", "Bot tokeni sozlanmagan.", 500)
    if not isinstance(init_data, str) or not init_data or len(init_data) > 16_384:
        raise UfqError("bad_auth", "Kirish ma'lumoti noto'g'ri.", 401)
    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, max_num_fields=100)
    except ValueError:
        raise UfqError("bad_auth", "Kirish ma'lumoti noto'g'ri.", 401)
    if len(dict(pairs)) != len(pairs):
        raise UfqError("bad_auth", "Kirish ma'lumoti takroriy maydonlarga ega.", 401)
    parsed = dict(pairs)
    got = parsed.pop("hash", None)
    if not got:
        raise UfqError("bad_auth", "Kirish ma'lumoti noto'g'ri.", 401)
    check = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    calc = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc, got):
        raise UfqError("bad_auth", "Kirish ma'lumoti soxta yoki buzilgan.", 401)
    try:
        auth_date = int(parsed.get("auth_date", 0))
        user = json.loads(parsed["user"])
        user_id = int(user["id"])
    except (ValueError, TypeError, KeyError, json.JSONDecodeError):
        raise UfqError("bad_auth", "Kirish ma'lumoti to'liq emas.", 401)
    if auth_date > now + 30:
        raise UfqError("bad_auth", "Kirish vaqti noto'g'ri.", 401)
    if now - auth_date > max_age:
        raise UfqError("auth_expired", "Kirish muddati tugagan, ilovani qayta oching.", 401)
    if user_id <= 0:
        raise UfqError("bad_auth", "Telegram foydalanuvchisi noto'g'ri.", 401)
    return user


def make_token(secret: str, user_id: int, exp: int) -> str:
    msg = f"{user_id}.{exp}"
    return f"{msg}.{hmac.new(secret.encode(), msg.encode(), hashlib.sha256).hexdigest()}"


def read_token(secret: str, token: str, now: int) -> int:
    try:
        uid, exp, sig = token.split(".")
        good = hmac.new(secret.encode(), f"{uid}.{exp}".encode(), hashlib.sha256).hexdigest()
        if hmac.compare_digest(sig, good) and int(exp) > now:
            return int(uid)
    except Exception:
        pass
    raise UfqError("bad_token", "Sessiya yaroqsiz, qayta kiring.", 401)
