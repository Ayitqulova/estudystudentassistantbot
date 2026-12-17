"""Telegram orqali fayl topshirish: topshiriqni tanlash, faylni tekshirish, tasdiqlash,
eStudy'ga yuklash (yoki qo'lda yuklash yo'riqnomasi) va eStudy'dagi haqiqiy holatni tekshirish.

Qoidalar:
- Fayl faqat talabaning O'Z topshirig'iga biriktiriladi (assign_id egasi tekshiriladi).
- Foydalanuvchi "eStudy'ga yuklash"ni bosmaguncha hech narsa yuborilmaydi.
- Tasdiqlash atomik: ikki marta bosilsa ham bitta yuklash.
- "Muvaffaqiyatli" faqat eStudy topshirish holati TASDIQLANSA yoziladi.
- Mustaqil ish uchun: tasdiqlangandan 2 soat keyin eStudy'dagi holat qayta tekshirilib eslatma
  yuboriladi (bazada saqlanadi — bot qayta ishga tushsa ham yo'qolmaydi).
"""
import asyncio
import os
import re
from dataclasses import dataclass
from html import escape
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from config import config
from database import admin_repo, repository as repo, upload_repo
from database.upload_repo import (CONFIRMED, FAILED, PENDING, REMOVED, REMOVING, RETRY,
                                  SAVED_MANUAL, SUCCESS, UPLOADING, Upload)
from estudy.html_provider import EstudyClient, EstudyUnavailable, LoginError
from estudy.uploader import UploadNotAvailable, upload_file
from estudy.uploader import remove_submission as remove_estudy_submission
from services.assignment_kind import is_independent
from services.crypto_service import decrypt
from services.locks import estudy_lock
from services.stats_service import EV_FILE_RECEIVED, EV_UPLOAD_FAIL, EV_UPLOAD_MANUAL, EV_UPLOAD_OK
from utils.logger import get_logger

logger = get_logger(__name__)

KIND_LAB, KIND_PRACTICAL, KIND_INDEPENDENT, KIND_OTHER = "lab", "practical", "independent", "other"
KIND_LABELS = {
    KIND_LAB: "🧪 Laboratoriya ishi",
    KIND_PRACTICAL: "📐 Amaliy mashg'ulot",
    KIND_INDEPENDENT: "📚 Mustaqil ish",
    KIND_OTHER: "❔ Turi aniqlanmagan",
}
INDEPENDENT_FOLLOWUP = "independent_2h"  # mustaqil ish: tasdiqlangandan 2 soat keyingi eslatma
FOLLOWUP_DELAY = timedelta(hours=2)


class UploadError(Exception):
    """Foydalanuvchiga ko'rsatiladigan tushunarli sabab."""


def classify(a) -> str:
    """Topshiriq turi. Aniq bo'lmasa — "turi aniqlanmagan" (o'zboshimchalik bilan belgilanmaydi)."""
    if is_independent(a):
        return KIND_INDEPENDENT
    title = a.title.lower()
    if re.search(r"labora|лаборатор|\blab\b", title):
        return KIND_LAB
    if re.search(r"amaliy|практич|practical", title):
        return KIND_PRACTICAL
    return KIND_OTHER


def work_number(title: str) -> str:
    """"3-laboratoriya ishi" -> "3", "Mustaqil ish №2" -> "2". Raqam yo'q bo'lsa — bo'sh."""
    m = re.search(r"№\s*(\d+)", title) or re.search(r"(\d+)", title)
    return m.group(1) if m else ""


# ---------- Topshiriqni tanlash (faqat o'z topshiriqlari, bazadan — eStudy ishlamasa ham) ----------

async def open_assignments(telegram_id: int):
    """Talabaning muddati o'tmagan, topshirilmagan vazifalari (uzoq muddatlilar ham)."""
    now = datetime.now(timezone.utc)
    return [a for a in await repo.get_pending_assignments(telegram_id) if a.deadline > now]


async def courses_for_upload(telegram_id: int) -> List[tuple]:
    """[(fan nomi, shu fandagi birinchi vazifa id'si)] — callback'da fan nomi o'rniga id ishlatiladi."""
    seen = {}
    for a in await open_assignments(telegram_id):
        seen.setdefault(a.course_name, a.assign_id)
    return sorted(seen.items())


async def assignments_of_course_by_key(telegram_id: int, key_assign_id: int):
    """Fan kaliti (vazifa id) bo'yicha shu fandagi vazifalar. Vazifa talabaniki bo'lmasa — bo'sh."""
    key = await repo.get_assignment(telegram_id, key_assign_id)
    if not key:
        return None, []
    items = [a for a in await open_assignments(telegram_id) if a.course_name == key.course_name]
    return key.course_name, items


async def get_own_assignment(telegram_id: int, assign_id: int):
    """Faqat talabaning o'z vazifasi; boshqa birovniki yoki mavjud bo'lmasa — None."""
    return await repo.get_assignment(telegram_id, assign_id)


# ---------- Fayl qabul qilish ----------

def validate_file(file_name: str, file_size: int):
    ext = os.path.splitext(file_name or "")[1].lower()
    if ext not in config.ALLOWED_EXTENSIONS:
        raise UploadError(
            f"«{ext or 'kengaytmasiz'}» formatidagi fayl qabul qilinmaydi.\n"
            f"Ruxsat etilgan: {', '.join(config.ALLOWED_EXTENSIONS)}")
    if file_size > config.MAX_UPLOAD_MB * 1024 * 1024:
        raise UploadError(f"Fayl juda katta ({file_size / 1024 / 1024:.1f} MB). "
                          f"Telegram bot orqali ko'pi bilan {config.MAX_UPLOAD_MB} MB.")
    if file_size == 0:
        raise UploadError("Fayl bo'sh.")


@dataclass
class Received:
    upload: Upload
    previous: Optional[Upload]  # shu topshiriqqa avval yuborilgan fayl (almashtirish ogohlantirishi)


async def receive_file(telegram_id: int, assign_id: int, file_id: str, file_unique_id: str,
                       file_name: str, file_size: int) -> Received:
    """Faylni TANLANGAN topshiriqqa bog'laydi va tasdiq kutish holatiga qo'yadi.
    eStudy'ga hech narsa yuborilmaydi."""
    a = await get_own_assignment(telegram_id, assign_id)
    if not a:
        raise UploadError("Bu topshiriq sizning ro'yxatingizda topilmadi.")
    if a.deadline <= datetime.now(timezone.utc):
        raise UploadError("Bu topshiriqning muddati o'tgan.")
    validate_file(file_name, file_size)
    upload = await upload_repo.create_upload(
        telegram_id, a.assign_id, a.course_name, a.title, classify(a), work_number(a.title),
        file_id, file_unique_id, file_name, file_size)
    previous = await upload_repo.latest_open_upload(telegram_id, a.assign_id, exclude_id=upload.id)
    await admin_repo.add_event(EV_FILE_RECEIVED, telegram_id, f"upload:{upload.id}")
    return Received(upload, previous)


async def cancel(telegram_id: int, upload_id: int) -> bool:
    return await upload_repo.transition(telegram_id, upload_id, (PENDING,), "cancelled")


# ---------- Tasdiqlash va yuklash ----------

@dataclass
class Result:
    status: str
    message: str
    upload: Optional[Upload] = None


async def confirm_and_upload(user, upload_id: int, download) -> Result:
    """Foydalanuvchi "eStudy'ga yuklash"ni bosdi.
    download: async (file_id) -> bytes — faqat haqiqatan yuklash kerak bo'lganda chaqiriladi."""
    tid = user.telegram_id
    if not await upload_repo.transition(tid, upload_id, (PENDING,), CONFIRMED):
        up = await upload_repo.get_upload(tid, upload_id)
        if not up:
            return Result("denied", "Bu fayl topilmadi.")
        return Result(up.status, "Bu fayl bo'yicha so'rov allaqachon qabul qilingan.", up)
    up = await upload_repo.get_upload(tid, upload_id)
    await admin_repo.audit(tid, "upload_confirm", tid,
                           f"upload={up.id} assign={up.assign_id} file={up.file_name}")

    if up.kind == KIND_INDEPENDENT:  # tasdiqlash — mustaqil ish uchun voqea
        await upload_repo.schedule_reminder(tid, up.assign_id, INDEPENDENT_FOLLOWUP,
                                            datetime.now(timezone.utc) + FOLLOWUP_DELAY, up.id)

    if not config.ESTUDY_UPLOAD_ENABLED:
        await upload_repo.transition(tid, up.id, (CONFIRMED,), SAVED_MANUAL)
        await admin_repo.add_event(EV_UPLOAD_MANUAL, tid, f"upload:{up.id}")
        return Result(SAVED_MANUAL, "manual", await upload_repo.get_upload(tid, up.id))

    return await _upload_now(user, up, download)


async def retry_upload(user, upload_id: int, download) -> Result:
    up = await upload_repo.get_upload(user.telegram_id, upload_id)
    if not up or up.status not in (RETRY, FAILED):
        return Result("denied", "Bu faylni qayta yuborib bo'lmaydi.", up)
    if not await upload_repo.transition(user.telegram_id, up.id, (RETRY, FAILED), CONFIRMED):
        return Result("denied", "Bu fayl bo'yicha so'rov allaqachon bajarilmoqda.", up)
    return await _upload_now(user, up, download)


async def _upload_now(user, up: Upload, download) -> Result:
    tid = user.telegram_id
    if not await upload_repo.transition(tid, up.id, (CONFIRMED,), UPLOADING, count_attempt=True):
        return Result("denied", "Bu fayl bo'yicha so'rov allaqachon bajarilmoqda.", up)
    a = await get_own_assignment(tid, up.assign_id)
    try:
        content = await download(up.file_id)
        async with estudy_lock(tid):
            ref = await asyncio.to_thread(upload_file, user.estudy_login,
                                          decrypt(user.encrypted_password), a.url, up.file_name, content)
            # Muvaffaqiyat faqat eStudy topshirish holatini QAYTA o'qib tasdiqlansa
            submitted = await asyncio.to_thread(_read_submitted, user.estudy_login,
                                                decrypt(user.encrypted_password), a.url)
        if not submitted:
            raise UploadError("eStudy faylni qabul qilgani tasdiqlanmadi")
    except (EstudyUnavailable, ConnectionError) as e:
        await upload_repo.transition(tid, up.id, (UPLOADING,), RETRY, error=str(e))
        await admin_repo.add_event(EV_UPLOAD_FAIL, tid, f"upload:{up.id} vaqtinchalik: {e}")
        return Result(RETRY, "eStudy hozir javob bermayapti. Keyinroq «Qayta urinish»ni bosing.",
                      await upload_repo.get_upload(tid, up.id))
    except (UploadNotAvailable, UploadError, LoginError, Exception) as e:
        reason = str(e) if isinstance(e, (UploadNotAvailable, UploadError)) else "kutilmagan xato"
        if isinstance(e, LoginError):
            reason = "eStudy login yoki parol noto'g'ri"
        logger.error(f"Yuklash xatosi ({tid}, upload={up.id}): {e!r}")
        await upload_repo.transition(tid, up.id, (UPLOADING,), FAILED, error=reason)
        await admin_repo.add_event(EV_UPLOAD_FAIL, tid, f"upload:{up.id} {reason}")
        await admin_repo.audit(tid, "upload_result", tid, f"upload={up.id} xato: {reason}")
        return Result(FAILED, reason, await upload_repo.get_upload(tid, up.id))

    await upload_repo.transition(tid, up.id, (UPLOADING,), SUCCESS, estudy_ref=str(ref))
    await repo.mark_submitted(tid, up.assign_id, True)
    await admin_repo.add_event(EV_UPLOAD_OK, tid, f"upload:{up.id}")
    await admin_repo.audit(tid, "upload_result", tid, f"upload={up.id} muvaffaqiyatli")
    return Result(SUCCESS, "ok", await upload_repo.get_upload(tid, up.id))


def _read_submitted(login: str, password: str, url: str) -> bool:
    with EstudyClient(login, password) as cl:
        return cl.get_submission_status(url)[0]


async def check_on_estudy(user, upload_id: int) -> Result:
    """eStudy'dagi HAQIQIY topshirish holatini o'qiydi (faqat o'qish, hech narsa yubormaydi).
    Topshirilgan bo'lsa — fayl holati "muvaffaqiyatli" bo'ladi."""
    tid = user.telegram_id
    up = await upload_repo.get_upload(tid, upload_id)
    a = await get_own_assignment(tid, up.assign_id) if up else None
    if not up or not a:
        return Result("denied", "Bu fayl topilmadi.")
    try:
        async with estudy_lock(tid):
            submitted = await asyncio.to_thread(_read_submitted, user.estudy_login,
                                                decrypt(user.encrypted_password), a.url)
    except EstudyUnavailable:
        return Result("unavailable", "eStudy hozir javob bermayapti. Keyinroq tekshirib ko'ring.", up)
    except LoginError:
        return Result("bad_login", "eStudy login yoki parol noto'g'ri. /start bilan qayta ulaning.", up)
    if submitted:
        if await upload_repo.transition(tid, up.id, (SAVED_MANUAL, RETRY, FAILED), SUCCESS,
                                        estudy_ref="verified_by_status"):
            await admin_repo.add_event(EV_UPLOAD_OK, tid, f"upload:{up.id} (qo'lda)")
            await admin_repo.audit(tid, "upload_result", tid, f"upload={up.id} eStudy'da tasdiqlandi")
        await repo.mark_submitted(tid, up.assign_id, True)
        return Result(SUCCESS, "eStudy'da topshirilgan ✅", await upload_repo.get_upload(tid, up.id))
    return Result("not_submitted", "eStudy'da hali topshirilmagan ko'rinadi.", up)


# ---------- eStudy'dagi topshirishni bekor qilish ----------

async def remove_submission(user, upload_id: int) -> Result:
    """Faqat egasi, faqat "muvaffaqiyatli" holatdagi fayl. Atomik: ikki marta bosilsa ham bir marta.
    "Bekor qilindi" faqat eStudy'da topshirilmagan holat QAYTA O'QIB tasdiqlansa yoziladi."""
    tid = user.telegram_id
    up = await upload_repo.get_upload(tid, upload_id)
    a = await get_own_assignment(tid, up.assign_id) if up else None
    if not up or not a:
        return Result("denied", "Bu fayl topilmadi.")
    if not await upload_repo.transition(tid, up.id, (SUCCESS,), REMOVING):
        return Result("denied", "Bu topshirish bekor qilinadigan holatda emas.", up)
    password = decrypt(user.encrypted_password)
    try:
        async with estudy_lock(tid):
            await asyncio.to_thread(remove_estudy_submission, user.estudy_login, password, a.url)
            still_submitted = await asyncio.to_thread(_read_submitted, user.estudy_login, password, a.url)
    except EstudyUnavailable:
        await upload_repo.transition(tid, up.id, (REMOVING,), SUCCESS)
        return Result("unavailable", "eStudy hozir javob bermayapti. Topshirish o'zgarmadi, keyinroq urinib ko'ring.", up)
    except (UploadNotAvailable, LoginError, Exception) as e:
        reason = str(e) if isinstance(e, UploadNotAvailable) else (
            "eStudy login yoki parol noto'g'ri" if isinstance(e, LoginError) else "kutilmagan xato")
        logger.error(f"Bekor qilish xatosi ({tid}, upload={up.id}): {e!r}")
        await upload_repo.transition(tid, up.id, (REMOVING,), SUCCESS, error=reason)
        return Result("failed", reason, await upload_repo.get_upload(tid, up.id))

    if still_submitted:
        await upload_repo.transition(tid, up.id, (REMOVING,), SUCCESS, error="eStudy'da hali topshirilgan")
        return Result("failed", "eStudy'da topshirish hali turibdi — bekor qilinmadi.",
                      await upload_repo.get_upload(tid, up.id))
    await upload_repo.transition(tid, up.id, (REMOVING,), REMOVED)
    await upload_repo.cancel_scheduled_for_upload(tid, up.id)
    await repo.mark_submitted(tid, up.assign_id, False)
    await admin_repo.audit(tid, "upload_removed", tid, f"upload={up.id} assign={up.assign_id}")
    return Result(REMOVED, "ok", await upload_repo.get_upload(tid, up.id))


# ---------- Mustaqil ish: 2 soatdan keyingi eslatma ----------

async def process_followups(send) -> int:
    """Vaqti kelgan rejalashtirilgan eslatmalarni yuboradi. send: async (tid, text, url) -> bool.
    Har biri faqat bir marta (sent_at). Qaytaradi: yuborilganlar soni."""
    sent = 0
    for rid, tid, assign_id, kind, upload_id in await upload_repo.due_scheduled(datetime.now(timezone.utc)):
        if kind != INDEPENDENT_FOLLOWUP:
            continue
        user = await repo.get_user(tid)
        a = await repo.get_assignment(tid, assign_id)
        if not user or not user.is_active or user.is_blocked or not a:
            await upload_repo.mark_scheduled_sent(rid)  # yuboriladigan joy yo'q — qayta urinilmaydi
            continue
        if not user.notify:
            await upload_repo.mark_scheduled_sent(rid)
            continue
        result = await check_on_estudy(user, upload_id) if upload_id else None
        if result and result.status in ("unavailable", "bad_login"):
            continue  # holatni bilmasdan noto'g'ri xabar yubormaymiz — keyingi safar yana urinadi
        head = f"📚 <b>Mustaqil ish</b>: {escape(a.title)}\n<b>Fan:</b> {escape(a.course_name)}\n\n"
        if result and result.status == SUCCESS:
            text = head + "✅ eStudy'da topshirilgan holatda. Baholanishini kuting."
        else:
            text = head + ("⚠️ 2 soat oldin faylni tasdiqlagan edingiz, lekin eStudy'da ish hali "
                           "<b>topshirilmagan</b> ko'rinadi. eStudy'da yuklashni yakunlang "
                           "(kerak bo'lsa «Submit / Topshirish» tugmasini bosing).")
        if await send(tid, text, a.url):
            await upload_repo.mark_scheduled_sent(rid)
            sent += 1
    return sent
