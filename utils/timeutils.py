from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from config import config

TASHKENT_TZ = ZoneInfo(config.TIMEZONE)


def to_local(dt: datetime) -> datetime:
    """UTC (yoki istalgan tz-aware) datetime'ni Toshkent vaqtiga o'giradi."""
    return dt.astimezone(TASHKENT_TZ)


def format_local(dt: datetime) -> str:
    """Foydalanuvchiga ko'rsatish uchun chiroyli formatlangan vaqt.
    Masalan: "24-sentabr, 18:00" """
    local_dt = to_local(dt)

    months = [
        "yanvar", "fevral", "mart", "aprel", "may", "iyun",
        "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr",
    ]
    month_name = months[local_dt.month - 1]

    return f"{local_dt.day}-{month_name}, {local_dt.strftime('%H:%M')}"


def now_local() -> datetime:
    """Hozirgi vaqtni Toshkent zonasida qaytaradi."""
    return datetime.now(TASHKENT_TZ)


# ---------- Faol oyna (7 kun) ----------

def active_window_end(now: datetime | None = None) -> datetime:
    """Faol oynaning oxiri: bugundan ACTIVE_WINDOW_DAYS kun keyingi kunning OXIRI (Toshkent vaqti).
    Masalan 28-oktabr, istalgan soatda -> 4-noyabr 23:59:59.999999.
    Kun bo'yicha hisoblanadi, shuning uchun soatga qarab bir kunlik xato bo'lmaydi."""
    today = to_local(now or datetime.now(timezone.utc)).date()
    last_day = today + timedelta(days=config.ACTIVE_WINDOW_DAYS)
    return datetime.combine(last_day, time.max, tzinfo=TASHKENT_TZ)


def is_active(deadline: datetime, now: datetime | None = None) -> bool:
    """Muddati hali o'tmagan va faol oyna ichida (bugun ... +7 kun) bo'lgan vazifa."""
    now = now or datetime.now(timezone.utc)
    return now < deadline <= active_window_end(now)


def is_overdue(deadline: datetime, now: datetime | None = None) -> bool:
    return deadline <= (now or datetime.now(timezone.utc))
