import asyncio
import time
from collections import Counter
from datetime import datetime, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from bot.admin import alert_admin
from bot.keyboards import open_assignment
from bot.user_notifier import send_reminders, send_to_user
from services.upload_service import process_followups
from config import config
from database import admin_repo, repository as repo
from services.reminder_service import find_user_reminders
from services.stats_service import EV_REMINDER_SENT, KV_LAST_SYNC_OK, KV_LAST_SYNC_RUN
from services.sync_service import BAD_LOGIN, ERROR, OK, UNAVAILABLE, sync_and_notify
from utils.logger import get_logger

logger = get_logger(__name__)

# Bir vaqtda ikkita bir xil tekshiruv ishlamasin (scheduler'dan tashqari, qo'shimcha himoya)
_sync_lock = asyncio.Lock()
_reminder_lock = asyncio.Lock()


async def sync_job():
    """Har soatda: har bir talaba uchun eStudy'ni tekshiradi, bazani yangilaydi va
    faol oynaga (7 kun) kirgan yangi vazifalar haqida xabar yuboradi."""
    if _sync_lock.locked():
        logger.warning("sync_job: oldingi tekshiruv hali tugamagan, bu safar o'tkazib yuborildi")
        return
    async with _sync_lock:
        logger.info("sync_job ishga tushdi")
        users = await repo.get_all_users()
        started = time.monotonic()
        results = await _for_all_users(users, _sync_one, "sync_job")
        stats = Counter(results)
        logger.info(f"sync_job tugadi: {len(users)} talaba, {time.monotonic() - started:.0f} s, "
                    f"natija: {dict(stats)}")

        now_iso = datetime.now(timezone.utc).isoformat()
        await admin_repo.kv_set(KV_LAST_SYNC_RUN, now_iso)
        if stats[OK]:
            await admin_repo.kv_set(KV_LAST_SYNC_OK, now_iso)
        for user, status in zip(users, results):
            await admin_repo.add_event(f"sync_{status}", user.telegram_id)
        await admin_repo.prune_events(days=180)

        if users and stats[UNAVAILABLE] == len(users):
            await alert_admin("estudy_down", "eStudy'ga hech bir talaba nomidan kirib bo'lmadi "
                                             "(sayt ishlamayapti yoki internet yo'q).")
        if stats[ERROR]:
            await alert_admin("sync_error", f"Sinxronlashda {stats[ERROR]} ta kutilmagan xato. "
                                            "Batafsil: logs/bot.log")
        if stats[BAD_LOGIN]:
            logger.info(f"{stats[BAD_LOGIN]} talabaning paroli eStudy'da o'zgargan")


async def _sync_one(user) -> str:
    status, _ = await sync_and_notify(user)
    return status


async def reminder_job():
    """Muddatga 24 soat (mustaqil ishlar) va 2 soat qolgan, topshirilmagan vazifalar uchun eslatma.
    Bir talabaga bir vaqtda bir nechta bo'lsa, har tur bitta xabarga jamlanadi."""
    if _reminder_lock.locked():
        logger.warning("reminder_job: oldingisi hali tugamagan, o'tkazib yuborildi")
        return
    async with _reminder_lock:
        logger.info("reminder_job ishga tushdi")
        users = await repo.get_all_users()
        await _for_all_users(users, _remind_one, "reminder_job")
        # Mustaqil ish: fayl tasdiqlangandan 2 soat keyingi eslatmalar (bazada rejalashtirilgan)
        try:
            n = await process_followups(_send_followup)
            if n:
                logger.info(f"Mustaqil ish eslatmalari yuborildi: {n}")
        except Exception as e:
            logger.exception(f"Mustaqil ish eslatmalarida xato: {e!r}")


async def _send_followup(telegram_id: int, text: str, url: str) -> bool:
    ok = await send_to_user(telegram_id, text, reply_markup=open_assignment(url))
    if ok:
        await admin_repo.add_event(EV_REMINDER_SENT, telegram_id, "independent_2h")
    return ok


async def _remind_one(user):
    if not user.notify:
        return  # talaba eslatmalarni o'chirib qo'ygan; eStudy'ga ham bormaymiz
    due_by_kind = await find_user_reminders(user)
    for kind, due in due_by_kind.items():
        # Faqat hammasi yetib borgandan keyin belgilaymiz, aks holda keyingi safar qayta uriniladi
        if await send_reminders(user.telegram_id, due, kind):
            for a in due:
                await repo.mark_reminder_sent(user.telegram_id, a.assign_id, kind)
                await admin_repo.add_event(EV_REMINDER_SENT, user.telegram_id, f"{kind}:{a.assign_id}")


async def _for_all_users(users, handler, job_name: str) -> list:
    """Har bir talaba uchun handler'ni ishga tushiradi: bir vaqtda ko'pi bilan
    config.SYNC_CONCURRENCY tasi, shunda eStudy'ga yuk cheklangan bo'ladi.
    Bitta talabadagi xato boshqalarga ta'sir qilmaydi. Natijalar ro'yxatini qaytaradi."""
    limit = asyncio.Semaphore(config.SYNC_CONCURRENCY)

    async def run(user):
        async with limit:
            try:
                return await handler(user)
            except Exception as e:
                logger.exception(f"{job_name} xatosi ({user.telegram_id}): {e!r}")
                return ERROR
            finally:
                await asyncio.sleep(1)  # eStudy'ni urib yubormaslik uchun kichik pauza

    return await asyncio.gather(*(run(u) for u in users))


def setup_scheduler() -> AsyncIOScheduler:
    """Ikkala vazifa ham bot ishga tushishi bilan DARHOL bir marta ishlaydi, keyin intervalda.
    max_instances=1: oldingisi tugamagan bo'lsa, yangisi ustiga boshlanmaydi.
    coalesce=True: bot uxlab qolib bir necha marta o'tkazib yuborilsa, bittasi bajariladi."""
    scheduler = AsyncIOScheduler(timezone=config.TIMEZONE)
    now = datetime.now(scheduler.timezone)
    common = dict(max_instances=1, coalesce=True, misfire_grace_time=300)
    scheduler.add_job(sync_job, "interval", minutes=config.SYNC_INTERVAL_MINUTES,
                      id="sync_job", next_run_time=now, **common)
    scheduler.add_job(reminder_job, "interval", minutes=config.REMINDER_INTERVAL_MINUTES,
                      id="reminder_job", next_run_time=now, **common)
    return scheduler
