"""Admin'ga xato haqida xabar (ixtiyoriy: .env da ADMIN_CHAT_ID bo'lsa).
Bir xil xato haqida ko'pi bilan 3 soatda bir marta yoziladi — spam bo'lmasin."""
import time

from config import config
from utils.logger import get_logger

logger = get_logger(__name__)

ALERT_COOLDOWN = 3 * 3600  # soniya
_last_alert: dict[str, float] = {}


async def alert_admin(key: str, text: str):
    """key: xato turi (masalan "estudy_down"). Xato logga har doim yoziladi."""
    logger.error(f"[ADMIN] {text}")
    if not config.ADMIN_CHAT_ID:
        return
    now = time.monotonic()
    if now - _last_alert.get(key, -ALERT_COOLDOWN) < ALERT_COOLDOWN:
        return
    _last_alert[key] = now
    from bot.user_notifier import send_to_user  # aylanma importdan qochish uchun shu yerda
    await send_to_user(config.ADMIN_CHAT_ID, f"🛠 <b>Bot xatosi</b>\n\n{text}")
