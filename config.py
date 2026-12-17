import os
from pathlib import Path

from dotenv import load_dotenv

# Loyiha papkasi: bot qaysi papkadan ishga tushirilmasin, fayllar shu yerda bo'ladi
BASE_DIR = Path(__file__).resolve().parent

load_dotenv(BASE_DIR / ".env")


def _int_env(name: str, default: int) -> int:
    value = os.getenv(name, "").strip()
    return int(value) if value else default


class Config:
    # --- Telegram ---
    BOT_TOKEN: str = os.getenv("BOT_TOKEN", "")
    # Super Admin: Telegram'ning o'zgarmas raqamli ID'si. Rolning YAGONA manbai shu —
    # bazadagi yozuv yoki buyruq bilan Super Admin bo'lib bo'lmaydi.
    SUPER_ADMIN_ID: int = _int_env("SUPER_ADMIN_ID", 0)
    # Ixtiyoriy: xatolar haqida xabar oladigan chat ID (bo'sh bo'lsa — SUPER_ADMIN_ID ishlatiladi)
    ADMIN_CHAT_ID: int = _int_env("ADMIN_CHAT_ID", 0) or _int_env("SUPER_ADMIN_ID", 0)

    # --- Fayl topshirish ---
    # eStudy'ga AVTOMATIK yuklash. Real eStudy topshirish sahifasida tekshirilmaguncha o'chiq:
    # o'chiq bo'lsa bot faylni qabul qiladi, saqlaydi va qo'lda yuklash yo'riqnomasini beradi.
    ESTUDY_UPLOAD_ENABLED: bool = os.getenv("ESTUDY_UPLOAD_ENABLED", "").lower() in ("1", "true", "yes")
    # Telegram bot API faylni ko'pi bilan 20 MB gacha yuklab ola oladi
    MAX_UPLOAD_MB: int = 20
    ALLOWED_EXTENSIONS: tuple = (
        ".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt", ".zip", ".rar", ".7z",
        ".xls", ".xlsx", ".ppt", ".pptx", ".py", ".ipynb", ".java", ".cpp", ".c",
        ".sql", ".jpg", ".jpeg", ".png",
    )

    # --- Xavfsizlik ---
    ENCRYPTION_KEY: str = os.getenv("ENCRYPTION_KEY", "")

    # --- Vaqt zonasi ---
    TIMEZONE: str = os.getenv("TIMEZONE", "Asia/Tashkent")

    # --- Fayllar (serverda boshqa joyga ko'chirish mumkin) ---
    DB_PATH: str = os.getenv("DB_PATH") or str(BASE_DIR / "data" / "estudy.db")
    LOG_DIR: str = os.getenv("LOG_DIR") or str(BASE_DIR / "logs")

    # --- Tekshiruv ---
    # eStudy'ni necha daqiqada bir tekshirish (yangi vazifa xabari shuncha kechikishi mumkin)
    SYNC_INTERVAL_MINUTES: int = _int_env("SYNC_INTERVAL_MINUTES", 60)
    # Bir vaqtda nechta talaba tekshiriladi (ko'p bo'lsa tezroq, lekin eStudy'ga yuk ko'proq)
    SYNC_CONCURRENCY: int = 5
    # Faol oyna: muddati bugundan boshlab shuncha kun ichida bo'lgan vazifalar kuzatiladi
    # (xabar, eslatma, ro'yxat). Masalan 28-oktabrda: 28-oktabr — 4-noyabr 23:59.
    ACTIVE_WINDOW_DAYS: int = 7
    # eStudy'dan shuncha kun oldinga qadar vazifalar olinib, bazada SAQLANADI
    # (faol oynadan tashqaridagilar ham — ular oynaga kirganda kuzatuv boshlanadi)
    FETCH_HORIZON_DAYS: int = 180
    REMINDER_INTERVAL_MINUTES: int = 15  # eslatma vaqtini tekshirish (eStudy'ga faqat kerak bo'lsa boradi)
    # 24 soatlik eslatma: False — faqat mustaqil ishlarga, True — hamma vazifaga
    DAY_REMINDER_FOR_ALL: bool = False


config = Config()


def validate_config():
    errors = []
    if not config.BOT_TOKEN:
        errors.append("BOT_TOKEN .env faylida ko'rsatilmagan!")
    if not config.ENCRYPTION_KEY:
        errors.append("ENCRYPTION_KEY .env faylida ko'rsatilmagan!")
    else:
        try:
            from cryptography.fernet import Fernet
            Fernet(config.ENCRYPTION_KEY.encode())
        except Exception:
            errors.append("ENCRYPTION_KEY noto'g'ri formatda (Fernet kaliti bo'lishi kerak)!")
    if config.SYNC_INTERVAL_MINUTES < 5:
        errors.append("SYNC_INTERVAL_MINUTES kamida 5 bo'lishi kerak (eStudy'ga ortiqcha yuk)!")
    if errors:
        raise ValueError(
            "Konfiguratsiya xatosi:\n" + "\n".join(f"  - {e}" for e in errors)
        )
