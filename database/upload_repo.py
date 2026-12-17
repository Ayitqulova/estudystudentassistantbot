"""Telegram orqali qabul qilingan fayllar (uploads) va rejalashtirilgan bir martalik eslatmalar."""
from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional

from database.repository import _connect, _now

# Yuklash holatlari
PENDING = "pending"            # fayl qabul qilindi, foydalanuvchi tasdig'i kutilmoqda
CONFIRMED = "confirmed"        # foydalanuvchi "eStudy'ga yuklash"ni bosdi
UPLOADING = "uploading"        # eStudy'ga yuklanmoqda
SUCCESS = "success"            # eStudy faylni qabul qilgani TASDIQLANDI
FAILED = "failed"              # xato (sababi error ustunida)
RETRY = "retry"                # vaqtinchalik xato — qayta urinish mumkin
SAVED_MANUAL = "saved_manual"  # avtomatik yuklash o'chiq: fayl saqlandi, qo'lda yuklash kerak
CANCELLED = "cancelled"        # foydalanuvchi bekor qildi yoki yangi fayl bilan almashtirildi
REMOVING = "removing"          # eStudy'dagi topshirish bekor qilinmoqda
REMOVED = "removed"            # eStudy'dagi topshirish bekor qilingani TASDIQLANDI

STATUS_LABELS = {
    PENDING: "⏳ tasdiq kutilmoqda", CONFIRMED: "✔️ tasdiqlangan", UPLOADING: "⬆️ yuklanmoqda",
    SUCCESS: "✅ eStudy'da topshirilgan", FAILED: "❌ xato", RETRY: "🔁 qayta urinish kerak",
    SAVED_MANUAL: "📥 saqlandi, eStudy'ga qo'lda yuklash kerak", CANCELLED: "🚫 bekor qilingan",
    REMOVING: "⏳ eStudy'dan olib tashlanmoqda", REMOVED: "🗑 eStudy'dan olib tashlangan",
}
OPEN_STATUSES = (PENDING, CONFIRMED, UPLOADING, RETRY, SAVED_MANUAL, SUCCESS)

_COLUMNS = ("id, telegram_id, assign_id, course_name, title, kind, work_number, file_id, "
            "file_unique_id, file_name, file_size, status, attempts, estudy_ref, error, "
            "created_at, updated_at")


@dataclass
class Upload:
    id: int
    telegram_id: int
    assign_id: int
    course_name: str
    title: str
    kind: str
    work_number: str
    file_id: str
    file_unique_id: str
    file_name: str
    file_size: int
    status: str
    attempts: int
    estudy_ref: str
    error: str
    created_at: str
    updated_at: str


def _row(r) -> Upload:
    return Upload(*r)


async def create_upload(telegram_id: int, assign_id: int, course_name: str, title: str, kind: str,
                        work_number: str, file_id: str, file_unique_id: str, file_name: str,
                        file_size: int) -> Upload:
    async with _connect() as db:
        # Shu topshiriq uchun tasdiqlanmagan eski fayl bo'lsa — bekor qilinadi (bittasi qoladi)
        await db.execute(
            "UPDATE uploads SET status = ?, updated_at = ? WHERE telegram_id = ? AND assign_id = ? "
            "AND status = ?", (CANCELLED, _now(), telegram_id, assign_id, PENDING))
        cur = await db.execute(
            "INSERT INTO uploads (telegram_id, assign_id, course_name, title, kind, work_number, "
            "file_id, file_unique_id, file_name, file_size, status, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (telegram_id, assign_id, course_name, title, kind, work_number, file_id,
             file_unique_id, file_name, file_size, PENDING, _now(), _now()))
        await db.commit()
        upload_id = cur.lastrowid
    return await get_upload(telegram_id, upload_id)


async def get_upload(telegram_id: int, upload_id: int) -> Optional[Upload]:
    """Faqat egasining fayli qaytadi — boshqa foydalanuvchining fayliga kirib bo'lmaydi."""
    async with _connect() as db:
        cur = await db.execute(f"SELECT {_COLUMNS} FROM uploads WHERE id = ? AND telegram_id = ?",
                               (upload_id, telegram_id))
        r = await cur.fetchone()
    return _row(r) if r else None


async def transition(telegram_id: int, upload_id: int, from_statuses: tuple, to_status: str,
                     error: str = "", estudy_ref: str = "", count_attempt: bool = False) -> bool:
    """Holatni ATOMIK o'zgartiradi: faqat hozirgi holat from_statuses ichida bo'lsa.
    Ikki marta bosish yoki parallel so'rovda faqat bittasi muvaffaqiyatli bo'ladi."""
    marks = ",".join("?" * len(from_statuses))
    async with _connect() as db:
        cur = await db.execute(
            f"UPDATE uploads SET status = ?, error = ?, estudy_ref = CASE WHEN ? = '' "
            f"THEN estudy_ref ELSE ? END, attempts = attempts + ?, updated_at = ? "
            f"WHERE id = ? AND telegram_id = ? AND status IN ({marks})",
            (to_status, error[:300], estudy_ref, estudy_ref, int(count_attempt), _now(),
             upload_id, telegram_id, *from_statuses))
        await db.commit()
        return cur.rowcount == 1


async def latest_open_upload(telegram_id: int, assign_id: int, exclude_id: int = 0) -> Optional[Upload]:
    """Shu topshiriq uchun avval yuborilgan (bekor qilinmagan) eng oxirgi fayl."""
    marks = ",".join("?" * len(OPEN_STATUSES))
    async with _connect() as db:
        cur = await db.execute(
            f"SELECT {_COLUMNS} FROM uploads WHERE telegram_id = ? AND assign_id = ? AND id != ? "
            f"AND status IN ({marks}) ORDER BY id DESC LIMIT 1",
            (telegram_id, assign_id, exclude_id, *OPEN_STATUSES))
        r = await cur.fetchone()
    return _row(r) if r else None


async def list_user_uploads(telegram_id: int, limit: int = 10) -> List[Upload]:
    async with _connect() as db:
        cur = await db.execute(
            f"SELECT {_COLUMNS} FROM uploads WHERE telegram_id = ? AND status != ? "
            "ORDER BY id DESC LIMIT ?", (telegram_id, CANCELLED, limit))
        rows = await cur.fetchall()
    return [_row(r) for r in rows]


async def user_counts(telegram_id: int) -> tuple[int, int]:
    """(bazadagi vazifalar soni, yuborilgan fayllar soni) — admin kartasi uchun."""
    async with _connect() as db:
        cur = await db.execute("SELECT COUNT(*) FROM user_assignments WHERE telegram_id = ?", (telegram_id,))
        a = (await cur.fetchone())[0]
        cur = await db.execute("SELECT COUNT(*) FROM uploads WHERE telegram_id = ? AND status != ?",
                               (telegram_id, CANCELLED))
        u = (await cur.fetchone())[0]
    return a, u


async def build_uploads_overview() -> str:
    """Admin uchun: holatlar bo'yicha sonlar va oxirgi 8 ta urinish (fayl mazmuni yo'q)."""
    async with _connect() as db:
        cur = await db.execute("SELECT status, COUNT(*) FROM uploads GROUP BY status")
        counts = dict(await cur.fetchall())
        cur = await db.execute(
            "SELECT telegram_id, course_name, title, status, updated_at, error FROM uploads "
            "WHERE status != ? ORDER BY id DESC LIMIT 8", (CANCELLED,))
        recent = await cur.fetchall()
    from html import escape
    from utils.timeutils import format_local
    lines = ["📤 <b>Fayl yuklashlar</b>", ""]
    if not counts:
        return "📤 Hali fayl yuborilmagan."
    for status, n in counts.items():
        lines.append(f"{STATUS_LABELS.get(status, status)}: {n}")
    lines += ["", "<b>Oxirgilari</b>"]
    for tid, course, title, status, updated, error in recent:
        lines.append(f"<code>{tid}</code> {escape(course[:25])} — {escape(title[:30])}: "
                     f"{STATUS_LABELS.get(status, status)} ({format_local(datetime.fromisoformat(updated))})"
                     + (f"\n   {escape(error[:80])}" if error else ""))
    return "\n".join(lines)


# ---------- Rejalashtirilgan bir martalik eslatmalar ----------

async def schedule_reminder(telegram_id: int, assign_id: int, kind: str, due_at: datetime,
                            upload_id: int) -> bool:
    """Bir xil (talaba, vazifa, tur, fayl) uchun faqat bitta yozuv — takror rejalashtirilmaydi."""
    async with _connect() as db:
        cur = await db.execute(
            "INSERT OR IGNORE INTO scheduled_reminders (telegram_id, assign_id, kind, due_at, upload_id) "
            "VALUES (?, ?, ?, ?, ?)", (telegram_id, assign_id, kind, due_at.isoformat(), upload_id))
        await db.commit()
        return cur.rowcount == 1


async def due_scheduled(now: datetime) -> list:
    async with _connect() as db:
        cur = await db.execute(
            "SELECT id, telegram_id, assign_id, kind, upload_id FROM scheduled_reminders "
            "WHERE sent_at IS NULL AND due_at <= ? ORDER BY due_at", (now.isoformat(),))
        return await cur.fetchall()


async def cancel_scheduled_for_upload(telegram_id: int, upload_id: int):
    """Topshirish bekor qilinsa — unga bog'liq rejalashtirilgan eslatma ham bekor bo'ladi."""
    async with _connect() as db:
        await db.execute(
            "UPDATE scheduled_reminders SET sent_at = ? WHERE telegram_id = ? AND upload_id = ? "
            "AND sent_at IS NULL", ("cancelled:" + _now(), telegram_id, upload_id))
        await db.commit()


async def mark_scheduled_sent(reminder_id: int) -> bool:
    async with _connect() as db:
        cur = await db.execute("UPDATE scheduled_reminders SET sent_at = ? WHERE id = ? AND sent_at IS NULL",
                               (_now(), reminder_id))
        await db.commit()
        return cur.rowcount == 1
