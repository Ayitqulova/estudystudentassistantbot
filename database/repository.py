import aiosqlite
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Optional

from database.db import get_db_path
from utils.logger import get_logger

logger = get_logger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect():
    # timeout: bir nechta talaba parallel yozganda "database is locked" bo'lmasligi uchun kutadi
    return aiosqlite.connect(get_db_path(), timeout=30)


@dataclass
class User:
    telegram_id: int
    estudy_login: str
    encrypted_password: str
    is_active: bool
    notify: bool = True  # avtomatik xabar va eslatmalar yoqilganmi
    role: str = "user"   # 'user' | 'admin' (Super Admin faqat config.SUPER_ADMIN_ID orqali)
    is_blocked: bool = False
    username: str = ""
    full_name: str = ""
    created_at: str = ""
    last_active_at: Optional[str] = None


@dataclass
class UserAssignment:
    telegram_id: int
    assign_id: int
    course_name: str
    title: str
    deadline: datetime
    url: str
    submitted: bool
    independent: bool = False
    first_seen_at: Optional[datetime] = None  # bot vazifani birinchi ko'rgan vaqt
    new_notified: bool = False  # "yangi vazifa" xabari yuborilganmi
    in_window: bool = True      # eStudy javobida bormi


# ---------- Foydalanuvchilar ----------

async def add_user(telegram_id: int, estudy_login: str, encrypted_password: str):
    """Talabani qo'shadi. Agar avval bo'lsa, login/parolini yangilaydi."""
    async with _connect() as db:
        await db.execute(
            """
            INSERT INTO users (telegram_id, estudy_login, encrypted_password, created_at, is_active)
            VALUES (?, ?, ?, ?, 1)
            ON CONFLICT(telegram_id) DO UPDATE SET
                estudy_login = excluded.estudy_login,
                encrypted_password = excluded.encrypted_password,
                is_active = 1
            """,
            (telegram_id, estudy_login, encrypted_password, _now()),
        )
        await db.commit()


async def remove_user(telegram_id: int):
    """/logout: talabaning parolini, vazifalarini va eslatma tarixini to'liq o'chiradi."""
    async with _connect() as db:
        await db.execute("PRAGMA foreign_keys = ON")
        await db.execute("DELETE FROM sent_reminders WHERE telegram_id = ?", (telegram_id,))
        await db.execute("DELETE FROM user_assignments WHERE telegram_id = ?", (telegram_id,))
        await db.execute("DELETE FROM users WHERE telegram_id = ?", (telegram_id,))
        await db.commit()


_USER_COLUMNS = ("telegram_id, estudy_login, encrypted_password, is_active, notify, "
                 "role, is_blocked, username, full_name, created_at, last_active_at")


def _row_to_user(r) -> User:
    return User(r[0], r[1], r[2], bool(r[3]), bool(r[4]),
                r[5] or "user", bool(r[6]), r[7] or "", r[8] or "", r[9] or "", r[10])


async def get_user(telegram_id: int) -> Optional[User]:
    async with _connect() as db:
        cur = await db.execute(
            f"SELECT {_USER_COLUMNS} FROM users WHERE telegram_id = ?", (telegram_id,)
        )
        row = await cur.fetchone()
    return _row_to_user(row) if row else None


async def get_all_users() -> List[User]:
    """Faqat faol va bloklanmagan talabalar (avtomatik tekshiruv shular uchun)."""
    async with _connect() as db:
        cur = await db.execute(
            f"SELECT {_USER_COLUMNS} FROM users WHERE is_active = 1 AND is_blocked = 0")
        rows = await cur.fetchall()
    return [_row_to_user(r) for r in rows]


async def set_notify(telegram_id: int, enabled: bool):
    """Talabaning bildirishnoma sozlamasini saqlaydi. Vazifalarga ta'sir qilmaydi."""
    async with _connect() as db:
        await db.execute(
            "UPDATE users SET notify = ? WHERE telegram_id = ?", (int(enabled), telegram_id)
        )
        await db.commit()


async def deactivate_user(telegram_id: int) -> bool:
    """Parol xato bo'lib qolsa (talaba eStudy parolini o'zgartirgan) yoki
    bot bloklansa, tekshiruvni to'xtatadi. Ma'lumot o'chmaydi.
    True — talaba hozir faol edi va o'chirildi; False — allaqachon o'chirilgan edi."""
    async with _connect() as db:
        cur = await db.execute(
            "UPDATE users SET is_active = 0 WHERE telegram_id = ? AND is_active = 1", (telegram_id,)
        )
        await db.commit()
        return cur.rowcount > 0


# ---------- Vazifalar ----------

async def upsert_assignment(
    telegram_id: int,
    assign_id: int,
    course_name: str,
    title: str,
    deadline: datetime,
    url: str,
    submitted: bool,
    independent: bool = False,
) -> bool:
    """Vazifani saqlaydi yoki yangilaydi (dublikat bo'lmaydi: kalit telegram_id + assign_id).
    True qaytaradi, agar vazifa shu talaba uchun YANGI bo'lsa."""
    async with _connect() as db:
        cur = await db.execute(
            "SELECT deadline FROM user_assignments WHERE telegram_id = ? AND assign_id = ?",
            (telegram_id, assign_id),
        )
        old = await cur.fetchone()
        is_new = old is None

        # Muddat o'zgargan bo'lsa, eski eslatma belgisini o'chiramiz,
        # shunda yangi muddat uchun eslatma yana yuboriladi
        if not is_new and datetime.fromisoformat(old[0]) != deadline:
            await db.execute(
                "DELETE FROM sent_reminders WHERE telegram_id = ? AND assign_id = ?",
                (telegram_id, assign_id),
            )
            logger.info(f"{telegram_id}: vazifa {assign_id} muddati o'zgardi "
                        f"({old[0]} -> {deadline.isoformat()})")

        if is_new:
            await db.execute(
                """
                INSERT INTO user_assignments
                    (telegram_id, assign_id, course_name, title, deadline, url, submitted,
                     first_seen_at, independent, last_checked_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (telegram_id, assign_id, course_name, title,
                 deadline.isoformat(), url, int(submitted), _now(), int(independent), _now()),
            )
        else:
            await db.execute(
                """
                UPDATE user_assignments
                SET course_name = ?, title = ?, deadline = ?, url = ?, submitted = ?,
                    independent = ?, in_window = 1, last_checked_at = ?
                WHERE telegram_id = ? AND assign_id = ?
                """,
                (course_name, title, deadline.isoformat(), url,
                 int(submitted), int(independent), _now(), telegram_id, assign_id),
            )
        await db.commit()
    return is_new


async def mark_submitted(telegram_id: int, assign_id: int, submitted: bool = True):
    async with _connect() as db:
        await db.execute(
            "UPDATE user_assignments SET submitted = ? WHERE telegram_id = ? AND assign_id = ?",
            (int(submitted), telegram_id, assign_id),
        )
        await db.commit()


async def mark_out_of_window(telegram_id: int, assign_ids: List[int]):
    """eStudy javobidan chiqib ketgan vazifalar: eski muddat endi ishonchli emas.
    Vazifa qaytib kelsa, upsert_assignment uni yana faol qiladi."""
    async with _connect() as db:
        await db.executemany(
            "UPDATE user_assignments SET in_window = 0 WHERE telegram_id = ? AND assign_id = ?",
            [(telegram_id, i) for i in assign_ids],
        )
        await db.commit()


async def mark_new_notified(telegram_id: int, assign_ids: List[int]):
    """"Yangi vazifa" xabari yuborildi (yoki yuborish kerak emas) — qayta yuborilmaydi."""
    async with _connect() as db:
        await db.executemany(
            "UPDATE user_assignments SET new_notified = 1 WHERE telegram_id = ? AND assign_id = ?",
            [(telegram_id, i) for i in assign_ids],
        )
        await db.commit()


_ASSIGNMENT_COLUMNS = ("telegram_id, assign_id, course_name, title, deadline, url, submitted, "
                       "independent, first_seen_at, new_notified, in_window")


def _row_to_assignment(r) -> UserAssignment:
    return UserAssignment(
        telegram_id=r[0], assign_id=r[1], course_name=r[2], title=r[3],
        deadline=datetime.fromisoformat(r[4]), url=r[5], submitted=bool(r[6]),
        independent=bool(r[7]), first_seen_at=datetime.fromisoformat(r[8]),
        new_notified=bool(r[9]), in_window=bool(r[10]),
    )


async def get_pending_assignments(telegram_id: int) -> List[UserAssignment]:
    """Talabaning topshirmagan vazifalari (muddati o'tgan, faol oynada yoki uzoq muddatli).
    eStudy javobidan chiqib ketgan (muddati noma'lum) vazifalar kirmaydi.
    Faol oyna (7 kun) bo'yicha saralash chaqiruvchida: utils.timeutils.is_active."""
    async with _connect() as db:
        cur = await db.execute(
            f"""
            SELECT {_ASSIGNMENT_COLUMNS}
            FROM user_assignments
            WHERE telegram_id = ? AND submitted = 0 AND in_window = 1
            ORDER BY deadline
            """,
            (telegram_id,),
        )
        rows = await cur.fetchall()
    return [_row_to_assignment(r) for r in rows]


async def get_assignment(telegram_id: int, assign_id: int) -> Optional[UserAssignment]:
    async with _connect() as db:
        cur = await db.execute(
            f"SELECT {_ASSIGNMENT_COLUMNS} FROM user_assignments "
            "WHERE telegram_id = ? AND assign_id = ?",
            (telegram_id, assign_id),
        )
        row = await cur.fetchone()
    return _row_to_assignment(row) if row else None


async def get_all_assignments(telegram_id: int) -> Dict[int, UserAssignment]:
    """Talabaning bazadagi barcha vazifalari: {assign_id: vazifa} (bitta so'rovda)."""
    async with _connect() as db:
        cur = await db.execute(
            f"SELECT {_ASSIGNMENT_COLUMNS} FROM user_assignments WHERE telegram_id = ?",
            (telegram_id,),
        )
        rows = await cur.fetchall()
    return {r[1]: _row_to_assignment(r) for r in rows}


# ---------- Eslatmalar ----------

async def is_reminder_sent(telegram_id: int, assign_id: int, reminder_type: str) -> bool:
    async with _connect() as db:
        cur = await db.execute(
            "SELECT 1 FROM sent_reminders "
            "WHERE telegram_id = ? AND assign_id = ? AND reminder_type = ?",
            (telegram_id, assign_id, reminder_type),
        )
        return await cur.fetchone() is not None


async def mark_reminder_sent(telegram_id: int, assign_id: int, reminder_type: str):
    async with _connect() as db:
        await db.execute(
            """
            INSERT OR IGNORE INTO sent_reminders (telegram_id, assign_id, reminder_type, sent_at)
            VALUES (?, ?, ?, ?)
            """,
            (telegram_id, assign_id, reminder_type, _now()),
        )
        await db.commit()