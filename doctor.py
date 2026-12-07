"""Pre-flight check: python doctor.py   (exit code 1 if something blocks launch)"""
import os
import re
import sys

bad = warn = 0


def ok(m): print(f"  OK       {m}")
def no(m):
    global bad; bad += 1; print(f"  XATO     {m}")
def wa(m):
    global warn; warn += 1; print(f"  ESLATMA  {m}")


print("UFQ tekshiruvi")
if sys.version_info >= (3, 10): ok(f"Python {sys.version.split()[0]}")
else: no(f"Python 3.10+ kerak, sizda {sys.version.split()[0]}")
for mod in ("fastapi", "uvicorn", "httpx"):
    try: __import__(mod); ok(f"{mod} o'rnatilgan")
    except ImportError: no(f"{mod} yo'q: pip install -r requirements.txt")
if not os.path.exists(".env"):
    no(".env yo'q: setup skriptini ishga tushiring")
    sys.exit(1)
from ufq.config import Settings  # noqa: E402
cfg = Settings()
for name, v in (("UFQ_SECRET", cfg.secret), ("UFQ_ADMIN_KEY", cfg.admin_key)):
    ok(f"{name} sozlangan") if len(v) >= 32 else no(f"{name} bo'sh yoki qisqa (kamida 32 belgi)")
if cfg.secret and cfg.secret == cfg.admin_key: no("UFQ_SECRET va UFQ_ADMIN_KEY bir xil bo'lmasligi kerak")
if cfg.dev_mode: wa("UFQ_DEV=1: faqat sinov uchun! Productionda 0 bo'lishi shart")
else: ok("UFQ_DEV=0")
if not cfg.bot_token: wa("UFQ_BOT_TOKEN yo'q: bot ishlamaydi (API ishlaydi)")
elif not re.match(r"^\d+:[\w-]{30,}$", cfg.bot_token): no("UFQ_BOT_TOKEN ko'rinishi noto'g'ri")
else:
    try:
        import httpx
        r = httpx.get(f"https://api.telegram.org/bot{cfg.bot_token}/getMe", timeout=8)
        if r.status_code == 200: ok(f"Bot tokeni to'g'ri: @{r.json()['result']['username']}")
        else: no("Telegram bu tokenni qabul qilmadi (BotFather'dan qayta oling)")
    except Exception as e: wa(f"Telegramga ulanib bo'lmadi ({type(e).__name__}); internetni tekshiring")
if not cfg.webapp_url: wa("UFQ_WEBAPP_URL bo'sh: 'UFQ'ni ochish' tugmasi ishlamaydi")
elif not cfg.webapp_url.startswith("https://"): no("UFQ_WEBAPP_URL https:// bilan boshlanishi shart (Telegram talabi)")
else: ok("UFQ_WEBAPP_URL https")
try:
    from ufq.db import connect, one
    c = connect(cfg); one(c, "SELECT 1 x"); ok(f"Baza ochiladi: {cfg.db_path}")
except Exception as e: no(f"Baza ochilmadi: {e}")
if cfg.unlock_fee_uzs < 0: no("UFQ_UNLOCK_FEE manfiy bo'lmasligi kerak")
print(f"\nNatija: {bad} xato, {warn} eslatma")
sys.exit(1 if bad else 0)
