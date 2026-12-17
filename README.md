# eStudy Student Assistant — Telegram bot

Talabalarga eStudy (estudy.iiau.uz, Moodle) dagi topshiriqlar haqida shaxsiy chatda xabar beradi,
muddatni eslatadi, baholarni ko'rsatadi va topshiriq faylini qabul qiladi.

## Nima qiladi

| Funksiya | Holat |
|---|---|
| eStudy'ni **har 60 daqiqada** tekshirish (har bir talaba o'z logini bilan) | ✅ real eStudy'da ishlayapti |
| Uzoq muddatli vazifalarni bazada saqlash, faqat **7 kunlik oyna**dagilarni kuzatish | ✅ |
| Yangi vazifa xabari (bir marta, "📄 Vazifani ko'rish" tugmasi bilan) | ✅ |
| Eslatmalar: muddatga **2 soat** qolganda (hamma), **1 kun** qolganda (mustaqil ishlar) | ✅ |
| Mustaqil ish fayli tasdiqlangandan **2 soat keyin** eStudy holatini tekshirib eslatish | ✅ (mock testlarda) |
| 📊 Baholar (fan → ishlar, ball, izoh) | ✅ real eStudy'da ishladi |
| 📤 Fayl topshirish: fan → topshiriq → fayl → tasdiq | ✅ qabul qilish va holatlar |
| ↳ eStudy'ga **avtomatik** yuklash | ⛔ **o'chiq** — real tizimda tekshirilmagan (pastga qarang) |
| Bildirishnomalarni yoqish/o'chirish (har bir talaba uchun) | ✅ |
| Super Admin / Admin / foydalanuvchi rollari, admin panel, audit, statistika | ✅ (mock testlarda) |

## Papkalar

```
main.py                  ishga tushirish (sozlama tekshiruvi, baza, scheduler, bot)
config.py                sozlamalar (.env dan)
bot/                     Telegram: handlers (talaba), upload_handlers (fayl), admin_handlers (panel),
                         middlewares (bloklash, faollik), keyboards, user_notifier (yuborish), admin (ogohlantirish)
services/                sync (eStudy -> baza), reminder, upload, grades, admin (rollar), stats, locks
estudy/                  html_provider (eStudy'ga kirish, kalendar, baholar), uploader (hali yo'q)
database/                db (jadvallar, migratsiya), repository, admin_repo, upload_repo
scheduler/jobs.py        soatlik tekshiruv va eslatmalar
scripts/backup_db.py     bazaning zaxira nusxasi
tests/                   avtomatik testlar (mock — internetga chiqmaydi)
deploy/                  systemd xizmati
legacy/                  eski, ishlatilmaydigan fayllar (o'chirish mumkin)
```

## 1. Kompyuterda ishga tushirish (Windows)

```bash
python -m venv venv
venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env
```

`.env` ni to'ldiring (pastdagi jadval), keyin:

```bash
venv\Scripts\python.exe main.py
```

### .env sozlamalari

| O'zgaruvchi | Majburiy | Izoh |
|---|---|---|
| `BOT_TOKEN` | ✅ | BotFather tokeni |
| `ENCRYPTION_KEY` | ✅ | Parollarni shifrlash kaliti. **Mavjud bazani ishlatsangiz — AYNAN eski kalit.** Yo'qolsa, saqlangan parollar ochilmaydi |
| `SUPER_ADMIN_ID` | tavsiya | Sizning Telegram raqamli ID'ingiz. Botga `/id` yozsangiz ko'rsatadi |
| `ADMIN_CHAT_ID` | yo'q | Xato ogohlantirishlari qayerga (bo'sh bo'lsa `SUPER_ADMIN_ID`) |
| `TIMEZONE` | yo'q | `Asia/Tashkent` |
| `SYNC_INTERVAL_MINUTES` | yo'q | standart 60 |
| `ESTUDY_UPLOAD_ENABLED` | yo'q | **bo'sh qoldiring** (avtomatik yuklash hali tekshirilmagan) |
| `DB_PATH`, `LOG_DIR` | yo'q | baza va loglar joyi |

Yangi kalit yaratish (faqat **yangi** baza uchun):

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

## 2. Testlar

```bash
venv\Scripts\python.exe -m unittest discover -s tests -v
```

Testlar haqiqiy eStudy va Telegram'ga so'rov yubormaydi (mock) va sizning `data/estudy.db` ga tegmaydi.

## 3. Serverga joylashtirish (Ubuntu, Docker bilan) — tavsiya

```bash
sudo apt update && sudo apt install -y docker.io docker-compose-v2
sudo mkdir -p /opt/estudy && sudo chown $USER /opt/estudy
# loyiha fayllarini /opt/estudy ga ko'chiring (scp, git yoki WinSCP)
cd /opt/estudy
cp .env.example .env && nano .env          # BOT_TOKEN, ENCRYPTION_KEY, SUPER_ADMIN_ID
mkdir -p data logs && sudo chown -R 1000:1000 data logs
docker compose up -d --build
docker compose logs -f                     # loglarni kuzatish (Ctrl+C — chiqish)
```

Mavjud bazani ko'chirish: kompyuterdagi `data/estudy.db` ni serverdagi `/opt/estudy/data/` ga
bot **to'xtatilgan** holda ko'chiring va **o'sha** `ENCRYPTION_KEY` ni ishlating.

Boshqarish:

```bash
docker compose restart        # qayta ishga tushirish
docker compose down           # to'xtatish
docker compose up -d --build  # yangi kodni o'rnatish
```

`restart: unless-stopped` — bot yiqilsa yoki server qayta yuklansa, avtomatik qayta ishga tushadi.

### Docker'siz (systemd)

```bash
sudo useradd -r -m estudy
sudo cp -r . /opt/estudy_student_assistant && sudo chown -R estudy /opt/estudy_student_assistant
cd /opt/estudy_student_assistant
sudo -u estudy python3.13 -m venv venv
sudo -u estudy venv/bin/pip install -r requirements.txt
sudo cp deploy/estudy-bot.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now estudy-bot
journalctl -u estudy-bot -f
```

## 4. Zaxira nusxa va tiklash

```bash
python scripts/backup_db.py            # data/backups/estudy-YYYYmmdd-HHMMSS.db (30 tasi saqlanadi)
```

Bot ishlab turganda ham xavfsiz. Har kuni avtomatik (Linux, `crontab -e`):

```
0 3 * * * cd /opt/estudy && docker compose exec -T bot python scripts/backup_db.py
```

Migratsiya kerak bo'lganda bot o'zi `data/backups/pre-migration-*.db` nusxasini oladi.

**Tiklash:** botni to'xtating → `data/estudy.db` ni boshqa nomga o'zgartiring → kerakli nusxani
`data/estudy.db` nomi bilan ko'chiring → botni ishga tushiring. `ENCRYPTION_KEY` ni ham alohida saqlang.

## 5. Xatolarni kuzatish

- Log: `logs/bot.log` (5 MB dan oshsa aylanadi, 5 ta eski nusxa).
- `SUPER_ADMIN_ID`/`ADMIN_CHAT_ID` bo'lsa: eStudy hech kim uchun ishlamasa yoki kutilmagan xato bo'lsa,
  bot Telegram'da xabar beradi (bir xil xato — 3 soatda bir marta).
- Admin panel → 🟢 Bot holati: oxirgi muvaffaqiyatli tekshiruv va navbatdagisi; ⚠️ Xatolar; 📊 Statistika.

## 6. Rollar

- **Super Admin** — faqat `.env` dagi `SUPER_ADMIN_ID`. Bloklab yoki rolini olib bo'lmaydi.
- **Admin** — Super Admin tayinlaydi (panel → foydalanuvchi → 🛡 Admin qilish). Oddiy foydalanuvchilarni
  bloklay oladi; Admin tayinlay, Admin yoki Super Admin'ni bloklay olmaydi.
- Har bir amal server tomonida tekshiriladi; muhim amallar oldidan tasdiq so'raladi va audit jurnaliga yoziladi.
- Admin panel talabaning eStudy akkauntiga kirmaydi va uning nomidan hech narsa qilmaydi;
  boshqa talabaning baholari ko'rsatilmaydi (maxfiylik).

## 7. Cheklovlar (ochiq)

- **eStudy'ga avtomatik fayl yuklash amalga oshirilmagan.** Buning uchun eStudy topshirish sahifasining
  haqiqiy tuzilmasini real akkauntda (test topshirig'ida) ko'rib chiqish kerak. Hozir bot faylni qabul qiladi,
  topshiriqqa bog'laydi, qo'lda yuklash yo'riqnomasini beradi va «Holatni tekshirish» bilan eStudy'dagi
  haqiqiy holatni o'qiydi. Fayl o'zi serverda saqlanmaydi (faqat Telegram `file_id`).
- Muddati belgilanmagan topshiriqlar eStudy kalendarida yo'q, shuning uchun bot ularni ko'rmaydi.
- Bot faqat shu server/kompyuter yoniq paytda ishlaydi.
- Talabalardan parol olinadi: ularga bot nima qilishini va `/logout` bilan hammasini o'chirish mumkinligini ayting.
