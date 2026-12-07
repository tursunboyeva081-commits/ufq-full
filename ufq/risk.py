"""Rule-based risk checks (no AI yet, per plan). Flags are stored; high severity blocks auto-publish."""
import statistics

from .db import many, one

HIGH, MEDIUM = "high", "medium"


def luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def valid_imei(imei: str) -> bool:
    return imei.isdigit() and len(imei) == 15 and luhn_ok(imei)


def check_listing(ctx, seller: dict, imei: str, model: str, storage_gb, start_price: int) -> list[tuple]:
    """Returns [(rule, severity, detail)]. IMEI blacklist / UzIMEI lookup is NOT wired yet."""
    flags = []
    if not valid_imei(imei):
        flags.append(("imei_invalid", HIGH, "IMEI 15 raqam va Luhn tekshiruvidan o'tmadi"))
    dup = one(ctx, "SELECT id FROM listings WHERE imei=? AND status IN ('pending_review','active')", (imei,))
    if dup:
        flags.append(("imei_duplicate_live", HIGH, f"IMEI faol e'londa: {dup['id']}"))
    sold_before = one(ctx, "SELECT COUNT(*) c FROM listings WHERE imei=? AND status='sold' AND seller_id!=?",
                      (imei, seller["id"]))
    if sold_before and sold_before["c"]:
        flags.append(("imei_resold_by_other", MEDIUM, "IMEI avval boshqa sotuvchi orqali sotilgan"))
    age_h = (ctx.now() - seller["created_at"]) / 3600
    if age_h < ctx.cfg.new_account_hours and start_price > ctx.cfg.new_account_price_limit:
        flags.append(("new_account_expensive", MEDIUM, "Yangi akkaunt qimmat e'lon qo'ydi"))
    prices = [r["final_price"] for r in many(ctx, """
        SELECT d.final_price FROM deals d JOIN listings l ON l.id=d.listing_id
        WHERE l.model=? AND IFNULL(l.storage_gb,0)=IFNULL(?,0) AND d.status='completed'
        ORDER BY d.id DESC LIMIT 10""", (model, storage_gb))]
    if len(prices) >= 3:
        med = statistics.median(prices)
        if start_price < 0.5 * med or start_price > 2 * med:
            flags.append(("price_anomaly", MEDIUM, f"Boshlang'ich narx medianadan ({int(med)}) juda farq qiladi"))
    return flags
