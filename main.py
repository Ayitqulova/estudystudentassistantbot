import asyncio

from aiogram.types import BotCommand

from config import config, validate_config
from database.db import init_db
from bot.instance import bot, dp
from bot.admin_handlers import router as admin_router
from bot.handlers import router
from bot.middlewares import AccessMiddleware
from bot.upload_handlers import router as upload_router
from scheduler.jobs import setup_scheduler
from services import stats_service
from utils.logger import get_logger

logger = get_logger(__name__)


async def main():
    validate_config()
    logger.info("Konfiguratsiya to'g'ri")

    await init_db()
    await stats_service.ensure_stats_since()
    logger.info(f"Baza tayyor: {config.DB_PATH}")
    if config.SUPER_ADMIN_ID:
        logger.info(f"Super Admin: {config.SUPER_ADMIN_ID}")
    else:
        logger.warning("SUPER_ADMIN_ID .env da ko'rsatilmagan — admin panel ishlamaydi")
    logger.info("eStudy'ga avtomatik fayl yuklash: "
                + ("YOQILGAN" if config.ESTUDY_UPLOAD_ENABLED else "o'chiq (qo'lda yuklash yo'riqnomasi)"))

    # Bloklash va faollik — har bir xabar va tugma uchun, handler'lardan oldin
    dp.message.outer_middleware(AccessMiddleware())
    dp.callback_query.outer_middleware(AccessMiddleware())
    # Holat (FSM) handler'lari bo'lgan routerlar avval: qidiruv va fayl kutish
    dp.include_router(admin_router)
    dp.include_router(upload_router)
    dp.include_router(router)
    # Telegram'dagi "Menu" tugmasida ko'rinadigan buyruqlar
    await bot.set_my_commands([
        BotCommand(command="start", description="Boshlash / menyu"),
        BotCommand(command="vazifalar", description="Topshirilmagan vazifalar"),
        BotCommand(command="help", description="Yordam"),
        BotCommand(command="cancel", description="Joriy amalni bekor qilish"),
        BotCommand(command="logout", description="Ma'lumotlarimni o'chirish"),
    ])

    # Tekshiruvlar bot ishga tushishi bilan darhol boshlanadi (fonda), bot esa shu zahoti
    # xabarlarga javob bera oladi. Holat bazada — qayta ishga tushganda hammasi davom etadi.
    scheduler = setup_scheduler()
    scheduler.start()
    stats_service.set_scheduler(scheduler)
    logger.info(f"Scheduler ishga tushdi: eStudy har {config.SYNC_INTERVAL_MINUTES} daqiqada, "
                f"eslatmalar har {config.REMINDER_INTERVAL_MINUTES} daqiqada")

    try:
        logger.info("Bot ishga tushdi, xabarlarni kutyapman...")
        await dp.start_polling(bot)
    finally:
        scheduler.shutdown(wait=False)
        await bot.session.close()
        logger.info("Bot to'xtatildi")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        pass
