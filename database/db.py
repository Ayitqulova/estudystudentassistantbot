import os
import sqlite3
from datetime import datetime

import aiosqlite

from config import config
from utils.logger import get_logger

logger = get_logger(__name__)

# Testlar va serverda boshqa yo'l berish mumkin (.env: DB_PATH)
DB_PATH = config.DB_PATH

# Talabalar: har kim bir marta ro'yxatdan o'tadi
CREATE_USERS_TABLE = """
CREATE TABLE IF NOT EXISTS users (
    telegram_id INTEGER PRIMARY KEY,
    estudy_login TEXT NOT NULL,
    encrypted_password TEXT NOT NULL,
    created_at TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,
    notify INTEGER NOT NULL DEFAULT 1
);
"""

# Har bir talabaning vazifalari alohida (chunki topshirilganlik holati har kimda boshqa).
# Barqaror identifikator: (telegram_id, assign_id) — assign_id eStudy'dagi vazifa raqami (cmid).
CREATE_USER_ASSIGNMENTS_TABLE = """
CREATE TABLE IF NOT EXISTS user_assignments (
    telegram_id INTEGER NOT NULL,
    assign_id INTEGER NOT NULL,
    course_name TEXT NOT NULL,
    title TEXT NOT NULL,
    deadline TEXT NOT NULL,
    url TEXT DEFAULT '',
    submitted INTEGER NOT NULL DEFAULT 0,
    first_seen_at TEXT NOT NULL,
    in_window INTEGER NOT NULL DEFAULT 1,
    independent INTEGER NOT NULL DEFAULT 0,
    new_notified INTEGER NOT NULL DEFAULT 0,
    last_checked_at TEXT,
    PRIMARY KEY (telegram_id, assign_id),
    FOREIGN KEY (telegram_id) REFERENCES users(telegram_id) ON DELETE CASCADE
);
"""

# Qaysi talabaga qaysi vazifa uchun qaysi eslatma yuborilgan
CREATE_SENT_REMINDERS_TABLE = """
CREATE TABLE IF NOT EXISTS sent_reminders (
    telegram_id INTEGER NOT NULL,
    assign_id INTEGER NOT NULL,
    reminder_type TEXT NOT NULL,
    sent_at TEXT NOT NULL,
    UNIQUE(telegram_id, assign_id, reminder_type)
);
"""

# Muhim boshqaruv amallari jurnali (kim, qachon, kimga nima qildi)
CREATE_AUDIT_LOG_TABLE = """
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    actor_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    target_id INTEGER,
    details TEXT DEFAULT ''
);
"""

# Statistika uchun hodisalar (tekshiruvlar, xatolar, fayllar, eslatmalar) — faqat haqiqiy voqealar
CREATE_EVENTS_TABLE = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    kind TEXT NOT NULL,
    telegram_id INTEGER,
    details TEXT DEFAULT ''
);
"""

# Kalit-qiymat: oxirgi muvaffaqiyatli tekshiruv vaqti va h.k.
CREATE_KV_TABLE = """
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

# Telegram orqali qabul qilingan fayllar va eStudy'ga yuklash urinishlari.
# Fayl o'zi saqlanmaydi — faqat Telegram file_id (nusxalar yig'ilib qolmasin).
# status: pending -> confirmed -> uploading -> success | failed | retry | saved_manual | cancelled
CREATE_UPLOADS_TABLE = """
CREATE TABLE IF NOT EXISTS uploads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id INTEGER NOT NULL,
    assign_id INTEGER NOT NULL,
    course_name TEXT NOT NULL,
    title TEXT NOT NULL,
    kind TEXT NOT NULL,
    work_number TEXT DEFAULT '',
    file_id TEXT NOT NULL,
    file_unique_id TEXT DEFAULT '',
    file_name TEXT NOT NULL,
    file_size INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    estudy_ref TEXT DEFAULT '',
    error TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

# Rejalashtirilgan bir martalik eslatmalar (bot qayta ishga tushsa ham yo'qolmaydi).
# Masalan: mustaqil ish topshirilgandan 2 soat keyin holatni tekshirish.
CREATE_SCHEDULED_TABLE = """
CREATE TABLE IF NOT EXISTS scheduled_reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id INTEGER NOT NULL,
    assign_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    due_at TEXT NOT NULL,
    sent_at TEXT,
    upload_id INTEGER,
    UNIQUE(telegram_id, assign_id, kind, upload_id)
);
"""

NEW_TABLES = {
    "users": CREATE_USERS_TABLE,
    "user_assignments": CREATE_USER_ASSIGNMENTS_TABLE,
    "sent_reminders": CREATE_SENT_REMINDERS_TABLE,
    "audit_log": CREATE_AUDIT_LOG_TABLE,
    "events": CREATE_EVENTS_TABLE,
    "kv": CREATE_KV_TABLE,
    "uploads": CREATE_UPLOADS_TABLE,
    "scheduled_reminders": CREATE_SCHEDULED_TABLE,
}

# Eski bazaga qo'shiladigan ustunlar: (jadval, ustun, ta'rif)
NEW_COLUMNS = [
    # in_window = 0: vazifa eStudy javobidan chiqib ketgan (muddati surilgan, yashirilgan,
    # o'chirilgan yoki topshirilgan) — eski muddat bo'yicha eslatma yuborilmaydi
    ("user_assignments", "in_window", "INTEGER NOT NULL DEFAULT 1"),
    # independent = 1: vazifa bo'lim nomi yoki nomi bo'yicha mustaqil ish
    ("user_assignments", "independent", "INTEGER NOT NULL DEFAULT 0"),
    # new_notified = 1: "yangi vazifa" xabari yuborilgan (yoki kerak emas deb belgilangan)
    ("user_assignments", "new_notified", "INTEGER NOT NULL DEFAULT 0"),
    # last_checked_at: vazifa eStudy'da oxirgi marta qachon ko'rilgan (UTC)
    ("user_assignments", "last_checked_at", "TEXT"),
    # notify = 1: talaba avtomatik xabar va eslatmalarni oladi (yangi talabada yoqilgan)
    ("users", "notify", "INTEGER NOT NULL DEFAULT 1"),
    # role: 'user' yoki 'admin'. Super Admin bazada SAQLANMAYDI — faqat .env dagi SUPER_ADMIN_ID
    ("users", "role", "TEXT NOT NULL DEFAULT 'user'"),
    # is_blocked = 1: admin bloklagan — bot bu foydalanuvchiga xizmat ko'rsatmaydi
    ("users", "is_blocked", "INTEGER NOT NULL DEFAULT 0"),
    ("users", "username", "TEXT DEFAULT ''"),
    ("users", "full_name", "TEXT DEFAULT ''"),
    ("users", "last_active_at", "TEXT"),
]


def _backup_before_migration(reason: str) -> str:
    """Bazani o'zgartirishdan oldin zaxira nusxa (data/backups/pre-migration-*.db)."""
    backup_dir = os.path.join(os.path.dirname(DB_PATH) or ".", "backups")
    os.makedirs(backup_dir, exist_ok=True)
    dst = os.path.join(backup_dir, f"pre-migration-{datetime.now():%Y%m%d-%H%M%S}.db")
    src_conn, dst_conn = sqlite3.connect(DB_PATH), sqlite3.connect(dst)
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()
    logger.info(f"Migratsiyadan oldin zaxira nusxa olindi ({reason}): {dst}")
    return dst


async def init_db():
    """Baza faylini va jadvallarni yaratadi, eski bazani ehtiyotkorlik bilan yangilaydi:
    faqat yangi jadval va ustunlar qo'shiladi, hech narsa o'chirilmaydi.
    Mavjud bazada o'zgarish kerak bo'lsa, avval zaxira nusxa olinadi."""
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    existed = os.path.exists(DB_PATH) and os.path.getsize(DB_PATH) > 0

    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        tables = {r[0] for r in await cur.fetchall()}
        missing_tables = [t for t in NEW_TABLES if t not in tables]
        missing_columns = []
        for table, column, ddl in NEW_COLUMNS:
            if table in tables:
                cur = await db.execute(f"PRAGMA table_info({table})")
                if column not in {r[1] for r in await cur.fetchall()}:
                    missing_columns.append((table, column, ddl))

        if existed and tables and (missing_tables or missing_columns):
            _backup_before_migration(
                f"jadvallar: {missing_tables}, ustunlar: {[c[1] for c in missing_columns]}")

        # WAL: o'qish va yozish bir-biriga xalaqit bermaydi ("database is locked" kamayadi).
        await db.execute("PRAGMA journal_mode = WAL")
        await db.execute("PRAGMA foreign_keys = ON")
        for ddl in NEW_TABLES.values():
            await db.execute(ddl)
        # Jadvallar yaratilgandan KEYIN ustunlarni qayta tekshiramiz (yangi bazada ham kerak)
        missing_columns = []
        for table, column, ddl in NEW_COLUMNS:
            cur = await db.execute(f"PRAGMA table_info({table})")
            if column not in {r[1] for r in await cur.fetchall()}:
                missing_columns.append((table, column, ddl))
        for table, column, ddl in missing_columns:
            await db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
            if (table, column) == ("user_assignments", "new_notified") and existed:
                # Eski bazadagi vazifalar haqida xabar allaqachon ketgan (yoki birinchi
                # sinxronlashda ataylab yuborilmagan) — ular uchun qayta xabar yubormaymiz
                await db.execute("UPDATE user_assignments SET new_notified = 1")
            logger.info(f"Migratsiya: {table}.{column} qo'shildi")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_events_kind_at ON events(kind, at)")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_uploads_user ON uploads(telegram_id, assign_id)")
        await db.commit()


def get_db_path() -> str:
    return DB_PATH
