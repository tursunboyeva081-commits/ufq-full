"""All tunable values live here. Nothing business-critical is hard-coded elsewhere."""
import os
from dataclasses import dataclass, field


def load_dotenv(path=".env"):
    """Tiny .env reader (no extra dependency). Real environment variables win over the file."""
    if os.getenv("UFQ_NO_DOTENV") == "1" or not os.path.exists(path):
        return
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_dotenv()


def _env(name, default, cast=str):
    return field(default_factory=lambda: cast(os.getenv(name, str(default))))


@dataclass
class Settings:
    db_path: str = _env("UFQ_DB", "ufq.db")
    bot_token: str = _env("UFQ_BOT_TOKEN", "")
    webapp_url: str = _env("UFQ_WEBAPP_URL", "")
    admin_key: str = _env("UFQ_ADMIN_KEY", "")          # empty -> admin API disabled
    secret: str = _env("UFQ_SECRET", "")                # signs session tokens
    dev_mode: bool = _env("UFQ_DEV", 0, lambda v: v == "1")

    # Contact-unlock fee (seller pays after winner is found). 0 = free.
    unlock_fee_uzs: int = _env("UFQ_UNLOCK_FEE", 10000, int)   # placeholder, set after interviews
    free_first_deals: int = _env("UFQ_FREE_FIRST_DEALS", 0, int)  # first N unlocks per seller are free
    fee_window_s: int = _env("UFQ_FEE_WINDOW_S", 48 * 3600, int)   # seller must pay within
    reply_window_s: int = _env("UFQ_REPLY_WINDOW_S", 24 * 3600, int)  # buyer must reply within

    # Auction rules
    min_auction_s: int = _env("UFQ_MIN_AUCTION_S", 3600, int)
    max_auction_s: int = _env("UFQ_MAX_AUCTION_S", 7 * 86400, int)
    snipe_window_s: int = _env("UFQ_SNIPE_WINDOW_S", 300, int)
    snipe_extend_s: int = _env("UFQ_SNIPE_EXTEND_S", 300, int)
    max_extensions: int = _env("UFQ_MAX_EXTENSIONS", 12, int)
    step_tiers: tuple = ((1_000_000, 10_000), (5_000_000, 50_000), (None, 100_000))

    # Listing evidence / risk
    min_evidence: int = _env("UFQ_MIN_EVIDENCE", 3, int)
    new_account_hours: int = _env("UFQ_NEW_ACCOUNT_H", 24, int)
    new_account_price_limit: int = _env("UFQ_NEW_ACCOUNT_LIMIT", 8_000_000, int)
    auto_approve_level: int = _env("UFQ_AUTO_APPROVE_LEVEL", 2, int)

    # Progressive enforcement
    restriction_s: int = _env("UFQ_RESTRICTION_S", 7 * 86400, int)

    tick_s: int = _env("UFQ_TICK_S", 30, int)
