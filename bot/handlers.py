import asyncio
import time
from datetime import datetime, timedelta, timezone
from html import escape

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, LinkPreviewOptions, Message, ReplyKeyboardRemove

from bot.keyboards import (
    BACK_TO_COURSES, BTN_ALL, BTN_GRADES, BTN_INDEPENDENT, BTN_LABS, BTN_LOGOUT, BTN_NOTIFY,
    BTN_REFRESH, BTN_SOON, LOGOUT_CONFIRM, courses_keyboard, menu_for, notify_keyboard,
)
from database import admin_repo, repository as repo
from services.admin_service import is_staff
from services.locks import estudy_lock
from estudy.html_provider import EstudyClient, EstudyUnavailable, LoginError
from services.assignment_kind import is_independent
from services.crypto_service import encrypt
from services.grades_service import fetch_courses, fetch_grades, format_grades
from services.sync_service import BAD_LOGIN, OK, UNAVAILABLE, sync_and_notify, sync_user
from utils.logger import get_logger
from utils.timeutils import active_window_end, format_local, is_active, is_overdue

logger = get_logger(__name__)
router = Router()

HELP_TEXT = (
    "ℹ️ <b>Men nima qilaman</b>\n\n"
    "• eStudy'da yangi vazifa chiqqanda xabar beraman\n"
    "• Muddatga 2 soat qolganda eslataman (faqat topshirmagan bo'lsangiz)\n"
    "• Mustaqil ishlar uchun 1 kun oldin ham eslataman\n"
    "  (bularni «Bildirishnoma sozlamalari»da o'chirib qo'yish mumkin)\n\n"
    "<b>Tugmalar</b>\n"
    f"{BTN_ALL} — topshirilmagan barcha vazifalar\n"
    f"{BTN_SOON} — muddati 24 soat ichida tugaydiganlar\n"
    f"{BTN_LABS} — laboratoriya va amaliy topshiriqlar\n"
    f"{BTN_INDEPENDENT} — mustaqil ishlar\n"
    f"{BTN_GRADES} — fanlar bo'yicha baholar va ustoz izohlari\n"
    "📤 Fayl topshirish — laboratoriya/mustaqil ish faylini topshiriqqa biriktirish\n"
    f"{BTN_REFRESH} — eStudy'ni hozir tekshirish\n"
    f"{BTN_NOTIFY} — avtomatik xabarlarni yoqish/o'chirish\n"
    f"{BTN_LOGOUT} — parol va ma'lumotlarimni o'chirish"
)

REFRESH_COOLDOWN = 60  # soniya: bitta talaba eStudy'ni tez-tez urmasligi uchun
_last_refresh: dict[int, float] = {}

COURSES_CACHE_SECONDS = 600  # fanlar ro'yxati 10 daqiqa eslab qolinadi
_courses_cache: dict[int, tuple[float, list]] = {}


class Reg(StatesGroup):
    login = State()
    password = State()


def _try_login(login: str, password: str):
    with EstudyClient(login, password):
        pass


def _format_block(items) -> str:
    return "\n\n".join(
        f"• <b>{escape(a.course_name)}</b>: {escape(a.title)}\n"
        f"   ⏰ {format_local(a.deadline)}"
        for a in items
    )


@router.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext):
    if message.chat.type != "private":
        await message.answer("Iltimos, menga shaxsiy chatda yozing: /start")
        return

    user = await repo.get_user(message.from_user.id)
    # O'chirilgan (parol o'zgargan) talaba qayta ro'yxatdan o'tishi kerak
    if user and user.is_active:
        await message.answer(
            "Siz allaqachon ulangansiz ✅\nPastdagi tugmalardan foydalaning 👇",
            reply_markup=menu_for(await is_staff(message.from_user.id)),
        )
        return

    await state.set_state(Reg.login)
    await message.answer(
        "👋 Salom! Men eStudy deadline eslatuvchi botman.\n\n"
        "• Yangi vazifa chiqqanda xabar beraman\n"
        "• Muddatga 2 soat qolganda eslataman (faqat topshirmagan bo'lsangiz)\n"
        "• Mustaqil ishlar uchun 1 kun oldin ham eslataman\n\n"
        "🔐 Parolingiz shifrlangan holda saqlanadi, istalgan vaqtda /logout "
        "bilan butunlay o'chirasiz.\n\n"
        "Boshlash uchun eStudy <b>loginingizni</b> yozing:\n"
        "(bekor qilish: /cancel)",
        reply_markup=ReplyKeyboardRemove(),
    )


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Bekor qilindi.")


@router.message(Reg.login)
async def got_login(message: Message, state: FSMContext):
    if not message.text or message.text.startswith("/"):
        await message.answer("Login matn ko'rinishida bo'lishi kerak. Qayta yozing:")
        return
    await state.update_data(login=message.text.strip())
    await state.set_state(Reg.password)
    await message.answer("Endi eStudy <b>parolingizni</b> yozing (xabar darhol o'chiriladi):")


@router.message(Reg.password)
async def got_password(message: Message, state: FSMContext):
    password = (message.text or "").strip()

    # Parol xabarini darhol o'chiramiz
    try:
        await message.delete()
    except Exception:
        pass

    data = await state.get_data()
    login = data["login"]
    await state.clear()

    if not password:
        await message.answer("Parol bo'sh. Qaytadan /start bosing.")
        return

    wait = await message.answer("⏳ eStudy'ga kirib tekshiryapman...")

    try:
        async with estudy_lock(message.from_user.id):
            await asyncio.to_thread(_try_login, login, password)
    except LoginError:
        await wait.edit_text("❌ Login yoki parol noto'g'ri. Qaytadan /start bosing.")
        return
    except EstudyUnavailable:
        await wait.edit_text("⚠️ eStudy hozir javob bermayapti. Birozdan keyin /start bosing.")
        return
    except Exception:
        await wait.edit_text("⚠️ eStudy bilan bog'lanib bo'lmadi. Keyinroq /start bosing.")
        return

    await repo.add_user(message.from_user.id, login, encrypt(password))
    await admin_repo.touch_user(message.from_user.id, message.from_user.username or "",
                                message.from_user.full_name or "")
    await admin_repo.audit(message.from_user.id, "register", message.from_user.id)
    user = await repo.get_user(message.from_user.id)
    await sync_user(user, initial=True)  # mavjud vazifalar haqida xabar yuborilmaydi

    await wait.edit_text(
        "✅ Ulandi! Yangi vazifalar va deadline eslatmalari shu yerga keladi.\n"
        f"Ularni xohlagan payt «{BTN_NOTIFY}» bo'limida o'chirib qo'yishingiz mumkin."
    )
    await message.answer("Pastdagi tugmalardan foydalaning 👇",
                         reply_markup=menu_for(await is_staff(message.from_user.id)))


# ---------- Chiqish ----------

@router.message(Command("logout"))
@router.message(F.text == BTN_LOGOUT)
async def cmd_logout(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Parolingiz va barcha ma'lumotlaringiz o'chiriladi, eslatmalar to'xtaydi. Ishonchingiz komilmi?",
        reply_markup=LOGOUT_CONFIRM,
    )


@router.callback_query(F.data == "logout:yes")
async def logout_yes(call: CallbackQuery):
    await repo.remove_user(call.from_user.id)
    await admin_repo.audit(call.from_user.id, "logout", call.from_user.id)
    await call.message.edit_text("🗑 Parolingiz va barcha ma'lumotlaringiz o'chirildi.")
    await call.message.answer("Qayta ulash: /start", reply_markup=ReplyKeyboardRemove())
    await call.answer()


@router.callback_query(F.data == "logout:no")
async def logout_no(call: CallbackQuery):
    await call.message.edit_text("👍 Bekor qilindi, hammasi joyida.")
    await call.answer()


# ---------- Vazifalar ro'yxatlari ----------

async def _send_list(message: Message, title: str, items, empty_text: str):
    """Ro'yxatni yuboradi; uzun bo'lsa, Telegram limitidan oshmasligi uchun bo'lib yuboradi."""
    if not items:
        await message.answer(empty_text)
        return
    text = f"{title} ({len(items)} ta)\n\n"
    for a in items:
        block = (f"• <b>{escape(a.course_name)}</b>: {escape(a.title)}\n"
                 f"   ⏰ {format_local(a.deadline)}\n\n")
        if len(text) + len(block) > 3500:
            await message.answer(text)
            text = ""
        text += block
    await message.answer(text)


async def _active_user(message: Message, telegram_id: int | None = None):
    """Ulangan va faol talaba. Aks holda nima qilish kerakligini aytadi va None qaytaradi."""
    user = await repo.get_user(telegram_id or message.from_user.id)
    if not user:
        await message.answer("Avval /start bosib ulaning.", reply_markup=ReplyKeyboardRemove())
        return None
    if not user.is_active:
        await message.answer(
            "⚠️ eStudy'ga kirib bo'lmayapti (parol o'zgargan bo'lishi mumkin).\n"
            "Qayta ulanish uchun /start bosing.",
            reply_markup=ReplyKeyboardRemove(),
        )
        return None
    return user


OVERDUE_SHOW_DAYS = 7  # "muddati o'tgan" bo'limida oxirgi necha kunlikni ko'rsatish


async def _split_pending(message: Message):
    """Talabaning topshirilmagan vazifalari uch guruhda: (faol oyna, keyinroq, muddati o'tgan).
    Ulanmagan bo'lsa None."""
    if not await _active_user(message):
        return None
    now = datetime.now(timezone.utc)
    pending = await repo.get_pending_assignments(message.from_user.id)
    active = [a for a in pending if is_active(a.deadline, now)]
    later = [a for a in pending if a.deadline > active_window_end(now)]
    overdue = [a for a in pending
               if is_overdue(a.deadline, now) and now - a.deadline <= timedelta(days=OVERDUE_SHOW_DAYS)]
    return active, later, overdue


async def _upcoming(message: Message):
    """Faol oynadagi (bugun ... +7 kun) topshirilmagan vazifalar. Ulanmagan bo'lsa None."""
    split = await _split_pending(message)
    return split[0] if split else None


@router.message(Command("vazifalar"))
@router.message(F.text == BTN_ALL)
async def cmd_assignments(message: Message):
    split = await _split_pending(message)
    if split is None:
        return
    upcoming, later, overdue = split

    tasks = [a for a in upcoming if not is_independent(a)]
    independent = [a for a in upcoming if is_independent(a)]

    parts = []
    if tasks:
        parts.append("📋 <b>Laboratoriya va amaliy topshiriqlar</b>\n\n" + _format_block(tasks))
    if independent:
        parts.append("📚 <b>Mustaqil ishlar</b>\n\n" + _format_block(independent))
    if not parts:
        parts.append("Keyingi 7 kunda topshiriladigan vazifa yo'q. 🎉")
    if overdue:
        parts.append(f"⌛ <b>Muddati o'tgan (oxirgi {OVERDUE_SHOW_DAYS} kun)</b>\n\n" + _format_block(overdue))
    if later:
        parts.append(f"🗓 Yana <b>{len(later)} ta</b> vazifaning muddati 7 kundan keyin — "
                     "muddati yaqinlashganda xabar beraman.")

    text = "\n\n➖➖➖➖➖➖\n\n".join(parts)
    if len(text) <= 3500:
        await message.answer(text)
    else:  # juda uzun bo'lsa, bo'limlarni alohida yuboramiz
        if tasks:
            await _send_list(message, "📋 <b>Laboratoriya va amaliy topshiriqlar</b>", tasks, "")
        if independent:
            await _send_list(message, "📚 <b>Mustaqil ishlar</b>", independent, "")
        if overdue:
            await _send_list(message, "⌛ <b>Muddati o'tgan</b>", overdue, "")


@router.message(F.text == BTN_SOON)
async def btn_soon(message: Message):
    upcoming = await _upcoming(message)
    if upcoming is None:
        return
    limit = datetime.now(timezone.utc) + timedelta(hours=24)
    await _send_list(message, "⏰ <b>Muddati 24 soat ichida</b>",
                     [a for a in upcoming if a.deadline <= limit],
                     "24 soat ichida tugaydigan topshirilmagan vazifa yo'q. 😌")


@router.message(F.text == BTN_LABS)
async def btn_labs(message: Message):
    upcoming = await _upcoming(message)
    if upcoming is None:
        return
    await _send_list(message, "🧪 <b>Laboratoriya va amaliy topshiriqlar</b>",
                     [a for a in upcoming if not is_independent(a)],
                     "Topshirilmagan laboratoriya yo'q. 🎉")


@router.message(F.text == BTN_INDEPENDENT)
async def btn_independent(message: Message):
    upcoming = await _upcoming(message)
    if upcoming is None:
        return
    await _send_list(message, "📚 <b>Mustaqil ishlar</b>",
                     [a for a in upcoming if is_independent(a)],
                     "Topshirilmagan mustaqil ish yo'q. 🎉")


# ---------- Baholar ----------

async def _courses(user, refresh: bool = False):
    """Talabaning fanlari (10 daqiqa eslab qolinadi, eStudy'ga har safar bormaslik uchun)."""
    cached = _courses_cache.get(user.telegram_id)
    if cached and not refresh and time.monotonic() - cached[0] < COURSES_CACHE_SECONDS:
        return cached[1]
    courses = await fetch_courses(user)
    _courses_cache[user.telegram_id] = (time.monotonic(), courses)
    return courses


def _estudy_error_text(e: Exception) -> str:
    if isinstance(e, LoginError):
        return "⚠️ eStudy login yoki parol noto'g'ri. Qayta ulanish uchun /start bosing."
    if isinstance(e, EstudyUnavailable):
        return "⚠️ eStudy hozir javob bermayapti. Birozdan keyin qayta urinib ko'ring."
    return "⚠️ Ma'lumotni olib bo'lmadi. Birozdan keyin qayta urinib ko'ring."


@router.message(F.text == BTN_GRADES)
async def btn_grades(message: Message):
    user = await _active_user(message)
    if not user:
        return
    wait = await message.answer("⏳ Fanlaringizni eStudy'dan olyapman...")
    try:
        courses = await _courses(user, refresh=True)
    except Exception as e:
        logger.warning(f"Fanlarni olishda xato ({user.telegram_id}): {e}")
        await wait.edit_text(_estudy_error_text(e))
        return
    if not courses:
        await wait.edit_text("eStudy'da sizga biriktirilgan fan topilmadi.")
        return
    await wait.edit_text("📊 <b>Baholar</b>\n\nFanni tanlang:", reply_markup=courses_keyboard(courses))


@router.callback_query(F.data == "gr:list")
async def grades_list(call: CallbackQuery):
    user = await _active_user(call.message, call.from_user.id)
    if not user:
        return await call.answer()
    try:
        courses = await _courses(user)
    except Exception as e:
        await call.message.edit_text(_estudy_error_text(e))
        return await call.answer()
    await call.message.edit_text("📊 <b>Baholar</b>\n\nFanni tanlang:", reply_markup=courses_keyboard(courses))
    await call.answer()


@router.callback_query(F.data.startswith("gr:"))
async def grades_course(call: CallbackQuery):
    user = await _active_user(call.message, call.from_user.id)
    if not user:
        return await call.answer()
    await call.answer("⏳ Baholar olinmoqda...")
    try:
        course_id = int(call.data.split(":", 1)[1])
        courses = dict(await _courses(user))
        # Ruxsat: faqat talabaning o'z fanlari (callback ma'lumotini soxtalashtirib bo'lmasin)
        if course_id not in courses:
            await call.message.edit_text("Bu fan sizning fanlaringiz orasida topilmadi.",
                                         reply_markup=BACK_TO_COURSES)
            return
        items = await fetch_grades(user, course_id)
    except Exception as e:
        logger.warning(f"Baholarni olishda xato ({user.telegram_id}): {e}")
        await call.message.edit_text(_estudy_error_text(e), reply_markup=BACK_TO_COURSES)
        return
    text = format_grades(courses[course_id], items)
    if len(text) > 4000:
        text = text[:3990] + "…"
    await call.message.edit_text(text, reply_markup=BACK_TO_COURSES,
                                 link_preview_options=LinkPreviewOptions(is_disabled=True))


# ---------- Bildirishnoma sozlamalari ----------

def _notify_text(enabled: bool) -> str:
    if enabled:
        return ("🔔 <b>Bildirishnomalar yoqilgan</b>\n\n"
                "• Yangi vazifa yuklanganda xabar olasiz\n"
                "• Muddatga 2 soat qolganda eslatma olasiz\n"
                "• Mustaqil ishlar uchun 1 kun oldin ham eslatma olasiz\n\n"
                "O'chirsangiz, vazifalar botda ko'rinib turaveradi — "
                "faqat avtomatik xabarlar to'xtaydi.")
    return ("🔕 <b>Bildirishnomalar o'chirilgan</b>\n\n"
            "Avtomatik xabar va eslatmalar kelmaydi. Vazifalaringiz, muddatlar va "
            "baholarni istalgan vaqtda pastdagi tugmalar orqali o'zingiz ko'rasiz.\n\n"
            "Xohlasangiz, istalgan payt qayta yoqishingiz mumkin.")


@router.message(F.text == BTN_NOTIFY)
async def btn_notify(message: Message):
    user = await _active_user(message)
    if not user:
        return
    await message.answer(_notify_text(user.notify), reply_markup=notify_keyboard(user.notify))


@router.callback_query(F.data.in_({"notify:on", "notify:off"}))
async def notify_toggle(call: CallbackQuery):
    enabled = call.data == "notify:on"
    if not await repo.get_user(call.from_user.id):
        return await call.answer("Avval /start bosib ulaning.", show_alert=True)
    await repo.set_notify(call.from_user.id, enabled)
    await call.message.edit_text(_notify_text(enabled), reply_markup=notify_keyboard(enabled))
    await call.answer("🔔 Yoqildi" if enabled else "🔕 O'chirildi")


# ---------- Yangilash va yordam ----------

@router.message(F.text == BTN_REFRESH)
async def btn_refresh(message: Message):
    user = await _active_user(message)
    if not user:
        return

    left = REFRESH_COOLDOWN - (time.monotonic() - _last_refresh.get(user.telegram_id, -REFRESH_COOLDOWN))
    if left > 0:
        await message.answer(f"⏳ Hozirgina tekshirildi. {int(left) + 1} soniyadan keyin qayta bosing.")
        return
    _last_refresh[user.telegram_id] = time.monotonic()

    wait = await message.answer("🔄 eStudy'ni tekshiryapman...")
    # Talaba o'zi so'radi — bildirishnoma sozlamasidan qat'i nazar ko'rsatamiz.
    # Soatlik tekshiruv bilan bir vaqtda bo'lsa ham, qulf tufayli xabar ikki marta ketmaydi.
    status, sent = await sync_and_notify(user, force_send=True)
    if status == UNAVAILABLE:
        await wait.edit_text("⚠️ eStudy hozir javob bermayapti. Birozdan keyin qayta urinib ko'ring.")
    elif status == BAD_LOGIN:
        await wait.delete()  # handle_bad_login o'zi tushuntirib yozdi
    elif status != OK:
        await wait.edit_text("⚠️ Tekshirib bo'lmadi. Birozdan keyin qayta urinib ko'ring.")
    elif sent:
        await wait.delete()
    else:
        await wait.edit_text("✅ Tekshirildi, yangi vazifa yo'q.")


@router.message(Command("help"))
async def btn_help(message: Message):
    await message.answer(HELP_TEXT)


@router.message(Command("id"))
async def cmd_id(message: Message):
    await message.answer(f"Chat ID: <code>{message.chat.id}</code>")