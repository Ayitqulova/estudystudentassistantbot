import asyncio
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from config import config
from database import repository as repo
from database.repository import UserAssignment
from estudy.html_provider import EstudyClient, EstudyUnavailable, LoginError
from services.assignment_kind import is_independent
from services.crypto_service import decrypt
from services.locks import estudy_lock
from bot.user_notifier import handle_bad_login
from utils.logger import get_logger

logger = get_logger(__name__)

# Eslatma turlari: nom -> muddatga necha soat qolganda
REMINDER_2H = "2h"
REMINDER_24H = "24h"
REMINDER_HOURS = {REMINDER_24H: 24, REMINDER_2H: 2}


def _check_statuses(login: str, password: str, items: List[UserAssignment]):
    with EstudyClient(login, password) as cl:
        return {a.assign_id: cl.get_submission_status(a.url)[0] for a in items}


def _reminder_type(a: UserAssignment, now: datetime) -> Optional[str]:
    """Hozir shu vazifaga qaysi eslatma to'g'ri keladi (yoki hech biri)."""
    hours_left = (a.deadline - now).total_seconds() / 3600
    if hours_left <= 0:
        return None
    if hours_left <= REMINDER_HOURS[REMINDER_2H]:
        return REMINDER_2H
    if hours_left <= REMINDER_HOURS[REMINDER_24H]:
        if not (config.DAY_REMINDER_FOR_ALL or is_independent(a)):
            return None
        # Vazifa muddatiga bir kundan kam qolganda yuklangan bo'lsa, talaba muddatni
        # "yangi vazifa" xabaridan allaqachon biladi — 24 soatlik eslatma ortiqcha
        if a.first_seen_at and a.deadline - a.first_seen_at < timedelta(hours=24):
            return None
        return REMINDER_24H
    return None


async def find_user_reminders(user) -> Dict[str, List[UserAssignment]]:
    """Shu talabaga hozir yuborilishi kerak bo'lgan eslatmalar: {tur: [vazifalar]}."""
    now = datetime.now(timezone.utc)
    pending = await repo.get_pending_assignments(user.telegram_id)

    candidates = []  # (tur, vazifa)
    for a in pending:
        kind = _reminder_type(a, now)
        if kind and not await repo.is_reminder_sent(user.telegram_id, a.assign_id, kind):
            candidates.append((kind, a))

    if not candidates:
        return {}

    # Yuborishdan oldin eStudy'da qayta tekshiramiz (talaba hozirgina topshirgan bo'lishi mumkin)
    try:
        password = decrypt(user.encrypted_password)
        async with estudy_lock(user.telegram_id):  # bir vaqtda bitta kirish
            statuses = await asyncio.to_thread(
                _check_statuses, user.estudy_login, password, [a for _, a in candidates]
            )
    except LoginError:
        await handle_bad_login(user.telegram_id)
        return {}
    except EstudyUnavailable as e:
        logger.warning(f"eStudy vaqtincha ishlamayapti, tekshirmasdan eslataman ({user.telegram_id}): {e}")
        statuses = {}
    except Exception as e:
        logger.error(f"Qayta tekshirishda xato ({user.telegram_id}): {e}")
        statuses = {}  # tekshirib bo'lmasa, eslatmani baribir yuboramiz

    result: Dict[str, List[UserAssignment]] = {}
    for kind, a in candidates:
        if statuses.get(a.assign_id):
            await repo.mark_submitted(user.telegram_id, a.assign_id, True)
        else:
            result.setdefault(kind, []).append(a)
    return result
