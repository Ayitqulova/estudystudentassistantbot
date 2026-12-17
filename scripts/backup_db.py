"""Bazaning zaxira nusxasi (bot ishlab turgan paytda ham xavfsiz — SQLite backup API).

Ishlatish:
    python scripts/backup_db.py              # data/backups/estudy-YYYYmmdd-HHMMSS.db
    python scripts/backup_db.py --keep 14    # eng yangi 14 tasini qoldiradi (standart 30)

Tiklash (bot TO'XTATILGAN holda):
    1) botni to'xtating
    2) data/estudy.db ni boshqa nomga o'zgartiring (ehtiyot uchun)
    3) kerakli nusxani data/estudy.db nomi bilan ko'chiring
    4) botni ishga tushiring
Eslatma: parollarni ochish uchun .env dagi ENCRYPTION_KEY ham kerak — uni ham alohida saqlang.
"""
import argparse
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import config  # noqa: E402


def backup(keep: int) -> Path:
    src = Path(config.DB_PATH)
    if not src.exists():
        raise SystemExit(f"Baza topilmadi: {src}")
    backup_dir = src.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    dst = backup_dir / f"estudy-{datetime.now():%Y%m%d-%H%M%S}.db"

    source = sqlite3.connect(src)
    target = sqlite3.connect(dst)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()

    old = sorted(backup_dir.glob("estudy-*.db"))[:-keep]
    for f in old:
        f.unlink()
    return dst


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", type=int, default=30, help="nechta nusxa saqlansin")
    path = backup(parser.parse_args().keep)
    print(f"Zaxira nusxa: {path}")
