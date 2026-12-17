"""Rollar, bloklash, faollik, audit jurnali, statistika hodisalari va kalit-qiymat sozlamalari."""
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from database.repository import User, _USER_COLUMNS, _connect, _now, _row_to_user

# ---------- Faollik ----------

async def touch_user(telegram_id: int, username: str, full_name: str):
    """Har bir xabar/tugmada: oxirgi faollik vaqti, username va ismni yangilaydi
    (faqat ro'yxatdan o'tgan foydalanuvchilar uchun)."""
    async with _connect() as db:
        await db.execute(
            "UPDATE users SET last_active_at = ?, username = ?, full_name = ? WHERE telegram_id = ?",
            (_now(), username or "", full_name or "", telegram_id),
        )
        await db.commit()


# ---------- Rollar va bloklash ----------

async def set_role(telegram_id: int, role: str) -> bool:
    assert role in ("user", "admin")
    async with _connect() as db:
        cur = await db.execute("UPDATE users SET role = ? WHERE telegram_id = ?", (role, telegram_id))
        await db.commit()
        return cur.rowcount > 0


async def ensure_user(telegram_id: int):
    """Botda hali ro'yxatdan o'tmagan odam uchun bo'sh yozuv (masalan, Admin tayinlash uchun).
    eStudy'ga ulanmagan (is_active=0) — u uchun eStudy tekshiruvi ishlamaydi; /start bossa ulanadi.
    Mavjud yozuvga tegmaydi."""
    async with _connect() as db:
        await db.execute(
            "INSERT OR IGNORE INTO users (telegram_id, estudy_login, encrypted_password, created_at, is_active) "
            "VALUES (?, '', '', ?, 0)", (telegram_id, _now()))
        await db.commit()


async def list_admins() -> List[User]:
    async with _connect() as db:
        cur = await db.execute(f"SELECT {_USER_COLUMNS} FROM users WHERE role = 'admin' ORDER BY telegram_id")
        rows = await cur.fetchall()
    return [_row_to_user(r) for r in rows]


async def set_blocked(telegram_id: int, blocked: bool) -> bool:
    async with _connect() as db:
        cur = await db.execute(
            "UPDATE users SET is_blocked = ? WHERE telegram_id = ?", (int(blocked), telegram_id))
        await db.commit()
        return cur.rowcount > 0


async def list_users(offset: int = 0, limit: int = 10) -> List[User]:
    async with _connect() as db:
        cur = await db.execute(
            f"SELECT {_USER_COLUMNS} FROM users ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (limit, offset),
        )
        rows = await cur.fetchall()
    return [_row_to_user(r) for r in rows]


async def search_users(query: str, limit: int = 10) -> List[User]:
    """Telegram ID (aniq), username yoki ism (qisman) bo'yicha."""
    q = query.strip().lstrip("@")
    async with _connect() as db:
        if q.isdigit():
            cur = await db.execute(f"SELECT {_USER_COLUMNS} FROM users WHERE telegram_id = ?", (int(q),))
        else:
            like = f"%{q}%"
            cur = await db.execute(
                f"SELECT {_USER_COLUMNS} FROM users WHERE username LIKE ? OR full_name LIKE ? "
                "ORDER BY last_active_at DESC LIMIT ?", (like, like, limit))
        rows = await cur.fetchall()
    return [_row_to_user(r) for r in rows]


async def count_users() -> int:
    async with _connect() as db:
        cur = await db.execute("SELECT COUNT(*) FROM users")
        return (await cur.fetchone())[0]


# ---------- Audit jurnali ----------

async def audit(actor_id: int, action: str, target_id: Optional[int] = None, details: str = ""):
    async with _connect() as db:
        await db.execute(
            "INSERT INTO audit_log (at, actor_id, action, target_id, details) VALUES (?, ?, ?, ?, ?)",
            (_now(), actor_id, action, target_id, details[:500]),
        )
        await db.commit()


async def recent_audit(limit: int = 15) -> list:
    async with _connect() as db:
        cur = await db.execute(
            "SELECT at, actor_id, action, target_id, details FROM audit_log ORDER BY id DESC LIMIT ?",
            (limit,))
        return await cur.fetchall()


# ---------- Statistika hodisalari ----------

async def add_event(kind: str, telegram_id: Optional[int] = None, details: str = ""):
    async with _connect() as db:
        await db.execute(
            "INSERT INTO events (at, kind, telegram_id, details) VALUES (?, ?, ?, ?)",
            (_now(), kind, telegram_id, details[:300]),
        )
        await db.commit()


async def prune_events(days: int = 180):
    """Juda eski statistika hodisalarini tozalaydi (baza cheksiz o'smasin)."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    async with _connect() as db:
        await db.execute("DELETE FROM events WHERE at < ?", (cutoff,))
        await db.commit()


async def count_events(kind: str, since: Optional[datetime] = None) -> int:
    async with _connect() as db:
        if since:
            cur = await db.execute("SELECT COUNT(*) FROM events WHERE kind = ? AND at >= ?",
                                   (kind, since.isoformat()))
        else:
            cur = await db.execute("SELECT COUNT(*) FROM events WHERE kind = ?", (kind,))
        return (await cur.fetchone())[0]


async def recent_events(kinds: tuple, limit: int = 10) -> list:
    marks = ",".join("?" * len(kinds))
    async with _connect() as db:
        cur = await db.execute(
            f"SELECT at, kind, telegram_id, details FROM events WHERE kind IN ({marks}) "
            "ORDER BY id DESC LIMIT ?", (*kinds, limit))
        return await cur.fetchall()


# ---------- Kalit-qiymat ----------

async def kv_set(key: str, value: str):
    async with _connect() as db:
        await db.execute(
            "INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value))
        await db.commit()


async def kv_get(key: str) -> Optional[str]:
    async with _connect() as db:
        cur = await db.execute("SELECT value FROM kv WHERE key = ?", (key,))
        row = await cur.fetchone()
    return row[0] if row else None


# ---------- Statistika so'rovlari ----------

async def user_counts(now: Optional[datetime] = None) -> dict:
    """Aniq mezonlar:
    - registered_today: created_at bugun (Toshkent kuni boshi = UTC 19:00 kecha);
    - active_7d: oxirgi 7 kunda botga kamida bitta xabar yozgan yoki tugma bosgan."""
    from utils.timeutils import to_local
    now = now or datetime.now(timezone.utc)
    day_start = to_local(now).replace(hour=0, minute=0, second=0, microsecond=0)
    async with _connect() as db:
        async def one(sql, *args):
            cur = await db.execute(sql, args)
            return (await cur.fetchone())[0]
        return {
            "total": await one("SELECT COUNT(*) FROM users"),
            "registered_today": await one("SELECT COUNT(*) FROM users WHERE created_at >= ?",
                                          day_start.astimezone(timezone.utc).isoformat()),
            "active_7d": await one("SELECT COUNT(*) FROM users WHERE last_active_at >= ?",
                                   (now - timedelta(days=7)).isoformat()),
            "estudy_connected": await one("SELECT COUNT(*) FROM users WHERE is_active = 1"),
            "blocked": await one("SELECT COUNT(*) FROM users WHERE is_blocked = 1"),
            "admins": await one("SELECT COUNT(*) FROM users WHERE role = 'admin'"),
            "notify_off": await one("SELECT COUNT(*) FROM users WHERE notify = 0"),
        }


async def reminders_sent_total() -> int:
    async with _connect() as db:
        cur = await db.execute("SELECT COUNT(*) FROM sent_reminders")
        return (await cur.fetchone())[0]
