"""Creates .env with fresh random secrets. Never overwrites an existing .env."""
import os
import re
import secrets
import sys

if os.path.exists(".env"):
    print(".env allaqachon bor, tegmadim.")
    sys.exit(0)
text = open(".env.example", encoding="utf-8").read()


def put(key, value):
    global text
    text = re.sub(rf"^{key}=.*$", f"{key}={value}", text, flags=re.M)


put("UFQ_SECRET", secrets.token_hex(32))
put("UFQ_ADMIN_KEY", secrets.token_hex(32))
if sys.stdin.isatty():
    tok = input("BotFather tokeni (hozir yo'q bo'lsa Enter): ").strip()
    url = input("Mini App HTTPS manzili (hozir yo'q bo'lsa Enter): ").strip()
    if tok:
        put("UFQ_BOT_TOKEN", tok)
    if url:
        put("UFQ_WEBAPP_URL", url)
open(".env", "w", encoding="utf-8").write(text)
try:
    os.chmod(".env", 0o600)
except OSError:
    pass
print(".env yaratildi (maxfiy kalitlar avtomatik yaratildi).")
