from aiogram.exceptions import TelegramForbiddenError

from bot.instance import bot
from database.repository import deactivate_user
from utils.logger import get_logger

logger = get_logger(__name__)


async def send_to_user(telegram_id: int, text: str) -> bool:
    """Talabaga shaxsiy xabar yuboradi. Bot bloklangan bo'lsa, talabani o'chiradi."""
    try:
        await bot.send_message(telegram_id, text)
        return True
    except TelegramForbiddenError:
        logger.info(f"{telegram_id} botni bloklagan, to'xtatildi")
        await deactivate_user(telegram_id)
    except Exception as e:
        logger.error(f"{telegram_id} ga xabar yuborilmadi: {e}")
    return False


async def handle_bad_login(telegram_id: int):
    """eStudy paroli o'zgargan bo'lsa: tekshiruvni to'xtatadi va talabaga aytadi."""
    await deactivate_user(telegram_id)
    await send_to_user(
        telegram_id,
        "⚠️ eStudy'ga kirib bo'lmadi (login yoki parol o'zgargan).\n"
        "Eslatmalar to'xtatildi. Qayta ulash uchun /start bosing.",
    )