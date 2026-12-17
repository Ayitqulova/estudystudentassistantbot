"""Talabaning eStudy vazifalarini bazaga sinxronlash va "yangi vazifa" xabarlari.

Qoidalar:
- eStudy'dan muddati FETCH_HORIZON_DAYS (180) kungacha bo'lgan hamma vazifa olinadi va bazada saqlanadi.
- Faqat FAOL OYNA (bugun ... +7 kun, Toshkent vaqti) ichidagi vazifalar kuzatiladi:
  ular uchun topshirilganlik tekshiriladi va "yangi vazifa" xabari yuboriladi.
- Uzoq muddatli vazifa oynaga kirgan kuni (keyingi soatlik tekshiruvda) xabar keladi.
- Xabar bir marta: new_notified belgisi bazada saqlanadi, bot qayta ishga tushsa ham yo'qolmaydi.
- Bitta talaba uchun bir vaqtda faqat bitta sinxronlash (qulf) — takroriy xabar bo'lmaydi.
"""
import asyncio
from datetime import datetime, timezone
from typing import List

from database import admin_repo, repository as repo
from estudy.html_provider import (EstudyClient, EstudyUnavailable, LoginError, SessionExpired,
                                  UpcomingAssignment)
from services.assignment_kind import looks_independent
from services.crypto_service import decrypt, CryptoError
from services.locks import estudy_lock
from services.stats_service import EV_NEW_ASSIGNMENT
from bot.user_notifier import handle_bad_login, send_new_assignments
from utils.logger import get_logger
from utils.timeutils import active_window_end, is_active

logger = get_logger(__name__)

# Sinxronlash natijasi (scheduler statistika va admin ogohlantirishi uchun)
OK, UNAVAILABLE, BAD_LOGIN, ERROR = "ok", "unavailable", "bad_login", "error"


def _fetch(login: str, password: str, skip_check_ids: set, window_end_ts: float):
    """Alohida oqimda ishlaydi (httpx sinxron).
    Vazifa sahifasi faqat FAOL oynaga kirgan va hali tekshirilmagan vazifalar uchun ochiladi
    (topshirilganmi + bo'lim nomi) — eStudy'ga ortiqcha so'rov yubormaslik uchun."""
    with EstudyClient(login, password) as cl:
        try:
            items = cl.get_upcoming()
        except SessionExpired:
            # eStudy sessiyani yopdi (talaba shu paytda o'zi kirgan bo'lishi mumkin) — bir marta qayta kiramiz
            cl.login()
            items = cl.get_upcoming()
        checked = {}  # assign_id -> topshirilganmi
        for a in items:
            if a.assign_id in skip_check_ids or a.deadline.timestamp() > window_end_ts:
                continue
            submitted, _, section = cl.get_submission_status(a.url)
            checked[a.assign_id] = submitted
            a.independent = looks_independent(a.title, section)
        return items, checked, cl.covered_until


async def _hide_missing(telegram_id: int, items: List[UpcomingAssignment], covered_until: float):
    """Bazada bor, muddati hali o'tmagan va eStudy javobida bo'lishi KERAK edi,
    lekin yo'q vazifalar: muddati uzoqqa surilgan, ustoz yashirgan/o'chirgan yoki topshirilgan.
    Ularning eski muddati bo'yicha eslatma yubormaslik uchun chetga olamiz."""
    now = datetime.now(timezone.utc)
    returned = {a.assign_id for a in items}
    missing = [
        a.assign_id for a in await repo.get_pending_assignments(telegram_id)
        if a.assign_id not in returned and now < a.deadline
        and a.deadline.timestamp() <= covered_until
    ]
    if missing:
        await repo.mark_out_of_window(telegram_id, missing)
        logger.info(f"{telegram_id}: {len(missing)} ta vazifa eStudy javobidan chiqdi: {missing}")


async def _sync_unlocked(user, initial: bool) -> tuple[str, List[UpcomingAssignment]]:
    try:
        password = decrypt(user.encrypted_password)
        known = await repo.get_all_assignments(user.telegram_id)
        # Sahifasini qayta ochish shart emas: xabari ketgan yoki topshirilgan vazifalar
        skip = {i for i, a in known.items() if a.new_notified or a.submitted}
        items, checked, covered_until = await asyncio.to_thread(
            _fetch, user.estudy_login, password, skip, active_window_end().timestamp()
        )
    except LoginError:
        await handle_bad_login(user.telegram_id)
        return BAD_LOGIN, []
    except EstudyUnavailable as e:
        # Talabani o'chirmaymiz, keyingi tekshiruvda yana urinib ko'ramiz
        logger.warning(f"eStudy vaqtincha ishlamayapti ({user.telegram_id}): {e}")
        return UNAVAILABLE, []
    except CryptoError as e:
        logger.error(f"Parol ochilmadi ({user.telegram_id}): {e}")
        return ERROR, []
    except Exception as e:
        logger.error(f"Sinxronlash xatosi ({user.telegram_id}): {e!r}")
        return ERROR, []

    to_notify: List[UpcomingAssignment] = []
    for a in items:
        old = known.get(a.assign_id)
        submitted = checked.get(a.assign_id, old.submitted if old else False)
        if a.assign_id not in checked:
            # Sahifa ochilmadi: avvalgi (yoki nom bo'yicha) belgini saqlaymiz
            a.independent = old.independent if old else looks_independent(a.title)
        await repo.upsert_assignment(
            user.telegram_id, a.assign_id, a.course_name, a.title,
            a.deadline, a.url, submitted, a.independent,
        )
        already = old is not None and old.new_notified
        if not already and not submitted and is_active(a.deadline):
            to_notify.append(a)

    await _hide_missing(user.telegram_id, items, covered_until)

    if initial and to_notify:
        # Ro'yxatdan o'tishda mavjud vazifalar haqida xabar yubormaymiz
        await repo.mark_new_notified(user.telegram_id, [a.assign_id for a in to_notify])
        to_notify = []
    if to_notify:
        logger.info(f"{user.telegram_id}: {len(to_notify)} ta yangi vazifa (faol oynada)")
    return OK, to_notify


async def sync_user(user, initial: bool = False) -> List[UpcomingAssignment]:
    """Vazifalarni bazaga yangilaydi. Qaytaradi: faol oynadagi, hali xabari ketmagan,
    topshirilmagan vazifalar. initial=True: ro'yxatdan o'tish — hech biri qaytarilmaydi."""
    async with estudy_lock(user.telegram_id):
        return (await _sync_unlocked(user, initial))[1]


async def sync_and_notify(user, force_send: bool = False) -> tuple[str, int]:
    """Sinxronlash + "yangi vazifa" xabari, bitta qulf ostida (takroriy xabar bo'lmaydi).
    force_send=True: talaba o'zi "Yangilash"ni bosdi — sozlamadan qat'i nazar ko'rsatamiz.
    Xabar yuborilgandan KEYIN belgilanadi; yetib bormasa, keyingi tekshiruvda qayta uriniladi.
    Bildirishnoma o'chirilgan bo'lsa, xabar yuborilmaydi va qayta yuborilmasligi uchun belgilanadi.
    Qaytaradi: (natija, nechta yangi vazifa haqida xabar ketdi)."""
    async with estudy_lock(user.telegram_id):
        status, items = await _sync_unlocked(user, initial=False)
        if not items:
            return status, 0
        ids = [a.assign_id for a in items]
        if not (user.notify or force_send):
            await repo.mark_new_notified(user.telegram_id, ids)
            return status, 0
        if await send_new_assignments(user.telegram_id, items):
            await repo.mark_new_notified(user.telegram_id, ids)
            for i in ids:
                await admin_repo.add_event(EV_NEW_ASSIGNMENT, user.telegram_id, str(i))
            return status, len(items)
        return status, 0
