# UFQ: o'rnatish qo'llanmasi

Tartib: **A (kompyuterda sinash)** -> **B (telefondan sinash, Cloudflare Tunnel)** -> **C yoki D (doimiy server)**.
Hozircha Mini App ekranlari yo'q (4-qadam): server ishlaydi, `/health` javob beradi, bot raqamni tasdiqlaydi.

Nima sinalgan: A (Linux'da toza nusxada: o'rnatish, 20 test, doctor, server, zaxira).
Nima sinalmagan: Windows skripti, Docker, systemd, Cloudflare Tunnel va Telegram'ning haqiqiy serveri.
Birinchi ishga tushirishda xato chiqsa, xato matnini yuboring.

---
## Cloudflare (dash.cloudflare.com) haqida bir gap
Cloudflare paneli **backendni ishga tushirmaydi**. Backend sizning kompyuteringizda yoki serveringizda ishlaydi.
Cloudflare esa unga **HTTPS manzil** beradi (Tunnel) va domenni boshqaradi. Cloudflare Workers/Pages bu Python backend uchun mos emas.

---
## A. Kompyuterda o'rnatish (10 daqiqa)

**Windows:** 1) https://www.python.org/downloads/ dan Python 3.10+ o'rnating, o'rnatishda **"Add Python to PATH"** ni belgilang.
2) Arxivni oching, papka ichida `setup.bat` ni ikki marta bosing.

**Linux / macOS:** `unzip ufq-backend.zip && cd ufq && ./setup.sh`

Skript o'zi: muhit yaratadi, kutubxonalarni o'rnatadi, `.env` yaratadi (maxfiy kalitlar avtomatik), testlarni va tekshiruvni ishga tushiradi.
Oxirida "0 xato" chiqishi kerak. "Eslatma" lar bot tokeni va manzil hali yo'qligini bildiradi, bu normal.

**Ishga tushirish:**
- Windows: `venv\Scripts\activate.bat` keyin `python run.py`
- Linux/macOS: `. venv/bin/activate && python run.py`

Brauzerda http://localhost:8000/health oching: `"ok": true` chiqsa, server ishlayapti.
Bitta buyruq API'ni, auksionni yopuvchi fon vazifani va botni (token bo'lsa) birga ishga tushiradi.

---
## B. Telefondan sinash: bot + Cloudflare Tunnel

**1. Bot yaratish.** Telegramda @BotFather -> `/newbot` -> nom va username bering -> **token** oling.

**2. Tunnel (vaqtinchalik manzil, akkaunt shart emas).**
- `cloudflared` o'rnating: Windows'da `winget install --id Cloudflare.cloudflared` (bo'lmasa Cloudflare saytidan yuklang), macOS: `brew install cloudflared`.
- Serveringiz ishlab turganda yangi oynada: `cloudflared tunnel --url http://localhost:8000`
- U `https://xxxx.trycloudflare.com` manzil beradi. Har safar ishga tushirganda manzil o'zgaradi.

**3. `.env` ni to'ldiring** (oddiy matn muharriri bilan):
```
UFQ_BOT_TOKEN=<BotFather tokeni>
UFQ_WEBAPP_URL=https://xxxx.trycloudflare.com
```
**4.** `python doctor.py` ("0 xato" bo'lishi kerak), keyin `python run.py` ni qayta ishga tushiring.
**5.** Telegramda botingizga `/start` yozing -> "Raqamni ulashish" tugmasi chiqadi -> bosing.

---
## C. Doimiy server (Ubuntu VPS)

```bash
sudo adduser --system --group --home /opt/ufq ufq
unzip ufq-backend.zip -d /tmp && sudo cp -r /tmp/ufq/. /opt/ufq/ && sudo chown -R ufq:ufq /opt/ufq
cd /opt/ufq && sudo -u ufq ./setup.sh
sudo -u ufq nano .env                     # token va manzilni yozing
sudo cp deploy/ufq.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now ufq
sudo systemctl status ufq                 # "active (running)" bo'lishi kerak
journalctl -u ufq -f                      # jonli log
```
**HTTPS (Telegram talabi): ikki yo'ldan biri**
1. *Cloudflare Tunnel (domen va ochiq port shart emas).* `dash.cloudflare.com` -> Zero Trust -> Networks -> Tunnels -> yangi tunnel yarating -> serverda ko'rsatilgan buyruqni ishga tushiring -> "Public hostname" qo'shing, xizmat: `http://localhost:8000`. (Panel bo'limlari nomi o'zgargan bo'lishi mumkin.)
2. *Caddy.* Domenning A-yozuvini server IP'siga qarating, `deploy/Caddyfile` dagi domenni almashtiring, Caddy'ni o'rnating. Sertifikatni u o'zi oladi.
Keyin `.env` dagi `UFQ_WEBAPP_URL` ni shu manzilga o'zgartirib, `sudo systemctl restart ufq`.

## D. Render (bepul sinov serveri)

Arxiv ichidagi `ufq/` papkasining **ichidagi barcha fayllarni** GitHub repository ildiziga joylang. `render.yaml` ham repository ildizida turishi kerak.

1. Render akkauntida **New + -> Blueprint** ni tanlang va GitHub repository'ni ulang.
2. Render `render.yaml` ni o'qib `ufq-backend` Web Service yaratadi.
3. Environment bo'limida `UFQ_BOT_TOKEN` va `UFQ_WEBAPP_URL` ni kiriting. `UFQ_SECRET` va `UFQ_ADMIN_KEY` avtomatik yaratiladi; ularni hech kimga bermang.
4. Deploy tugagach `https://<render-xizmati>.onrender.com/health` manzilini oching. `{"ok":true}` chiqishi kerak.
5. Telegram bot uchun `UFQ_WEBAPP_URL` qiymatini aynan shu HTTPS manziliga (Mini App sahifasi tayyor bo'lgach) o'rnating.

**Render Free muhim cheklovi:** `render.yaml` bazani `/tmp/ufq.db` da saqlaydi. Free xizmat fayl tizimi doimiy emas; qayta ishga tushish yoki deploy paytida SQLite ma'lumotlari yo'qolishi mumkin. Har 5 daqiqalik tashqi so'rov xizmatni doim uyg'oq saqlashiga kafolat yo'q va bu ma'lumotlar yo'qolish muammosini hal qilmaydi. Haqiqiy foydalanuvchilar va savdo yozuvlari uchun doimiy diskli pullik server yoki doimiy PostgreSQL migratsiyasi zarur. Hozircha faqat test ma'lumotlari bilan foydalaning.

`render.yaml` da `healthCheckPath: /health`, `startCommand: python run.py` va Render bergan `PORT` avtomatik ishlatiladi. Bitta Web Service/instance qoldiring: scheduler va Telegram polling bir jarayon bo'lishi kerak.

---
## D. Docker (variant)
`.env` tayyor bo'lgach: `docker compose up -d --build`. Tunnel bilan: `.env` ga `CLOUDFLARE_TUNNEL_TOKEN=...` qo'shing va `docker compose --profile tunnel up -d`.

---
## Zaxira va yangilash
- Zaxira: `python -m ufq.backup backups 14` (oxirgi 14 ta nusxa qoladi, server ishlab turganda ham xavfsiz).
  Har kuni avtomatik: `crontab -e` -> `0 3 * * * cd /opt/ufq && venv/bin/python -m ufq.backup`
- Yangilash: yangi arxivni ustiga oching (`.env` va `ufq.db` ga tegmang), `venv/bin/pip install -r requirements.txt`, `sudo systemctl restart ufq`.

## Xavfsizlik qoidalari (majburiy)
1. `.env` ni hech kimga yubormang, hujjat va suhbatga tashlamang (ichida bot tokeni va admin kaliti bor).
2. Productionda `UFQ_DEV=0`. Tekshiruvchi dastur buni ogohlantiradi.
3. Serverni **bitta jarayon** bilan ishga tushiring (`run.py` shunday qiladi), aks holda auksion vazifalari ikki marta ishlaydi.
4. Token oshkor bo'lsa: BotFather -> `/revoke`, keyin `.env` ni yangilang.

## Muammolar
| Belgi | Sabab va yechim |
|---|---|
| `python` topilmadi | Python o'rnatilmagan yoki PATH'ga qo'shilmagan: o'rnatishni qayta bajaring |
| doctor: "UFQ_SECRET bo'sh" | `.env` yo'q: `setup` ni qayta ishga tushiring (mavjud `.env` ni o'chirmaydi) |
| `Address already in use` | 8000-port band: boshqa nusxa ishlayapti yoki `UFQ_PORT=8001` qo'ying |
| Bot javob bermayapti | `python doctor.py` tokenni tekshiradi; `journalctl -u ufq` da "bot crashed" qidiring |
| "UFQ'ni ochish" tugmasi ochilmayapti | `UFQ_WEBAPP_URL` https emas yoki tunnel o'chib qolgan |
| Raqam tasdiqlanmayapti | Faqat o'zingizning kontaktingizni ulashing (boshqaning raqami rad etiladi) |
