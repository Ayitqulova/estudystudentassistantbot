"""Super Admin / Admin statistikasi. Faqat bazadagi HAQIQIY hodisalar sanaladi —
hodisa yozila boshlangan paytdan oldingi davr uchun taxminiy son qo'yilmaydi."""
import time
from datetime import datetime, timedelta, timezone
from html import escape

from database import admin_repo
from utils.timeutils import format_local

# events.kind qiymatlari (bitta joyda — xato yozilmasin)
EV_SYNC_OK = "sync_ok"                 # talaba uchun eStudy tekshiruvi muvaffaqiyatli
EV_SYNC_SITE_ERROR = "sync_unavailable"  # sayt/internet ishlamadi
EV_SYNC_AUTH_ERROR = "sync_bad_login"    # eStudy login/parol rad etildi
EV_SYNC_ERROR = "sync_error"           # kutilmagan xato
EV_NEW_ASSIGNMENT = "new_assignment"   # faol oynada yangi vazifa topildi (xabar yuborildi)
EV_REMINDER_SENT = "reminder_sent"     # muddat eslatmasi yuborildi
EV_FILE_RECEIVED = "file_received"     # Telegram orqali fayl qabul qilindi
EV_UPLOAD_OK = "upload_ok"             # eStudy faylni qabul qilgani TASDIQLANDI
EV_UPLOAD_FAIL = "upload_fail"         # yuklash xatosi
EV_UPLOAD_MANUAL = "upload_manual"     # avtomatik yuklash o'chiq — qo'lda yuklash ko'rsatmasi berildi

ERROR_KINDS = (EV_SYNC_SITE_ERROR, EV_SYNC_AUTH_ERROR, EV_SYNC_ERROR, EV_UPLOAD_FAIL)

KV_LAST_SYNC_OK = "last_successful_sync"
KV_LAST_SYNC_RUN = "last_sync_run"
KV_STATS_SINCE = "stats_since"

STARTED_AT = time.time()
_next_sync_time = None  # scheduler'dan olinadi (main.py da o'rnatiladi)


def set_scheduler(scheduler):
    global _next_sync_time

    def _get():
        job = scheduler.get_job("sync_job")
        return job.next_run_time if job else None
    _next_sync_time = _get


async def ensure_stats_since():
    if not await admin_repo.kv_get(KV_STATS_SINCE):
        await admin_repo.kv_set(KV_STATS_SINCE, datetime.now(timezone.utc).isoformat())


def _fmt_iso(value) -> str:
    if not value:
        return "hali yo'q"
    return format_local(datetime.fromisoformat(value) if isinstance(value, str) else value)


async def build_stats_text() -> str:
    now = datetime.now(timezone.utc)
    users = await admin_repo.user_counts(now)
    day = now - timedelta(days=1)
    c = admin_repo.count_events
    since = await admin_repo.kv_get(KV_STATS_SINCE)

    lines = [
        "📊 <b>Statistika</b>",
        "",
        "<b>Foydalanuvchilar</b>",
        f"Jami: {users['total']}  (eStudy ulangan: {users['estudy_connected']})",
        f"Bugun ro'yxatdan o'tgan: {users['registered_today']}",
        f"Oxirgi 7 kunda faol: {users['active_7d']}",
        "   <i>(faol = 7 kun ichida botga xabar yozgan yoki tugma bosgan)</i>",
        f"Adminlar: {users['admins']}, bloklangan: {users['blocked']}, "
        f"bildirishnoma o'chiq: {users['notify_off']}",
        "",
        f"<b>eStudy</b> (24 soat / jami)",
        f"Tekshiruvlar (muvaffaqiyatli): {await c(EV_SYNC_OK, day)} / {await c(EV_SYNC_OK)}",
        f"Yangi topilgan vazifalar: {await c(EV_NEW_ASSIGNMENT, day)} / {await c(EV_NEW_ASSIGNMENT)}",
        f"Sayt/internet xatolari: {await c(EV_SYNC_SITE_ERROR, day)} / {await c(EV_SYNC_SITE_ERROR)}",
        f"Login xatolari: {await c(EV_SYNC_AUTH_ERROR, day)} / {await c(EV_SYNC_AUTH_ERROR)}",
        f"Boshqa xatolar: {await c(EV_SYNC_ERROR, day)} / {await c(EV_SYNC_ERROR)}",
        "",
        "<b>Fayllar</b> (jami)",
        f"Telegram orqali qabul qilingan: {await c(EV_FILE_RECEIVED)}",
        f"eStudy'ga yuklangan (tasdiqlangan): {await c(EV_UPLOAD_OK)}",
        f"Muvaffaqiyatsiz: {await c(EV_UPLOAD_FAIL)}",
        f"Qo'lda yuklash ko'rsatmasi berilgan: {await c(EV_UPLOAD_MANUAL)}",
        "",
        f"<b>Eslatmalar</b>: jami {await admin_repo.reminders_sent_total()}, "
        f"24 soatda {await c(EV_REMINDER_SENT, day)}",
        "",
        f"<i>Hodisalar hisobi boshlangan: {_fmt_iso(since)}</i>",
    ]
    return "\n".join(lines)


async def build_status_text() -> str:
    uptime = int(time.time() - STARTED_AT)
    next_run = _next_sync_time() if _next_sync_time else None
    lines = [
        "🟢 <b>Bot holati</b>",
        "",
        f"Ishlayapti: {uptime // 3600} soat {uptime % 3600 // 60} daqiqa",
        f"Oxirgi eStudy tekshiruvi: {_fmt_iso(await admin_repo.kv_get(KV_LAST_SYNC_RUN))}",
        f"Oxirgi muvaffaqiyatli tekshiruv: {_fmt_iso(await admin_repo.kv_get(KV_LAST_SYNC_OK))}",
        f"Navbatdagi tekshiruv: {_fmt_iso(next_run)}",
    ]
    return "\n".join(lines)


async def build_errors_text() -> str:
    rows = await admin_repo.recent_events(ERROR_KINDS, limit=10)
    names = {EV_SYNC_SITE_ERROR: "🌐 sayt", EV_SYNC_AUTH_ERROR: "🔑 login",
             EV_SYNC_ERROR: "⚠️ xato", EV_UPLOAD_FAIL: "📤 yuklash"}
    if not rows:
        return "✅ Oxirgi xatolar yo'q."
    lines = ["⚠️ <b>Oxirgi xatolar</b>", ""]
    for at, kind, tid, details in rows:
        lines.append(f"{_fmt_iso(at)} — {names.get(kind, kind)} — <code>{tid or '-'}</code>"
                     + (f"\n   {escape(details[:120])}" if details else ""))
    lines.append("\nBatafsil: serverdagi logs/bot.log")
    return "\n".join(lines)


async def build_audit_text() -> str:
    rows = await admin_repo.recent_audit(15)
    if not rows:
        return "Audit jurnali bo'sh."
    names = {"grant_admin": "Admin tayinladi", "revoke_admin": "Admin huquqini oldi",
             "block": "blokladi", "unblock": "blokdan chiqardi", "register": "ro'yxatdan o'tdi",
             "logout": "ma'lumotlarini o'chirdi", "upload_confirm": "yuklashni tasdiqladi",
             "upload_result": "yuklash natijasi", "upload_replace": "faylni almashtirdi",
             "upload_removed": "eStudy'dagi topshirishni bekor qildi",
             "view_assignments": "vazifalarini ko'rdi", "view_uploads": "fayllarini ko'rdi",
             "view_group": "guruh holatini ko'rdi", "notify_on": "bildirishnomasini yoqdi",
             "notify_off": "bildirishnomasini o'chirdi", "force_sync": "eStudy tekshiruvini boshladi"}
    lines = ["📜 <b>Audit jurnali</b> (oxirgi 15)", ""]
    for at, actor, action, target, details in rows:
        lines.append(f"{_fmt_iso(at)} — <code>{actor}</code> {names.get(action, action)}"
                     + (f" → <code>{target}</code>" if target and target != actor else "")
                     + (f" ({escape(details[:80])})" if details else ""))
    return "\n".join(lines)
