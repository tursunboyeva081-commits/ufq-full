# UFQ backend (3-qadam): auksion, savdo holatlari, xizmat haqi, xavf qoidalari, API, bot

## Ishga tushirish (to'liq qo'llanma: INSTALL.md)
    pip install -r requirements.txt
    export UFQ_BOT_TOKEN=...  UFQ_SECRET=<uzun tasodifiy qator>  UFQ_ADMIN_KEY=<uzun tasodifiy qator>
    export UFQ_WEBAPP_URL=https://<mini-app-manzili>
    python run.py          # API + fon vazifa + bot, bitta jarayon (yoki ./setup.sh / setup.bat bilan avtomatik)
    pytest                                                 # testlar

Mahalliy sinov uchun `UFQ_DEV=1` va `X-Dev-Telegram-Id: <son>` sarlavhasi. Productionda HECH QACHON yoqmang.

## Sozlamalar (ufq/config.py, hammasi UFQ_* muhit o'zgaruvchisi)
Xizmat haqi `UFQ_UNLOCK_FEE` (0 = bepul), birinchi N ta bepul `UFQ_FREE_FIRST_DEALS`, to'lov muddati,
javob muddati, anti-sniping oynasi, qadam jadvali, minimal dalil soni, cheklov muddati. Qiymatlarni
suhbatlardan keyin kodni o'zgartirmasdan almashtirasiz.

## Render sinov deployi

GitHub repository ildizida `render.yaml` bo'lsa, Render Blueprint orqali bepul Web Service yaratiladi. `run.py` Render `PORT` qiymatini va `0.0.0.0` hostini avtomatik ishlatadi. Free konfiguratsiyada SQLite `/tmp/ufq.db` da: bu doimiy saqlash emas, qayta ishga tushish/deployda ma'lumotlar yo'qolishi mumkin. Batafsil: `INSTALL.md`.

## Nima TAYYOR va testdan o'tgan
- Auksion: binding bid (o'zgartirib/o'chirib bo'lmaydi, baza darajasida), minimal qadam, anti-sniping (chegaralangan),
  minimal narx, "hoziroq sotib olish", sotuvchi o'ziga taklif bera olmaydi, taklifdan keyin bekor qilib bo'lmaydi.
- Viloyat ko'lami: region / near / all, va e'londagi "faqat uchrashuv" yoki "yetkazaman" qoidasi.
- Savdo holatlari: winner_found -> unlocked -> replied -> completed; muddat o'tsa avtomatik bekor/qaytarish.
- Xizmat haqi: sotuvchi to'laydi, aloqa faqat to'lovdan keyin ochiladi; xaridor jim bo'lsa haq qaytarishga navbatga qo'yiladi.
- Xavf qoidalari: IMEI formati (Luhn), takroriy faol IMEI, yangi akkaunt+qimmat, narx anomaliyasi, o'ziga taklif urinishi.
- Bosqichli choralar: ogohlantirish -> vaqtincha cheklov -> savdo cheklovi -> blok (qasddan/jiddiy bo'lsa sakraydi).
- Dalillar, takliflar, audit log faqat qo'shiladi (UPDATE/DELETE trigger bilan to'silgan).
- Telegram initData tekshiruvi, imzolangan sessiya, admin kaliti, Telegram kontakt orqali telefon tasdig'i.

## Nima TAYYOR EMAS (yolg'on va'da bermaslik uchun)
1. **To'lov provayderi (Payme/Click/Uzum) ulanmagan.** Hozir `/admin/payments/confirm` qo'lda tasdiqlaydi.
   Haqiqiy webhook adapteri (imzo tekshiruvi bilan) provayder hujjatiga qarab yoziladi. Qaytarishlar ham qo'lda (`/admin/refunds`).
2. **UzIMEI tekshiruvi yo'q.** Hozir faqat format va takrorlanish. API borligini UzIMEI'dan so'rash kerak.
3. **Fayl yuklash yo'q.** Dalilda `file_ref` saqlanadi; rasm/video saqlash (S3 yoki Telegram file_id) 4-qadamda.
4. **Bot Telegramning haqiqiy API'siga qarshi sinalmagan.** Mantiq (handle_update) testlangan, tarmoq sikli (run) hali yo'q.
5. Yuklama sinovi yo'q. SQLite bitta serverga yetadi (20-30 savdo uchun); keyin PostgreSQL.
6. Viloyatlar qo'shnichiligi (geo.py) boshlang'ich jadval, ishga tushirishdan oldin tekshiring.
7. Huquqiy tomon (e-tijorat operatori ro'yxati, shaxsiy ma'lumotlar, haq olish) yurist bilan tekshirilmagan.
