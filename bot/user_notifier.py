import asyncio
from typing import List

from aiogram.exceptions import (
    TelegramForbiddenError, TelegramNetworkError, TelegramRetryAfter, TelegramServerError,
)
from aiogram.types import LinkPreviewOptions

from bot.instance import bot
from bot.keyboards import open_assignment
from database.repository import deactivate_user
from services.formatter import format_new_assignments, format_reminders
from utils.logger import get_logger

logger = get_logger(__name__)

SEND_ATTEMPTS = 3


async def send_to_user(telegram_id: int, text: str, reply_markup=None) -> bool:
    """Talabaga shaxsiy xabar yuboradi. True — yetib bordi.
    - Telegram "kuting" desa (limit), aytilgan vaqt kutib qayta urinadi;
    - internet yoki Telegram serveri vaqtincha ishlamasa, 2 va 4 soniyadan keyin qayta urinadi;
    - bot bloklangan bo'lsa, talabani to'xtatadi (ma'lumot o'chmaydi);
    - boshqa xatoda (masalan noto'g'ri matn) qayta urinmaydi.
    False qaytsa, chaqiruvchi "yuborildi" deb belgilamaydi — keyingi safar yana uriniladi."""
    for attempt in range(SEND_ATTEMPTS):
        try:
            await bot.send_message(
                telegram_id,
                text,
                reply_markup=reply_markup,
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            )
            logger.info(f"Xabar yuborildi: {telegram_id}")
            return True
        except TelegramRetryAfter as e:
            logger.warning(f"Telegram limiti, {e.retry_after}s kutaman ({telegram_id})")
            await asyncio.sleep(e.retry_after)
        except TelegramForbiddenError:
            logger.info(f"{telegram_id} botni bloklagan, to'xtatildi")
            await deactivate_user(telegram_id)
            return False
        except (TelegramNetworkError, TelegramServerError) as e:
            logger.warning(f"Telegram'ga ulanib bo'lmadi ({telegram_id}), "
                           f"urinish {attempt + 1}/{SEND_ATTEMPTS}: {e}")
            await asyncio.sleep(2 ** (attempt + 1))
        except Exception as e:
            logger.error(f"{telegram_id} ga xabar yuborilmadi: {e}")
            return False
    logger.error(f"{telegram_id} ga xabar {SEND_ATTEMPTS} urinishda ham yuborilmadi")
    return False


async def _send_all(telegram_id: int, texts: List[str], items) -> bool:
    """Xabar(lar)ni yuboradi. Bitta vazifa bo'lsa, ostiga "Vazifani ko'rish" tugmasi qo'yiladi
    (ko'p vazifali xabarda har bir nom o'zi bosiladigan havola). Hammasi ketsa True."""
    markup = open_assignment(items[0].url) if len(items) == 1 and items[0].url else None
    all_sent = True
    for text in texts:
        if not await send_to_user(telegram_id, text, reply_markup=markup):
            all_sent = False
    return all_sent


async def send_new_assignments(telegram_id: int, items) -> bool:
    return await _send_all(telegram_id, format_new_assignments(items), items)


async def send_reminders(telegram_id: int, items, kind: str) -> bool:
    return await _send_all(telegram_id, format_reminders(items, kind), items)


async def handle_bad_login(telegram_id: int):
    """eStudy paroli o'zgargan bo'lsa: tekshiruvni to'xtatadi va talabaga aytadi.
    Xabar faqat talaba hozirgina faol holatdan o'chirilganda ketadi — takrorlanmaydi."""
    if not await deactivate_user(telegram_id):
        return  # allaqachon o'chirilgan: xabar avval yuborilgan
    await send_to_user(
        telegram_id,
        "⚠️ eStudy'ga kirib bo'lmadi (login yoki parol o'zgargan).\n"
        "Eslatmalar to'xtatildi. Qayta ulash uchun /start bosing.",
    )