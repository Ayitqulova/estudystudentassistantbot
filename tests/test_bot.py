"""Avtomatik testlar: haqiqiy eStudy va Telegram'ga SO'ROV YUBORILMAYDI.
eStudy — FakeEstudy (soxta), Telegram — bot.send_message o'rniga mock.
Har bir test alohida vaqtinchalik bazada ishlaydi; sizning data/estudy.db ga tegilmaydi.

Ishga tushirish (loyiha papkasida):
    venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""
import asyncio
import copy
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

# --- Muhit: importlardan OLDIN (haqiqiy .env, baza va loglarga tegmaslik uchun) ---
_TMP = tempfile.mkdtemp(prefix="estudy_tests_")
os.environ["BOT_TOKEN"] = "123456:TEST_TOKEN_NOT_REAL"
os.environ["ENCRYPTION_KEY"] = "kX8b3Yp0n2Jx8Y7nQv5c0H6m4e1rT9sWuZaLdFgBhjI="
os.environ["DB_PATH"] = os.path.join(_TMP, "test.db")
os.environ["LOG_DIR"] = _TMP
os.environ["ADMIN_CHAT_ID"] = ""
os.environ["SUPER_ADMIN_ID"] = ""          # haqiqiy .env dagi qiymat testlarga ta'sir qilmasin
os.environ["ESTUDY_UPLOAD_ENABLED"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402
from aiogram.exceptions import TelegramForbiddenError, TelegramNetworkError  # noqa: E402

import bot.admin as admin  # noqa: E402
import bot.user_notifier as un  # noqa: E402
import estudy.html_provider as hp  # noqa: E402
import scheduler.jobs as jobs  # noqa: E402
import services.reminder_service as rs  # noqa: E402
import services.sync_service as ss  # noqa: E402
from config import config  # noqa: E402
from database import db, repository as repo  # noqa: E402
from estudy.html_provider import EstudyUnavailable, LoginError, UpcomingAssignment  # noqa: E402
from services.crypto_service import encrypt  # noqa: E402
from services.locks import reset_locks  # noqa: E402
from utils.timeutils import active_window_end, is_active, is_overdue  # noqa: E402

TZ = ZoneInfo("Asia/Tashkent")
_real_sleep = asyncio.sleep


async def _fast_sleep(seconds, *args, **kwargs):
    await _real_sleep(0)


def local(y, m, d, hh=12, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=TZ)


class FakeEstudy:
    """eStudy o'rniga. Testlar sinf maydonlarini o'zgartirib, sayt holatini boshqaradi."""
    items: list = []
    submitted: set = set()
    error: Exception | None = None
    logins = 0
    page_opens = 0
    delay = 0.0
    _lock = threading.Lock()

    def __init__(self, username, password):
        self.covered_until = 0.0

    def __enter__(self):
        with FakeEstudy._lock:
            FakeEstudy.logins += 1
        if FakeEstudy.delay:
            time.sleep(FakeEstudy.delay)
        if FakeEstudy.error:
            raise FakeEstudy.error
        return self

    def __exit__(self, *exc):
        return False

    def get_upcoming(self):
        self.covered_until = time.time() + config.FETCH_HORIZON_DAYS * 86400
        return [copy.copy(a) for a in FakeEstudy.items]

    def get_submission_status(self, url):
        with FakeEstudy._lock:
            FakeEstudy.page_opens += 1
        aid = int(url.rsplit("=", 1)[1])
        return aid in FakeEstudy.submitted, "", ""

    @classmethod
    def reset(cls):
        cls.items, cls.submitted, cls.error = [], set(), None
        cls.logins = cls.page_opens = 0
        cls.delay = 0.0


def assignment(aid, deadline, title=None, course="Ma'lumotlar bazasi"):
    return UpcomingAssignment(
        assign_id=aid, course_name=course, title=title or f"{aid}-laboratoriya ishi",
        deadline=deadline, url=f"https://estudy.iiau.uz/mod/assign/view.php?id={aid}",
    )


def in_days(days, hours=0):
    """Hozirdan days kun (+soat) keyin — Toshkent vaqtida."""
    return datetime.now(TZ) + timedelta(days=days, hours=hours)


# ======================================================================
# 1–5. 7 kunlik faol oyna (sof funksiyalar, aniq sana bilan)
# ======================================================================

class WindowTests(unittest.TestCase):
    NOW = local(2026, 10, 28, 10, 0)  # 28-oktabr 2026, 10:00 Toshkent

    def test_01_deadline_today(self):
        self.assertTrue(is_active(local(2026, 10, 28, 23, 59), self.NOW))
        self.assertTrue(is_active(local(2026, 10, 28, 10, 30), self.NOW))

    def test_02_deadline_within_7_days(self):
        self.assertTrue(is_active(local(2026, 11, 1), self.NOW))
        self.assertTrue(is_active(local(2026, 11, 4, 23, 59), self.NOW))  # 7-kun oxiri

    def test_03_deadline_after_8_days(self):
        self.assertFalse(is_active(local(2026, 11, 5, 0, 0), self.NOW))   # 8-kun boshi
        self.assertFalse(is_active(local(2026, 11, 5, 12, 0), self.NOW))

    def test_04_deadline_after_30_days(self):
        self.assertFalse(is_active(local(2026, 11, 28), self.NOW))
        self.assertFalse(is_active(local(2026, 11, 27), self.NOW))

    def test_05_overdue(self):
        self.assertFalse(is_active(local(2026, 10, 28, 9, 0), self.NOW))
        self.assertTrue(is_overdue(local(2026, 10, 27, 18, 0), self.NOW))

    def test_window_end_exact_boundary(self):
        """Kech soatda ham chegara kun bo'yicha: 28-okt 23:50 da ham oxiri 4-noyabr 23:59."""
        end = active_window_end(local(2026, 10, 28, 23, 50))
        self.assertEqual((end.year, end.month, end.day, end.hour, end.minute), (2026, 11, 4, 23, 59))
        end_morning = active_window_end(local(2026, 10, 28, 0, 5))
        self.assertEqual(end_morning.date(), end.date())

    def test_utc_input_converted_to_tashkent(self):
        """UTC 28-okt 20:00 = Toshkent 29-okt 01:00 — oyna 29-okt dan hisoblanadi."""
        now_utc = datetime(2026, 10, 28, 20, 0, tzinfo=timezone.utc)
        self.assertEqual(active_window_end(now_utc).date(), datetime(2026, 11, 5).date())


# ======================================================================
# Sinxronlash, xabarlar, eslatmalar (soxta eStudy + soxta Telegram)
# ======================================================================

class BotFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        FakeEstudy.reset()
        db.DB_PATH = os.path.join(_TMP, f"t_{self._testMethodName}.db")
        if os.path.exists(db.DB_PATH):
            os.remove(db.DB_PATH)
        await db.init_db()
        # Har bir test o'z event loop'ida — modul darajasidagi qulflarni yangilaymiz
        reset_locks()
        jobs._sync_lock = asyncio.Lock()
        jobs._reminder_lock = asyncio.Lock()
        admin._last_alert.clear()

        self.sent = []  # (chat_id, text, reply_markup)

        async def fake_send(chat_id, text, reply_markup=None, **kwargs):
            self.sent.append((chat_id, text, reply_markup))
            return MagicMock()

        self.send_mock = AsyncMock(side_effect=fake_send)
        self.patches = [
            patch.object(ss, "EstudyClient", FakeEstudy),
            patch.object(rs, "EstudyClient", FakeEstudy),
            patch.object(un.bot, "send_message", self.send_mock),
            patch("asyncio.sleep", _fast_sleep),
        ]
        for p in self.patches:
            p.start()

        await repo.add_user(1, "talaba1", encrypt("parol1"))
        self.user = await repo.get_user(1)

    async def asyncTearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def texts_to(self, chat_id):
        return [t for c, t, _ in self.sent if c == chat_id]

    async def rows(self):
        return await repo.get_all_assignments(1)

    # ---------- 4. Uzoq muddatli vazifa: saqlanadi, lekin xabar yo'q ----------
    async def test_04_far_assignment_saved_but_not_notified(self):
        FakeEstudy.items = [assignment(30, in_days(30)), assignment(8, in_days(8, hours=2))]
        await jobs.sync_job()
        rows = await self.rows()
        self.assertEqual(set(rows), {30, 8}, "uzoq muddatlilar bazada saqlanishi kerak")
        self.assertEqual(self.sent, [], "7 kundan uzoq vazifa haqida xabar ketmasligi kerak")
        self.assertEqual(FakeEstudy.page_opens, 0, "uzoq vazifa sahifasi ochilmasligi kerak")

    async def test_far_assignment_enters_window_later(self):
        """Muddat yaqinlashib 7 kunlik oynaga kirganda xabar keladi (bir marta)."""
        FakeEstudy.items = [assignment(9, in_days(9))]
        await jobs.sync_job()
        self.assertEqual(self.sent, [])
        FakeEstudy.items = [assignment(9, in_days(6))]  # vaqt o'tdi: endi 6 kun qoldi
        await jobs.sync_job()
        self.assertEqual(len(self.texts_to(1)), 1)
        await jobs.sync_job()
        self.assertEqual(len(self.texts_to(1)), 1, "qayta xabar bo'lmasligi kerak")

    # ---------- 2. 7 kun ichidagi vazifa kuzatiladi ----------
    async def test_02_assignment_within_7_days_is_tracked(self):
        FakeEstudy.items = [assignment(5, in_days(5))]
        await jobs.sync_job()
        self.assertEqual(len(self.texts_to(1)), 1)
        self.assertEqual(FakeEstudy.page_opens, 1, "topshirilganlik tekshirilishi kerak")

    # ---------- 1. Deadline bugun ----------
    async def test_01_deadline_today_notified_and_reminded(self):
        FakeEstudy.items = [assignment(1, datetime.now(TZ) + timedelta(hours=1, minutes=30))]
        await jobs.sync_job()
        self.assertIn("Yangi vazifa yuklandi", self.texts_to(1)[0])
        await jobs.reminder_job()
        self.assertIn("Deadline yaqinlashmoqda", self.texts_to(1)[-1])

    # ---------- 5. Muddati o'tgan vazifa o'chirilmaydi ----------
    async def test_05_overdue_kept_in_db_and_no_reminder(self):
        FakeEstudy.items = [assignment(2, datetime.now(TZ) + timedelta(minutes=30))]
        await jobs.sync_job()
        with closing(sqlite3.connect(db.DB_PATH)) as c, c:  # vaqt o'tdi: muddat 1 soat oldin tugadi
            past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
            c.execute("UPDATE user_assignments SET deadline = ?", (past,))
        FakeEstudy.items = []  # Moodle muddati o'tganini qaytarmaydi
        self.sent.clear()
        await jobs.sync_job()
        await jobs.reminder_job()
        rows = await self.rows()
        self.assertIn(2, rows, "muddati o'tgan vazifa bazadan o'chmasligi kerak")
        self.assertTrue(rows[2].in_window and not rows[2].submitted)
        self.assertTrue(is_overdue(rows[2].deadline))
        self.assertEqual(self.sent, [], "muddati o'tganiga eslatma ketmasligi kerak")

    # ---------- 6. Yangi vazifa paydo bo'lishi ----------
    async def test_06_new_assignment_message_with_button(self):
        FakeEstudy.items = [assignment(6, in_days(3), title="4-laboratoriya ishi")]
        await jobs.sync_job()
        self.assertEqual(len(self.sent), 1)
        _, text, markup = self.sent[0]
        self.assertIn("Ma&#x27;lumotlar bazasi", text)
        self.assertIn("4-laboratoriya ishi", text)
        self.assertIn("Deadline:", text)
        button = markup.inline_keyboard[0][0]
        self.assertEqual(button.text, "📄 Vazifani ko'rish")
        self.assertTrue(button.url.endswith("id=6"))
        self.assertTrue((await self.rows())[6].new_notified)

    async def test_registration_does_not_notify_existing(self):
        FakeEstudy.items = [assignment(7, in_days(2))]
        await ss.sync_user(self.user, initial=True)
        await jobs.sync_job()
        self.assertEqual(self.sent, [], "ro'yxatdan o'tishdagi vazifalar haqida xabar bo'lmaydi")

    async def test_submitted_assignment_not_notified(self):
        FakeEstudy.items = [assignment(11, in_days(2))]
        FakeEstudy.submitted = {11}
        await jobs.sync_job()
        self.assertEqual(self.sent, [])
        self.assertTrue((await self.rows())[11].submitted)

    async def test_notifications_off(self):
        await repo.set_notify(1, False)
        FakeEstudy.items = [assignment(12, datetime.now(TZ) + timedelta(hours=1))]
        await jobs.sync_job()
        await jobs.reminder_job()
        self.assertEqual(self.sent, [], "o'chirilganda xabar ketmasligi kerak")
        self.assertIn(12, await self.rows(), "lekin vazifa bazada bo'lishi kerak")

    # ---------- 7. Bir xil vazifa qayta aniqlanishi ----------
    async def test_07_same_assignment_detected_again(self):
        FakeEstudy.items = [assignment(7, in_days(2))]
        for _ in range(3):
            await jobs.sync_job()
        self.assertEqual(len(self.sent), 1, "xabar faqat bir marta")
        with closing(sqlite3.connect(db.DB_PATH)) as c, c:
            n = c.execute("SELECT COUNT(*) FROM user_assignments WHERE assign_id = 7").fetchone()[0]
        self.assertEqual(n, 1, "bazada dublikat bo'lmasligi kerak")
        self.assertEqual(FakeEstudy.page_opens, 1, "sahifa faqat bir marta ochiladi")

    async def test_reminder_not_repeated_and_follows_deadline_change(self):
        FakeEstudy.items = [assignment(13, datetime.now(TZ) + timedelta(hours=1))]
        await jobs.sync_job()
        await jobs.reminder_job()
        await jobs.reminder_job()
        reminders = [t for t in self.texts_to(1) if "Deadline yaqinlashmoqda" in t]
        self.assertEqual(len(reminders), 1, "eslatma bir marta")
        # Ustoz muddatni 5 kunga surdi -> eski eslatma belgisi o'chadi, yangi muddatga moslashadi
        FakeEstudy.items = [assignment(13, in_days(5))]
        await jobs.sync_job()
        with closing(sqlite3.connect(db.DB_PATH)) as c, c:
            n = c.execute("SELECT COUNT(*) FROM sent_reminders WHERE assign_id = 13").fetchone()[0]
        self.assertEqual(n, 0)

    async def test_cancelled_assignment_reminder_cancelled(self):
        FakeEstudy.items = [assignment(14, datetime.now(TZ) + timedelta(hours=3))]
        await jobs.sync_job()
        FakeEstudy.items = []  # ustoz vazifani o'chirdi/yashirdi
        await jobs.sync_job()
        with closing(sqlite3.connect(db.DB_PATH)) as c, c:  # 1 soat qoldi
            soon = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
            c.execute("UPDATE user_assignments SET deadline = ?", (soon,))
        self.sent.clear()
        await jobs.reminder_job()
        self.assertEqual(self.sent, [], "bekor qilingan vazifaga eslatma ketmasligi kerak")

    # ---------- 8. Bot qayta ishga tushishi ----------
    async def test_08_restart_keeps_history(self):
        FakeEstudy.items = [assignment(8, datetime.now(TZ) + timedelta(hours=1))]
        await jobs.sync_job()
        await jobs.reminder_job()
        self.assertEqual(len(self.sent), 2)  # yangi vazifa + eslatma

        # "Qayta ishga tushish": xotiradagi hamma narsa yo'qoladi, faqat baza qoladi
        reset_locks()
        jobs._sync_lock = asyncio.Lock()
        jobs._reminder_lock = asyncio.Lock()
        await db.init_db()  # migratsiya qayta ishlasa ham ma'lumot buzilmaydi
        self.sent.clear()
        await jobs.sync_job()
        await jobs.reminder_job()
        self.assertEqual(self.sent, [], "qayta ishga tushgandan keyin takroriy xabar bo'lmaydi")

        sched = jobs.setup_scheduler()
        self.assertEqual({j.id for j in sched.get_jobs()}, {"sync_job", "reminder_job"})
        self.assertEqual(sched.get_job("sync_job").trigger.interval, timedelta(minutes=60))

    async def test_migration_from_old_database_keeps_data(self):
        old_path = os.path.join(_TMP, "old_schema.db")
        if os.path.exists(old_path):
            os.remove(old_path)
        with closing(sqlite3.connect(old_path)) as c, c:
            c.execute("CREATE TABLE users (telegram_id INTEGER PRIMARY KEY, estudy_login TEXT NOT NULL, "
                      "encrypted_password TEXT NOT NULL, created_at TEXT NOT NULL, is_active INTEGER NOT NULL DEFAULT 1)")
            c.execute("CREATE TABLE user_assignments (telegram_id INTEGER NOT NULL, assign_id INTEGER NOT NULL, "
                      "course_name TEXT NOT NULL, title TEXT NOT NULL, deadline TEXT NOT NULL, url TEXT DEFAULT '', "
                      "submitted INTEGER NOT NULL DEFAULT 0, first_seen_at TEXT NOT NULL, "
                      "PRIMARY KEY (telegram_id, assign_id))")
            c.execute("INSERT INTO users VALUES (5, 'x', 'y', '2026-01-01', 1)")
            c.execute("INSERT INTO user_assignments VALUES (5, 50, 'Fan', 'Lab', ?, 'u', 0, '2026-10-01')",
                      (in_days(2).isoformat(),))
        db.DB_PATH = old_path
        await db.init_db()
        await db.init_db()  # ikki marta ishlasa ham xato bo'lmaydi
        rows = await repo.get_all_assignments(5)
        self.assertEqual(list(rows), [50], "eski vazifa saqlanib qolishi kerak")
        self.assertTrue(rows[50].new_notified, "eski vazifalar haqida qayta xabar ketmasligi kerak")
        self.assertTrue((await repo.get_user(5)).notify)

    # ---------- 9. Sayt vaqtincha ishlamasligi ----------
    async def test_09_site_down(self):
        FakeEstudy.error = EstudyUnavailable("503")
        config.ADMIN_CHAT_ID = 999
        try:
            await jobs.sync_job()
            await jobs.sync_job()  # ikkinchi marta admin'ga takror yozilmaydi (3 soatlik pauza)
        finally:
            config.ADMIN_CHAT_ID = 0
        self.assertTrue((await repo.get_user(1)).is_active, "talaba o'chirilmasligi kerak")
        self.assertEqual(self.texts_to(1), [])
        self.assertEqual(len(self.texts_to(999)), 1, "admin'ga bir marta xabar")
        # Sayt tiklandi -> keyingi urinishda hammasi ishlaydi
        FakeEstudy.error = None
        FakeEstudy.items = [assignment(9, in_days(1))]
        await jobs.sync_job()
        self.assertEqual(len(self.texts_to(1)), 1)

    async def test_session_expired_mid_sync_relogins_once(self):
        """2026-10-28 real holat: eStudy kalendar so'rovida 'servicerequireslogin' qaytardi."""
        from estudy.html_provider import SessionExpired
        state = {"calls": 0, "relogins": 0}
        orig = FakeEstudy.get_upcoming

        def flaky(self_):
            state["calls"] += 1
            if state["calls"] == 1:
                raise SessionExpired("servicerequireslogin")
            return orig(self_)

        def relogin(self_):
            state["relogins"] += 1

        FakeEstudy.items = [assignment(40, in_days(1))]
        with patch.object(FakeEstudy, "get_upcoming", flaky), \
                patch.object(FakeEstudy, "login", relogin, create=True):
            status, sent = await ss.sync_and_notify(self.user)
        self.assertEqual((status, sent, state["relogins"]), ("ok", 1, 1))

    async def test_wrong_password_deactivates_once(self):
        FakeEstudy.error = LoginError("bad")
        await jobs.sync_job()
        self.assertFalse((await repo.get_user(1)).is_active)
        self.assertIn("parol", self.texts_to(1)[0])

    async def test_sync_and_reminder_at_once_single_login_and_single_warning(self):
        """2026-10-28 haqiqiy holat: sync_job va reminder_job bir vaqtda bitta talaba nomidan
        eStudy'ga kirdi. Endi: bir vaqtda faqat bitta kirish; parol xato bo'lsa xabar 1 marta."""
        active = {"n": 0, "max": 0}
        lock = threading.Lock()
        orig_enter = FakeEstudy.__enter__

        def counting_enter(self_):
            with lock:
                active["n"] += 1
                active["max"] = max(active["max"], active["n"])
            try:
                return orig_enter(self_)
            finally:
                with lock:
                    active["n"] -= 1

        FakeEstudy.delay = 0.2
        FakeEstudy.items = [assignment(31, datetime.now(TZ) + timedelta(hours=1))]
        with patch.object(FakeEstudy, "__enter__", counting_enter):
            await jobs.sync_job()  # vazifa bazaga tushadi
            await asyncio.gather(jobs.sync_job(), jobs.reminder_job())
            self.assertEqual(active["max"], 1, "bitta talaba nomidan bir vaqtda faqat bitta kirish")

            FakeEstudy.error = LoginError("bad")
            with closing(sqlite3.connect(db.DB_PATH)) as c, c:  # eslatma qayta tekshirilsin
                c.execute("DELETE FROM sent_reminders")
            self.sent.clear()
            await asyncio.gather(jobs.sync_job(), jobs.reminder_job())
        warnings = [t for t in self.texts_to(1) if "parol" in t]
        self.assertEqual(len(warnings), 1, "parol ogohlantirishi faqat bir marta")

    # ---------- 10. Telegram xatosi ----------
    async def test_10_telegram_temporary_error_retried(self):
        calls = {"n": 0}

        async def flaky(chat_id, text, reply_markup=None, **kw):
            calls["n"] += 1
            if calls["n"] <= 2:
                raise TelegramNetworkError(method=MagicMock(), message="timeout")
            self.sent.append((chat_id, text, reply_markup))

        self.send_mock.side_effect = flaky
        FakeEstudy.items = [assignment(10, in_days(1))]
        await jobs.sync_job()
        self.assertEqual(len(self.sent), 1, "3-urinishda yetib borishi kerak")
        self.assertTrue((await self.rows())[10].new_notified)

    async def test_10_telegram_down_not_marked_then_resent(self):
        self.send_mock.side_effect = TelegramNetworkError(method=MagicMock(), message="down")
        FakeEstudy.items = [assignment(10, in_days(1))]
        await jobs.sync_job()
        self.assertFalse((await self.rows())[10].new_notified, "yetib bormasa belgilanmaydi")

        async def ok(chat_id, text, reply_markup=None, **kw):
            self.sent.append((chat_id, text, reply_markup))

        self.send_mock.side_effect = ok
        await jobs.sync_job()
        self.assertEqual(len(self.sent), 1, "Telegram tiklangach xabar yuboriladi")

    async def test_10_bot_blocked_by_user(self):
        self.send_mock.side_effect = TelegramForbiddenError(method=MagicMock(), message="blocked")
        FakeEstudy.items = [assignment(10, in_days(1))]
        await jobs.sync_job()
        self.assertFalse((await repo.get_user(1)).is_active)

    # ---------- 11. Bir vaqtda ikkita tekshiruv ----------
    async def test_11_two_sync_jobs_at_once(self):
        FakeEstudy.delay = 0.3
        FakeEstudy.items = [assignment(11, in_days(2))]
        await asyncio.gather(jobs.sync_job(), jobs.sync_job())
        self.assertEqual(FakeEstudy.logins, 1, "ikkinchi tekshiruv o'tkazib yuborilishi kerak")
        self.assertEqual(len(self.sent), 1)

    async def test_11_refresh_button_during_hourly_check(self):
        FakeEstudy.delay = 0.3
        FakeEstudy.items = [assignment(11, in_days(2))]
        await asyncio.gather(jobs.sync_job(), ss.sync_and_notify(self.user, force_send=True))
        self.assertEqual(len(self.sent), 1, "qulf tufayli xabar ikki marta ketmasligi kerak")

    # ---------- 12. Mustaqil ishlar (mavjud qoidalar) ----------
    async def test_12_independent_work_reminders(self):
        """Mavjud qoida: mustaqil ish uchun muddatga 24 soat va 2 soat qolganda eslatma;
        laboratoriyaga faqat 2 soat qolganda. (Yuklangandan 2 soat keyingi eslatma loyihada yo'q.)"""
        FakeEstudy.items = [
            assignment(21, datetime.now(TZ) + timedelta(hours=20), title="Mustaqil ish №1"),
            assignment(22, datetime.now(TZ) + timedelta(hours=20), title="5-laboratoriya ishi"),
        ]
        await jobs.sync_job()
        with closing(sqlite3.connect(db.DB_PATH)) as c, c:  # ikkalasi 3 kun oldin yuklangan
            c.execute("UPDATE user_assignments SET first_seen_at = ?",
                      ((datetime.now(timezone.utc) - timedelta(days=3)).isoformat(),))
        self.sent.clear()
        await jobs.reminder_job()
        self.assertEqual(len(self.sent), 1)
        self.assertIn("1 kun qoldi", self.sent[0][1])
        self.assertIn("Mustaqil ish", self.sent[0][1])

    async def test_12_independent_uploaded_less_than_day_before_deadline(self):
        """Mustaqil ish muddatiga 1 kundan kam qolganda yuklangan bo'lsa, 24 soatlik eslatma
        ortiqcha (yangi vazifa xabarida muddat bor) — faqat 2 soatlik eslatma qoladi."""
        FakeEstudy.items = [assignment(23, datetime.now(TZ) + timedelta(hours=20), title="Mustaqil ish №2")]
        await jobs.sync_job()  # hozir yuklandi
        self.sent.clear()
        await jobs.reminder_job()
        self.assertEqual(self.sent, [])


# ======================================================================
# eStudy'ga kirish: noto'g'ri parol va vaqtinchalik xatoni ajratish
# (httpx MockTransport — internetga chiqmaydi)
# ======================================================================

class LoginTests(unittest.TestCase):
    def setUp(self):
        self.p = patch.object(hp, "RETRY_DELAYS", (0, 0))
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def client(self, handler):
        c = hp.EstudyClient("u", "p")
        c._client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
        return c

    @staticmethod
    def ok(req):
        if req.url.path == "/login/index.php" and req.method == "GET":
            return httpx.Response(200, text='<input name="logintoken" value="t">')
        if req.url.path == "/login/index.php":
            return httpx.Response(303, headers={"location": "/my/"})
        return httpx.Response(200, text='"sesskey":"abc"')

    def test_ok(self):
        self.client(self.ok).login()

    def test_wrong_password(self):
        def bad(req):
            if req.method == "POST":
                return httpx.Response(303, headers={"location": "/login/index.php?loginredirect=1"})
            return self.ok(req)
        with self.assertRaises(LoginError):
            self.client(bad).login()

    def test_bad_login_once_then_ok_is_not_wrong_password(self):
        """eStudy bir marta login sahifasiga qaytarsa (bir vaqtdagi kirish), qayta urinish yordam beradi."""
        posts = {"n": 0}

        def flaky(req):
            if req.method == "POST":
                posts["n"] += 1
                if posts["n"] == 1:
                    return httpx.Response(303, headers={"location": "/login/index.php"})
            return self.ok(req)
        self.client(flaky).login()
        self.assertEqual(posts["n"], 2)

    def test_site_down_is_not_wrong_password(self):
        with self.assertRaises(EstudyUnavailable):
            self.client(lambda r: httpx.Response(503)).login()

    def test_network_error(self):
        def down(req):
            raise httpx.ConnectError("no internet")
        with self.assertRaises(EstudyUnavailable):
            self.client(down).login()


if __name__ == "__main__":
    unittest.main(verbosity=2)
