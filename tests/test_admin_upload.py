"""Rollar, admin panel, fayl topshirish, mustaqil ish eslatmasi — avtomatik testlar.

DIQQAT: bular MOCK / simulyatsiya testlari. Haqiqiy eStudy va Telegram'ga so'rov yuborilmaydi
(FakeEstudy va soxta bot.send_message). eStudy'ga haqiqiy fayl yuklash real tizimda TEKSHIRILMAGAN.

Ishga tushirish:  venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""
import asyncio
import os
import sqlite3
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import test_bot  # noqa: F401 — muhitni (vaqtinchalik baza, soxta token) birinchi sozlaydi
from test_bot import TZ, FakeEstudy, _TMP, _fast_sleep, assignment, in_days

from aiogram.types import CallbackQuery, Message

import bot.admin_handlers as ah
import bot.handlers as h
import bot.user_notifier as un
import scheduler.jobs as jobs
import services.reminder_service as rs
import services.sync_service as ss
import services.upload_service as us
from bot.middlewares import AccessMiddleware
from config import config
from database import admin_repo, db, repository as repo, upload_repo
from estudy.html_provider import EstudyUnavailable
from services import admin_service as adm
from services.admin_service import ADMIN, SUPER_ADMIN, USER, PermissionDenied
from services.crypto_service import encrypt
from services.locks import reset_locks

SUPER, ADM, STUDENT, OTHER = 1000, 2000, 3000, 4000


def fake_message(user_id, text="x"):
    m = MagicMock(spec=Message)
    m.from_user = MagicMock(id=user_id, username=f"u{user_id}", full_name=f"User {user_id}")
    m.text = text
    m.answer = AsyncMock()
    return m


def fake_call(user_id, data):
    c = MagicMock(spec=CallbackQuery)
    c.from_user = MagicMock(id=user_id, username=f"u{user_id}", full_name=f"User {user_id}")
    c.data = data
    c.answer = AsyncMock()
    c.message = fake_message(user_id)
    c.message.edit_text = AsyncMock()
    c.message.edit_reply_markup = AsyncMock()
    return c


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        FakeEstudy.reset()
        db.DB_PATH = os.path.join(_TMP, f"a_{self._testMethodName}.db")
        if os.path.exists(db.DB_PATH):
            os.remove(db.DB_PATH)
        await db.init_db()
        reset_locks()
        jobs._sync_lock = asyncio.Lock()
        jobs._reminder_lock = asyncio.Lock()
        self.old_super, self.old_upload = config.SUPER_ADMIN_ID, config.ESTUDY_UPLOAD_ENABLED
        config.SUPER_ADMIN_ID = SUPER
        config.ESTUDY_UPLOAD_ENABLED = False

        self.sent = []

        async def fake_send(chat_id, text, reply_markup=None, **kw):
            self.sent.append((chat_id, text, reply_markup))
            return MagicMock()

        self.patches = [
            patch.object(ss, "EstudyClient", FakeEstudy),
            patch.object(rs, "EstudyClient", FakeEstudy),
            patch.object(us, "EstudyClient", FakeEstudy),
            patch.object(un.bot, "send_message", AsyncMock(side_effect=fake_send)),
            patch("asyncio.sleep", _fast_sleep),
        ]
        for p in self.patches:
            p.start()
        for tid in (SUPER, ADM, STUDENT, OTHER):
            await repo.add_user(tid, f"login{tid}", encrypt("parol"))
        await admin_repo.set_role(ADM, ADMIN)

    async def asyncTearDown(self):
        for p in reversed(self.patches):
            p.stop()
        config.SUPER_ADMIN_ID, config.ESTUDY_UPLOAD_ENABLED = self.old_super, self.old_upload

    async def add_assignment(self, tid, aid, title, course="Kompyuter tarmoqlari", days=3):
        await repo.upsert_assignment(tid, aid, course, title, in_days(days),
                                     f"https://estudy.iiau.uz/mod/assign/view.php?id={aid}", False,
                                     "mustaqil" in title.lower())

    async def audit_actions(self):
        return [r[2] for r in await admin_repo.recent_audit(50)]


# ======================================================================
# 1–6, 15. Rollar va ruxsatlar
# ======================================================================

class RoleTests(Base):
    async def test_01_super_admin_from_env_only(self):
        self.assertEqual(await adm.role_of(SUPER), SUPER_ADMIN)
        self.assertEqual(await adm.role_of(ADM), ADMIN)
        self.assertEqual(await adm.role_of(STUDENT), USER)
        # Bazada "super_admin" yozib qo'yib bo'lmaydi; boshqa ID Super Admin bo'lmaydi
        with self.assertRaises(AssertionError):
            await admin_repo.set_role(STUDENT, "super_admin")
        config.SUPER_ADMIN_ID = 0  # .env da yo'q bo'lsa — hech kim Super Admin emas
        self.assertEqual(await adm.role_of(SUPER), USER)

    async def test_02_user_cannot_open_admin_panel(self):
        msg = fake_message(STUDENT, "/admin")
        state = MagicMock(clear=AsyncMock())
        await ah.admin_panel(msg, state)
        msg.answer.assert_awaited_once_with(ah.DENIED)
        with self.assertRaises(PermissionDenied):
            await adm.list_users(STUDENT)
        with self.assertRaises(PermissionDenied):
            await adm.view_user(STUDENT, OTHER)

    async def test_03_admin_cannot_grant_admin(self):
        with self.assertRaises(PermissionDenied):
            await adm.grant_admin(ADM, STUDENT)
        with self.assertRaises(PermissionDenied):
            await adm.revoke_admin(ADM, ADM)
        self.assertEqual(await adm.role_of(STUDENT), USER)

    async def test_04_super_admin_grants_and_revokes(self):
        await adm.grant_admin(SUPER, STUDENT)
        self.assertEqual(await adm.role_of(STUDENT), ADMIN)
        await adm.revoke_admin(SUPER, STUDENT)
        self.assertEqual(await adm.role_of(STUDENT), USER)

    async def test_05_super_admin_cannot_be_blocked(self):
        with self.assertRaises(PermissionDenied):
            await adm.set_block(ADM, SUPER, True)
        with self.assertRaises(PermissionDenied):
            await adm.set_block(SUPER, SUPER, True)
        with self.assertRaises(PermissionDenied):
            await adm.revoke_admin(SUPER, SUPER)
        await admin_repo.set_blocked(SUPER, True)  # hatto bazada yozilsa ham
        self.assertFalse(await adm.is_blocked(SUPER))
        # Admin Admin'ni bloklay olmaydi; oddiy foydalanuvchini bloklay oladi
        await admin_repo.set_role(OTHER, ADMIN)
        with self.assertRaises(PermissionDenied):
            await adm.set_block(ADM, OTHER, True)
        await adm.set_block(ADM, STUDENT, True)
        self.assertTrue(await adm.is_blocked(STUDENT))

    async def test_06_forged_callbacks_rejected(self):
        # Oddiy foydalanuvchi soxta "admin qilish" callback yuboradi
        call = fake_call(STUDENT, f"adm:do:grant:{STUDENT}")
        await ah.admin_do(call)
        call.answer.assert_awaited()
        self.assertEqual(await adm.role_of(STUDENT), USER)
        # Admin soxta callback bilan boshqasini Admin qilmoqchi
        call = fake_call(ADM, f"adm:do:grant:{OTHER}")
        await ah.admin_do(call)
        self.assertIn("Super Admin", call.answer.await_args.args[0])
        self.assertEqual(await adm.role_of(OTHER), USER)
        # Admin soxta callback bilan Super Adminni bloklamoqchi
        call = fake_call(ADM, f"adm:do:block:{SUPER}")
        await ah.admin_do(call)
        self.assertFalse(await adm.is_blocked(SUPER))
        # Buzilgan ma'lumot — xato bo'lmasligi kerak
        for bad in ("adm:do:grant:abc", "adm:do:nuke:1", "adm:do:grant", "adm:users:x"):
            c = fake_call(SUPER, bad)
            handler = ah.admin_users if bad.startswith("adm:users") else ah.admin_do
            await handler(c)
            c.answer.assert_awaited()

    async def test_06_blocked_user_stopped_by_middleware(self):
        await adm.set_block(SUPER, STUDENT, True)
        handler = AsyncMock()
        msg = fake_message(STUDENT, "📝 Vazifalarim")
        await AccessMiddleware()(handler, msg, {})
        handler.assert_not_awaited()
        msg.answer.assert_awaited()
        call = fake_call(STUDENT, "up:mine")
        await AccessMiddleware()(handler, call, {})
        handler.assert_not_awaited()
        # Super Admin hech qachon to'xtatilmaydi
        await admin_repo.set_blocked(SUPER, True)
        await AccessMiddleware()(handler, fake_message(SUPER), {})
        handler.assert_awaited_once()

    async def test_15_audit_log(self):
        await adm.grant_admin(SUPER, STUDENT)
        await adm.revoke_admin(SUPER, STUDENT)
        await adm.set_block(SUPER, OTHER, True)
        await adm.set_block(SUPER, OTHER, False)
        actions = await self.audit_actions()
        for a in ("grant_admin", "revoke_admin", "block", "unblock"):
            self.assertIn(a, actions)
        rows = await admin_repo.recent_audit(50)
        self.assertTrue(all(r[1] == SUPER for r in rows))  # kim qilgani yozilgan


# ======================================================================
# 7–12, 14, 16, 17. Fayl topshirish, ruxsatlar, eslatmalar
# ======================================================================

class UploadTests(Base):
    async def receive(self, tid, aid, name="lab3.pdf"):
        return await us.receive_file(tid, aid, f"fid-{tid}-{aid}", f"u-{aid}", name, 1024)

    async def test_07_users_see_only_own_files_and_assignments(self):
        await self.add_assignment(STUDENT, 11, "3-laboratoriya ishi")
        await self.add_assignment(OTHER, 22, "3-laboratoriya ishi")
        mine = (await self.receive(STUDENT, 11)).upload
        self.assertIsNone(await upload_repo.get_upload(OTHER, mine.id), "begona fayl ochilmasin")
        self.assertEqual([u.id for u in await upload_repo.list_user_uploads(OTHER)], [])
        with self.assertRaises(us.UploadError):  # birovning topshirig'iga fayl biriktirib bo'lmaydi
            await self.receive(STUDENT, 22)
        self.assertIsNone(await us.get_own_assignment(STUDENT, 22))
        # Begona faylni tasdiqlash / tekshirish ham mumkin emas
        other = await repo.get_user(OTHER)
        self.assertEqual((await us.confirm_and_upload(other, mine.id, AsyncMock())).status, "denied")
        self.assertEqual((await us.check_on_estudy(other, mine.id)).status, "denied")

    async def test_08_course_and_lab_number_not_mixed(self):
        await self.add_assignment(STUDENT, 31, "3-laboratoriya ishi", course="Kompyuter tarmoqlari")
        await self.add_assignment(STUDENT, 32, "2-laboratoriya ishi", course="Kompyuter tarmoqlari")
        await self.add_assignment(STUDENT, 41, "3-laboratoriya ishi", course="Ma'lumotlar bazasi")
        course, items = await us.assignments_of_course_by_key(STUDENT, 31)
        self.assertEqual(course, "Kompyuter tarmoqlari")
        self.assertEqual(sorted(a.assign_id for a in items), [31, 32])
        up = (await self.receive(STUDENT, 31)).upload
        self.assertEqual((up.assign_id, up.course_name, up.work_number, up.kind),
                         (31, "Kompyuter tarmoqlari", "3", us.KIND_LAB))
        # Begona fan kaliti — hech narsa qaytmaydi
        await self.add_assignment(OTHER, 51, "1-laboratoriya ishi", course="Begona fan")
        self.assertEqual(await us.assignments_of_course_by_key(STUDENT, 51), (None, []))

    async def test_unknown_type_is_not_guessed(self):
        await self.add_assignment(STUDENT, 61, "Referat")
        a = await repo.get_assignment(STUDENT, 61)
        self.assertEqual(us.classify(a), us.KIND_OTHER)

    async def test_09_no_upload_without_confirmation(self):
        config.ESTUDY_UPLOAD_ENABLED = True
        await self.add_assignment(STUDENT, 11, "3-laboratoriya ishi")
        download = AsyncMock(return_value=b"data")
        with patch.object(us, "upload_file") as transport:
            up = (await self.receive(STUDENT, 11)).upload
            self.assertEqual(up.status, upload_repo.PENDING)
            transport.assert_not_called()
            download.assert_not_awaited()
            self.assertTrue(await us.cancel(STUDENT, up.id))  # bekor qilsa ham yuborilmaydi
            transport.assert_not_called()

    async def test_10_success_only_when_estudy_confirms(self):
        config.ESTUDY_UPLOAD_ENABLED = True
        await self.add_assignment(STUDENT, 11, "3-laboratoriya ishi")
        user = await repo.get_user(STUDENT)
        download = AsyncMock(return_value=b"data")
        # eStudy "qabul qildim" deydi, lekin topshirish holati qayta o'qilganda topshirilmagan
        with patch.object(us, "upload_file", return_value="ref1"):
            up = (await self.receive(STUDENT, 11)).upload
            r = await us.confirm_and_upload(user, up.id, download)
        self.assertEqual(r.status, upload_repo.FAILED, "tasdiqlanmagan yuklash muvaffaqiyat emas")
        # Endi eStudy holati "topshirilgan"
        FakeEstudy.submitted = {11}
        with patch.object(us, "upload_file", return_value="ref2"):
            up2 = (await self.receive(STUDENT, 11, "lab3_v2.pdf")).upload
            r2 = await us.confirm_and_upload(user, up2.id, download)
        self.assertEqual(r2.status, upload_repo.SUCCESS)
        self.assertTrue((await repo.get_assignment(STUDENT, 11)).submitted)

    async def test_10_upload_disabled_is_not_reported_as_success(self):
        await self.add_assignment(STUDENT, 11, "3-laboratoriya ishi")
        user = await repo.get_user(STUDENT)
        up = (await self.receive(STUDENT, 11)).upload
        r = await us.confirm_and_upload(user, up.id, AsyncMock())
        self.assertEqual(r.status, upload_repo.SAVED_MANUAL)
        self.assertEqual((await us.check_on_estudy(user, up.id)).status, "not_submitted")
        FakeEstudy.submitted = {11}  # talaba qo'lda yukladi
        self.assertEqual((await us.check_on_estudy(user, up.id)).status, upload_repo.SUCCESS)
        self.assertEqual((await upload_repo.get_upload(STUDENT, up.id)).status, upload_repo.SUCCESS)

    async def test_11_double_click_no_duplicates(self):
        config.ESTUDY_UPLOAD_ENABLED = True
        FakeEstudy.submitted = {11}
        await self.add_assignment(STUDENT, 11, "3-laboratoriya ishi")
        user = await repo.get_user(STUDENT)
        with patch.object(us, "upload_file", return_value="ref") as transport:
            up = (await self.receive(STUDENT, 11)).upload
            results = await asyncio.gather(
                us.confirm_and_upload(user, up.id, AsyncMock(return_value=b"d")),
                us.confirm_and_upload(user, up.id, AsyncMock(return_value=b"d")))
        self.assertEqual(transport.call_count, 1, "eStudy'ga faqat bir marta yuborilishi kerak")
        self.assertEqual(sorted(r.status for r in results)[-1], upload_repo.SUCCESS)
        # Bir xil topshiriqqa ikki fayl ketma-ket: tasdiqlanmagan eskisi bekor bo'ladi
        a = (await self.receive(STUDENT, 11, "a.pdf")).upload
        b = await self.receive(STUDENT, 11, "b.pdf")
        self.assertEqual((await upload_repo.get_upload(STUDENT, a.id)).status, upload_repo.CANCELLED)
        self.assertIsNotNone(b.previous, "avvalgi fayl haqida ogohlantirish bo'lishi kerak")

    async def test_file_validation(self):
        await self.add_assignment(STUDENT, 11, "3-laboratoriya ishi")
        with self.assertRaises(us.UploadError):
            await us.receive_file(STUDENT, 11, "f", "u", "virus.exe", 100)
        with self.assertRaises(us.UploadError):
            await us.receive_file(STUDENT, 11, "f", "u", "big.pdf", 50 * 1024 * 1024)

    async def test_12_independent_work_2h_followup(self):
        await self.add_assignment(STUDENT, 71, "Mustaqil ish №2", course="Falsafa", days=5)
        await self.add_assignment(STUDENT, 72, "4-laboratoriya ishi", days=5)
        user = await repo.get_user(STUDENT)
        send = AsyncMock(return_value=True)
        ind = (await self.receive(STUDENT, 71, "mi2.docx")).upload
        lab = (await self.receive(STUDENT, 72, "lab4.pdf")).upload
        await us.confirm_and_upload(user, ind.id, AsyncMock())
        await us.confirm_and_upload(user, lab.id, AsyncMock())
        with closing(sqlite3.connect(db.DB_PATH)) as c:
            rows = c.execute("SELECT assign_id, kind, due_at FROM scheduled_reminders").fetchall()
        self.assertEqual([(r[0], r[1]) for r in rows], [(71, us.INDEPENDENT_FOLLOWUP)],
                         "faqat mustaqil ish uchun rejalashtiriladi")
        due = datetime.fromisoformat(rows[0][2])
        self.assertAlmostEqual((due - datetime.now(timezone.utc)).total_seconds(), 7200, delta=60)

        self.assertEqual(await us.process_followups(send), 0, "2 soat o'tmaguncha yuborilmaydi")
        with closing(sqlite3.connect(db.DB_PATH)) as c, c:  # 2 soat o'tdi
            c.execute("UPDATE scheduled_reminders SET due_at = ?",
                      ((datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),))
        self.assertEqual(await us.process_followups(send), 1)
        self.assertIn("topshirilmagan", send.await_args.args[1])
        self.assertEqual(await us.process_followups(send), 0, "takror yuborilmaydi")

    async def test_14_restart_keeps_users_roles_files_and_scheduled(self):
        await self.add_assignment(STUDENT, 71, "Mustaqil ish №2", days=5)
        user = await repo.get_user(STUDENT)
        up = (await self.receive(STUDENT, 71, "mi.docx")).upload
        await us.confirm_and_upload(user, up.id, AsyncMock())
        await adm.grant_admin(SUPER, OTHER)
        await adm.set_block(SUPER, ADM, True)

        # "Qayta ishga tushish": xotira tozalanadi, baza qoladi, migratsiya qayta ishlaydi
        reset_locks()
        await db.init_db()
        self.assertEqual(await adm.role_of(OTHER), ADMIN)
        self.assertTrue(await adm.is_blocked(ADM))
        self.assertEqual((await upload_repo.get_upload(STUDENT, up.id)).status, upload_repo.SAVED_MANUAL)
        with closing(sqlite3.connect(db.DB_PATH)) as c, c:
            c.execute("UPDATE scheduled_reminders SET due_at = ?",
                      ((datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),))
        send = AsyncMock(return_value=True)
        self.assertEqual(await us.process_followups(send), 1, "rejalashtirilgan eslatma yo'qolmagan")

    async def test_15_upload_actions_audited(self):
        await self.add_assignment(STUDENT, 11, "3-laboratoriya ishi")
        up = (await self.receive(STUDENT, 11)).upload
        await us.confirm_and_upload(await repo.get_user(STUDENT), up.id, AsyncMock())
        self.assertIn("upload_confirm", await self.audit_actions())

    async def test_16_grades_of_other_user_not_accessible(self):
        """Baholar faqat talabaning o'z eStudy logini bilan olinadi; begona fan ID'si rad etiladi."""
        h._courses_cache.clear()
        own_courses = [(101, "Kompyuter tarmoqlari")]
        fetch_grades = AsyncMock(return_value=[])
        with patch.object(h, "fetch_courses", AsyncMock(return_value=own_courses)), \
                patch.object(h, "fetch_grades", fetch_grades):
            call = fake_call(STUDENT, "gr:999")  # boshqa talabaning fani (soxta callback)
            await h.grades_course(call)
            fetch_grades.assert_not_awaited()
            self.assertIn("topilmadi", call.message.edit_text.await_args.args[0])
            call = fake_call(STUDENT, "gr:101")
            await h.grades_course(call)
            used_user = fetch_grades.await_args.args[0]
            self.assertEqual(used_user.telegram_id, STUDENT, "faqat o'z akkaunti bilan")
        # Admin panelda boshqa talabaning baholarini ko'rish funksiyasi YO'Q (maxfiylik)
        self.assertFalse(any("grade" in name for name in dir(adm)))

    async def test_17_estudy_down_rest_still_works(self):
        await self.add_assignment(STUDENT, 11, "3-laboratoriya ishi", days=2)
        FakeEstudy.error = EstudyUnavailable("503")
        await jobs.sync_job()
        self.assertTrue((await repo.get_user(STUDENT)).is_active, "talaba o'chirilmaydi")
        # Ro'yxat, fayl qabul qilish, tasdiqlash va statistika eStudy'siz ishlaydi
        self.assertEqual([a.assign_id for a in await us.open_assignments(STUDENT)], [11])
        up = (await self.receive(STUDENT, 11)).upload
        r = await us.confirm_and_upload(await repo.get_user(STUDENT), up.id, AsyncMock())
        self.assertEqual(r.status, upload_repo.SAVED_MANUAL)
        self.assertIn("Statistika", await __import__("services.stats_service", fromlist=["x"]).build_stats_text())
        # eStudy'dagi holatni tekshirish — tushunarli javob, xato emas
        self.assertEqual((await us.check_on_estudy(await repo.get_user(STUDENT), up.id)).status, "unavailable")

    async def test_stats_are_real_counts(self):
        from services import stats_service
        await self.add_assignment(STUDENT, 11, "3-laboratoriya ishi")
        up = (await self.receive(STUDENT, 11)).upload
        await us.confirm_and_upload(await repo.get_user(STUDENT), up.id, AsyncMock())
        text = await stats_service.build_stats_text()
        self.assertIn("Telegram orqali qabul qilingan: 1", text)
        self.assertIn("eStudy'ga yuklangan (tasdiqlangan): 0", text)
        self.assertIn("Jami: 4", text)


class RemoveSubmissionTests(Base):
    async def _uploaded(self):
        config.ESTUDY_UPLOAD_ENABLED = True
        FakeEstudy.submitted = {11}
        await self.add_assignment(STUDENT, 11, "Amaliy mashg'ulot №11")
        user = await repo.get_user(STUDENT)
        with patch.object(us, "upload_file", return_value="ref"):
            up = (await us.receive_file(STUDENT, 11, "f", "u", "a.docx", 100)).upload
            r = await us.confirm_and_upload(user, up.id, AsyncMock(return_value=b"d"))
        self.assertEqual(r.status, upload_repo.SUCCESS)
        return user, up

    async def test_remove_only_when_estudy_confirms(self):
        user, up = await self._uploaded()
        # eStudy olib tashlamadi (holat hali "topshirilgan") — "bekor qilindi" deyilmaydi
        with patch.object(us, "remove_estudy_submission"):
            r = await us.remove_submission(user, up.id)
        self.assertEqual(r.status, "failed")
        self.assertEqual((await upload_repo.get_upload(STUDENT, up.id)).status, upload_repo.SUCCESS)
        # eStudy olib tashladi
        def really_remove(*a):
            FakeEstudy.submitted = set()
        with patch.object(us, "remove_estudy_submission", side_effect=really_remove):
            r = await us.remove_submission(user, up.id)
        self.assertEqual(r.status, upload_repo.REMOVED)
        self.assertFalse((await repo.get_assignment(STUDENT, 11)).submitted)
        self.assertIn("upload_removed", await self.audit_actions())

    async def test_remove_requires_owner_and_no_double(self):
        user, up = await self._uploaded()
        other = await repo.get_user(OTHER)
        with patch.object(us, "remove_estudy_submission") as t:
            self.assertEqual((await us.remove_submission(other, up.id)).status, "denied")
            t.assert_not_called()
        calls = []

        def really_remove(*a):
            calls.append(1)
            FakeEstudy.submitted = set()
        with patch.object(us, "remove_estudy_submission", side_effect=really_remove):
            results = await asyncio.gather(us.remove_submission(user, up.id), us.remove_submission(user, up.id))
        self.assertEqual(len(calls), 1, "ikki marta bosilsa ham bir marta")
        self.assertIn(upload_repo.REMOVED, [r.status for r in results])

    async def test_remove_asks_confirmation_first(self):
        _, up = await self._uploaded()
        with patch.object(us, "remove_estudy_submission") as t:
            call = fake_call(STUDENT, f"up:rm:{up.id}")
            import bot.upload_handlers as uh
            await uh.up_remove_ask(call)
            t.assert_not_called()  # faqat savol berildi
            self.assertIn("Rostdan ham", call.message.answer.await_args.args[0])

    async def test_remove_transport_uses_real_form(self):
        import httpx
        import estudy.uploader as up_mod
        confirm = ('<form method="get" action="https://estudy.iiau.uz/mod/assign/view.php"><input name="id" value="1832">'
                   '<input name="action" value="view"><button type="submit">Cancel</button></form>'
                   '<form method="post" action="https://estudy.iiau.uz/mod/assign/view.php"><input name="id" value="1832">'
                   '<input name="action" value="removesubmission"><input name="sesskey" value="SK">'
                   '<input name="userid" value="181"><button type="submit">Continue</button></form>')
        posts = []

        def handler(req):
            if req.url.path == "/login/index.php" and req.method == "GET":
                return httpx.Response(200, text='<input name="logintoken" value="t">')
            if req.url.path == "/login/index.php":
                return httpx.Response(303, headers={"location": "/my/"})
            if req.url.params.get("action") == "removesubmissionconfirm":
                return httpx.Response(200, text=confirm)
            if req.method == "POST":
                posts.append(req.content.decode())
                return httpx.Response(200, text="ok")
            return httpx.Response(200, text='"sesskey":"SK"')
        real = httpx.Client
        with patch("estudy.html_provider.httpx.Client",
                   lambda *a, **kw: real(*a, **{**kw, "transport": httpx.MockTransport(handler)})):
            up_mod.remove_submission("u", "p", "https://estudy.iiau.uz/mod/assign/view.php?id=1832")
        self.assertEqual(len(posts), 1)
        for f in ("id=1832", "action=removesubmission", "sesskey=SK", "userid=181"):
            self.assertIn(f, posts[0])


class SuperAdminOversightTests(Base):
    async def test_super_admin_sees_students_tasks_and_files(self):
        await self.add_assignment(STUDENT, 11, "3-laboratoriya ishi", days=2)
        await self.add_assignment(STUDENT, 12, "Mustaqil ish №1", days=20)
        await repo.upsert_assignment(STUDENT, 13, "Fan", "Eski lab", datetime.now(TZ) - timedelta(days=1),
                                     "u", False)
        await us.receive_file(STUDENT, 11, "f", "u", "lab.pdf", 100)
        g = await adm.view_user_assignments(SUPER, STUDENT)
        self.assertEqual([a.assign_id for a in g["active"]], [11])
        self.assertEqual([a.assign_id for a in g["later"]], [12])
        self.assertEqual([a.assign_id for a in g["overdue"]], [13])
        self.assertEqual(len(await adm.view_user_uploads(SUPER, STUDENT)), 1)
        rows = await adm.group_overview(SUPER)
        st = [r for r in rows if r["user"].telegram_id == STUDENT][0]
        self.assertEqual((st["active"], st["overdue"]), (1, 1))
        actions = await self.audit_actions()
        for a in ("view_assignments", "view_uploads", "view_group"):
            self.assertIn(a, actions, "boshqalarning ma'lumotini ko'rish auditga yozilishi kerak")

    async def test_admin_and_user_cannot_see_others(self):
        for actor in (ADM, STUDENT):
            for fn in (lambda: adm.view_user_assignments(actor, OTHER),
                       lambda: adm.view_user_uploads(actor, OTHER),
                       lambda: adm.group_overview(actor),
                       lambda: adm.set_user_notify(actor, OTHER, False),
                       lambda: adm.force_sync(actor, OTHER)):
                with self.assertRaises(PermissionDenied):
                    await fn()
        # Soxta callback ham ishlamaydi
        call = fake_call(ADM, f"adm:tasks:{OTHER}")
        await ah.admin_user_tasks(call)
        call.message.edit_text.assert_not_awaited()

    async def test_super_admin_controls_notify_and_sync(self):
        await adm.set_user_notify(SUPER, STUDENT, False)
        self.assertFalse((await repo.get_user(STUDENT)).notify)
        FakeEstudy.items = [assignment(77, in_days(2))]
        self.assertEqual(await adm.force_sync(SUPER, STUDENT), "ok")
        self.assertIn(77, await repo.get_all_assignments(STUDENT))
        self.assertEqual(self.sent, [], "bildirishnoma o'chiq — talabaga xabar ketmaydi")

    async def test_super_admin_adds_admin_by_id_even_unregistered(self):
        NEW = 5555
        with self.assertRaises(PermissionDenied):  # Admin qo'sha olmaydi
            await adm.add_admin_by_id(ADM, NEW)
        await adm.add_admin_by_id(SUPER, NEW)
        self.assertEqual(await adm.role_of(NEW), ADMIN)
        self.assertIn(NEW, [u.telegram_id for u in await adm.list_admins(SUPER)])
        self.assertNotIn(NEW, [u.telegram_id for u in await repo.get_all_users()],
                         "eStudy'ga ulanmagan — eStudy tekshiruvi ishlamaydi")
        # Keyin o'zi /start bilan ulansa — Admin roli saqlanadi
        await repo.add_user(NEW, "login5555", encrypt("p"))
        self.assertEqual(await adm.role_of(NEW), ADMIN)
        with self.assertRaises(PermissionDenied):
            await adm.list_admins(ADM)
        # Panel orqali: tasdiq -> bajarish
        call = fake_call(SUPER, "adm:do:grant:6666")
        await ah.admin_do(call)
        self.assertEqual(await adm.role_of(6666), ADMIN)
        self.assertIn("grant_admin", await self.audit_actions())

    async def test_no_password_in_admin_views(self):
        text, _ = await ah._user_card(SUPER, STUDENT)
        self.assertNotIn("login3000", text)
        self.assertNotIn((await repo.get_user(STUDENT)).encrypted_password, text)


class UploaderTransportTests(unittest.TestCase):
    """estudy/uploader.py — REAL eStudy'dagi forma tuzilmasi (2026-10-28, id=304) asosidagi mock."""
    EDIT_PAGE = """<script>M.cfg={"sesskey":"SK"}; var fp={"client_id":"6ae207afd3de7",
      "context":{"id":636},"repositories":{"5":{"id":"5","name":"Upload a file","type":"upload"}}};</script>
      <form method="post" action="https://estudy.iiau.uz/mod/assign/view.php" class="mform">
      <input type="hidden" name="lastmodified" value="1791435680"><input type="hidden" name="id" value="304">
      <input type="hidden" name="userid" value="181"><input type="hidden" name="action" value="savesubmission">
      <input type="hidden" name="sesskey" value="SK"><input type="hidden" name="_qf__mod_assign_submission_form" value="1">
      <input type="hidden" name="files_filemanager" value="104552450">
      <input type="submit" name="submitbutton" value="Save changes"><input type="submit" name="cancel" value="Cancel">
      </form>"""

    def run_upload(self, save, edit_page=None):
        import httpx
        import estudy.uploader as up_mod
        calls = []

        def handler(req):
            calls.append((req.method, req.url.path, dict(req.url.params), req.content))
            if req.url.path == "/login/index.php" and req.method == "GET":
                return httpx.Response(200, text='<input name="logintoken" value="t">')
            if req.url.path == "/login/index.php":
                return httpx.Response(303, headers={"location": "/my/"})
            if req.url.path == "/repository/repository_ajax.php":
                return httpx.Response(200, json={"id": 1, "file": "x"})
            if req.url.path == "/mod/assign/view.php" and req.url.params.get("action") == "editsubmission":
                return httpx.Response(200, text=edit_page or self.EDIT_PAGE)
            if req.url.path == "/mod/assign/view.php" and req.method == "POST":
                return httpx.Response(303, headers={"location": "/mod/assign/view.php?id=304"})
            return httpx.Response(200, text='"sesskey":"SK" <p>view</p>')

        real_client = httpx.Client

        def mock_client(*a, **kw):
            kw["transport"] = httpx.MockTransport(handler)
            return real_client(*a, **kw)

        with patch("estudy.html_provider.httpx.Client", mock_client):
            ref = up_mod.upload_file("u", "p", "https://estudy.iiau.uz/mod/assign/view.php?id=304",
                                     "lab6.docx", b"DATA", save=save)
        return ref, calls

    def test_draft_only_does_not_save(self):
        ref, calls = self.run_upload(save=False)
        self.assertEqual(ref, "draft:104552450")
        posts = [c for c in calls if c[0] == "POST" and c[1] == "/mod/assign/view.php"]
        self.assertEqual(posts, [], "save=False — topshiriq saqlanmasligi kerak")
        repo_call = [c for c in calls if c[1] == "/repository/repository_ajax.php"][0]
        body = repo_call[3]
        for part in (b'name="repo_id"\r\n\r\n5', b'name="itemid"\r\n\r\n104552450', b'name="ctx_id"\r\n\r\n636',
                     b'filename="lab6.docx"', b"DATA"):
            self.assertIn(part, body)

    def test_save_posts_real_form_fields(self):
        _, calls = self.run_upload(save=True)
        post = [c for c in calls if c[0] == "POST" and c[1] == "/mod/assign/view.php"][0]
        body = post[3].decode()
        for field in ("id=304", "action=savesubmission", "files_filemanager=104552450",
                      "lastmodified=1791435680", "_qf__mod_assign_submission_form=1", "sesskey=SK"):
            self.assertIn(field, body)
        self.assertNotIn("cancel=", body, "Cancel tugmasi yuborilmasligi kerak")

    def test_wrong_assignment_form_rejected(self):
        from estudy.uploader import UploadNotAvailable
        with self.assertRaises(UploadNotAvailable):
            self.run_upload(save=True, edit_page=self.EDIT_PAGE.replace('value="304"', 'value="999"'))
        with self.assertRaises(UploadNotAvailable):  # fayl maydoni yo'q (muddat tugagan va h.k.)
            self.run_upload(save=True, edit_page="<p>Submissions closed</p>")


if __name__ == "__main__":
    unittest.main(verbosity=2)
