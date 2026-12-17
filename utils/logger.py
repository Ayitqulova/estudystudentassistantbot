import logging
import os
from logging.handlers import RotatingFileHandler

from config import config

_configured = False


def _setup_root():
    """Bitta joyda sozlaymiz: konsol + aylanadigan log fayl (5 MB x 5 ta).
    Root logger'ga ulangani uchun aiogram va APScheduler xatolari ham faylga tushadi."""
    global _configured
    if _configured:
        return
    _configured = True

    os.makedirs(config.LOG_DIR, exist_ok=True)
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)

    file_handler = RotatingFileHandler(
        os.path.join(config.LOG_DIR, "bot.log"),
        maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8",
    )
    file_handler.setFormatter(formatter)

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(console_handler)
    root.addHandler(file_handler)
    # Kutubxonalarning har bir HTTP so'rovi logni to'ldirib yubormasin
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("apscheduler.executors").setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    """Har bir modul uchun bir xil formatda logger."""
    _setup_root()
    return logging.getLogger(name)
