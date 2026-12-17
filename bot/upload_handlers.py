"""📤 Fayl topshirish: fan -> topshiriq -> fayl -> tasdiqlash -> eStudy (yoki qo'lda yuklash).

Callback'lar (hammasi server tomonida egaga tekshiriladi):
  up:c:<assign_id>  — fan (kalit: shu fandagi talabaning vazifasi)
  up:a:<assign_id>  — topshiriq tanlandi
  up:go:<upload_id> — "eStudy'ga yuklash" (tasdiq)
  up:no:<upload_id> — bekor qilish
  up:v:<upload_id>  — eStudy'dagi holatni tekshirish
  up:r:<upload_id>  — qayta urinish
  up:mine / up:list — mening fayllarim / fanlar ro'yxati
"""
from html import escape

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.handlers import _active_user
from bot.instance import bot
from bot.keyboards import BTN_SUBMIT
from database.upload_repo import (FAILED, REMOVED, RETRY, SAVED_MANUAL, STATUS_LABELS, SUCCESS,
                                  get_upload, list_user_uploads)
from services import upload_service as svc
from utils.timeutils import format_local

router = Router()


class UploadFlow(StatesGroup):
    waiting_file = State()


def _btn(text, data=None, url=None):
    return InlineKeyboardButton(text=text, callback_data=data) if data else InlineKeyboardButton(text=text, url=url)


def _kb(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[list(r) for r in rows])


async def _download(file_id: str) -> bytes:
    """Faylni faqat haqiqatan eStudy'ga yuklash paytida, xotiraga oladi (diskda nusxa qolmaydi)."""
    buf = await bot.download(file_id)
    return buf.read()


# ---------- 1. Fanlar ----------

async def _courses_view(telegram_id: int):
    courses = await svc.courses_for_upload(telegram_id)
    if not courses:
        return ("📤 Topshirish uchun ochiq topshiriq topilmadi.\n"
                "(Ro'yxat eStudy'dan har soatda yangilanadi; 🔄 Yangilash tugmasi ham bor.)",
                _kb([_btn("📂 Mening fayllarim", "up:mine")]))
    rows = [[_btn(name[:60], f"up:c:{key}")] for name, key in courses]
    rows.append([_btn("📂 Mening fayllarim", "up:mine")])
    return "📤 <b>Fayl topshirish</b>\n\nFanni tanlang:", InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(F.text == BTN_SUBMIT)
async def btn_submit(message: Message, state: FSMContext):
    if not await _active_user(message):
        return
    await state.clear()
    text, kb = await _courses_view(message.from_user.id)
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data == "up:list")
async def up_list(call: CallbackQuery, state: FSMContext):
    await state.clear()
    text, kb = await _courses_view(call.from_user.id)
    await call.message.edit_text(text, reply_markup=kb)
    await call.answer()


# ---------- 2. Fandagi topshiriqlar (turlari alohida) ----------

@router.callback_query(F.data.startswith("up:c:"))
async def up_course(call: CallbackQuery):
    try:
        key = int(call.data.split(":")[2])
    except ValueError:
        return await call.answer("Xato so'rov", show_alert=True)
    course, items = await svc.assignments_of_course_by_key(call.from_user.id, key)
    if not course:
        return await call.answer("Bu fan sizning ro'yxatingizda yo'q.", show_alert=True)
    rows = []
    for kind in (svc.KIND_LAB, svc.KIND_PRACTICAL, svc.KIND_INDEPENDENT, svc.KIND_OTHER):
        for a in [x for x in items if svc.classify(x) == kind]:
            label = f"{svc.KIND_LABELS[kind].split()[0]} {a.title[:45]} — {format_local(a.deadline)}"
            rows.append([_btn(label, f"up:a:{a.assign_id}")])
    rows.append([_btn("⬅️ Fanlar", "up:list")])
    await call.message.edit_text(f"📤 <b>{escape(course)}</b>\n\nTopshiriqni tanlang:",
                                 reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await call.answer()


# ---------- 3. Topshiriq kartasi -> fayl kutish ----------

def _assignment_card(a) -> str:
    kind = svc.classify(a)
    number = svc.work_number(a.title)
    return (f"<b>Fan:</b> {escape(a.course_name)}\n"
            f"<b>Turi:</b> {svc.KIND_LABELS[kind]}" + (f" №{number}" if number else "") + "\n"
            f"<b>Topshiriq:</b> {escape(a.title)}\n"
            f"<b>Muddat:</b> {format_local(a.deadline)}\n"
            f"<b>Holat:</b> {'topshirilgan' if a.submitted else 'topshirilmagan'}")


@router.callback_query(F.data.startswith("up:a:"))
async def up_assignment(call: CallbackQuery, state: FSMContext):
    try:
        assign_id = int(call.data.split(":")[2])
    except ValueError:
        return await call.answer("Xato so'rov", show_alert=True)
    a = await svc.get_own_assignment(call.from_user.id, assign_id)
    if not a:
        return await call.answer("Bu topshiriq sizning ro'yxatingizda yo'q.", show_alert=True)
    await state.set_state(UploadFlow.waiting_file)
    await state.update_data(assign_id=a.assign_id)
    await call.message.edit_text(
        _assignment_card(a) + "\n\n📎 Endi faylni shu chatga <b>hujjat (fayl)</b> sifatida yuboring.\n"
        f"Ko'pi bilan {svc.config.MAX_UPLOAD_MB} MB. Bekor qilish: /cancel",
        reply_markup=_kb([_btn("📄 eStudy'da ochish", url=a.url)], [_btn("⬅️ Orqaga", "up:list")]))
    await call.answer()


# ---------- 4. Fayl keldi -> tasdiqlash kartasi ----------

@router.message(UploadFlow.waiting_file, F.document)
async def up_got_file(message: Message, state: FSMContext):
    data = await state.get_data()
    doc = message.document
    try:
        received = await svc.receive_file(message.from_user.id, data.get("assign_id", 0),
                                          doc.file_id, doc.file_unique_id, doc.file_name or "fayl",
                                          doc.file_size or 0)
    except svc.UploadError as e:
        await message.answer(f"⚠️ {e}\n\nBoshqa fayl yuboring yoki /cancel.")
        return
    await state.clear()
    up = received.upload
    text = (
        "📋 <b>Tasdiqlang</b>\n\n"
        f"<b>Fan:</b> {escape(up.course_name)}\n"
        f"<b>Turi:</b> {svc.KIND_LABELS[up.kind]}" + (f" №{up.work_number}" if up.work_number else "") + "\n"
        f"<b>Topshiriq:</b> {escape(up.title)}\n"
        f"<b>Fayl:</b> {escape(up.file_name)} ({up.file_size / 1024:.0f} KB)\n"
        f"<b>eStudy topshiriq ID:</b> {up.assign_id}"
    )
    if received.previous:
        text += (f"\n\n⚠️ Bu topshiriqqa avval «{escape(received.previous.file_name)}» yuborilgan "
                 f"({STATUS_LABELS.get(received.previous.status, '')}). "
                 "Tasdiqlasangiz, yangi fayl ishlatiladi.")
    await message.answer(text, reply_markup=_kb(
        [_btn("⬆️ eStudy'ga yuklash", f"up:go:{up.id}")], [_btn("❌ Bekor qilish", f"up:no:{up.id}")]))


@router.message(UploadFlow.waiting_file)
async def up_not_a_file(message: Message, state: FSMContext):
    if message.text and message.text.startswith("/"):
        await state.clear()
        await message.answer("Bekor qilindi.")
        return
    await message.answer("📎 Iltimos, faylni <b>hujjat</b> sifatida yuboring (rasm emas). Bekor qilish: /cancel")


# ---------- 5. Tasdiq, natija, tekshirish ----------

def _result_view(result) -> tuple:
    up = result.upload
    if result.status == SAVED_MANUAL:
        text = ("📥 <b>Fayl qabul qilindi va topshiriqqa biriktirildi.</b>\n\n"
                "ℹ️ eStudy'ga avtomatik yuklash hozircha yoqilmagan (real tizimda tekshirilmagan), "
                "shuning uchun fayl eStudy'ga <b>yuborilmadi</b>.\n\n"
                "Qo'lda yuklash:\n1) «eStudy'da ochish» tugmasini bosing\n"
                "2) «Add submission / Topshiriq qo'shish»\n3) faylni yuklang va saqlang\n"
                "4) bo'lsa, «Submit / Topshirish»ni bosing\n5) bu yerda «Holatni tekshirish»ni bosing")
    elif result.status == SUCCESS:
        text = "✅ <b>Muvaffaqiyatli!</b> eStudy topshiriq holati: topshirilgan."
    elif result.status == RETRY:
        text = f"🔁 {escape(result.message)}"
    elif result.status == FAILED:
        text = f"❌ Yuklanmadi: {escape(result.message)}\nFaylni eStudy'ga qo'lda yuklashingiz mumkin."
    else:
        text = escape(result.message)
    rows = []
    if up:
        url = f"https://estudy.iiau.uz/mod/assign/view.php?id={up.assign_id}"
        rows.append([_btn("📄 eStudy'da ochish", url=url)])
        if up.status in (SAVED_MANUAL, RETRY, FAILED):
            rows.append([_btn("🔄 Holatni tekshirish", f"up:v:{up.id}")])
        if up.status in (RETRY, FAILED) and svc.config.ESTUDY_UPLOAD_ENABLED:
            rows.append([_btn("🔁 Qayta urinish", f"up:r:{up.id}")])
        if up.status == SUCCESS:
            rows.append([_btn("🗑 Topshirishni bekor qilish", f"up:rm:{up.id}")])
    return text, InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


async def _id_from(call: CallbackQuery) -> int | None:
    try:
        return int(call.data.split(":")[2])
    except ValueError:
        await call.answer("Xato so'rov", show_alert=True)
        return None


@router.callback_query(F.data.startswith("up:go:"))
async def up_go(call: CallbackQuery):
    user = await _active_user(call.message, call.from_user.id)
    upload_id = await _id_from(call)
    if not user or upload_id is None:
        return await call.answer()
    await call.answer("⏳")
    await call.message.edit_reply_markup(reply_markup=None)  # qayta bosilmasin
    result = await svc.confirm_and_upload(user, upload_id, _download)
    text, kb = _result_view(result)
    await call.message.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("up:r:"))
async def up_retry(call: CallbackQuery):
    user = await _active_user(call.message, call.from_user.id)
    upload_id = await _id_from(call)
    if not user or upload_id is None:
        return await call.answer()
    await call.answer("⏳")
    result = await svc.retry_upload(user, upload_id, _download)
    text, kb = _result_view(result)
    await call.message.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("up:no:"))
async def up_no(call: CallbackQuery):
    upload_id = await _id_from(call)
    if upload_id is None:
        return
    ok = await svc.cancel(call.from_user.id, upload_id)
    await call.message.edit_text("🚫 Bekor qilindi. Fayl eStudy'ga yuborilmadi." if ok
                                 else "Bu fayl bo'yicha so'rov allaqachon bajarilgan.")
    await call.answer()


@router.callback_query(F.data.startswith("up:v:"))
async def up_verify(call: CallbackQuery):
    user = await _active_user(call.message, call.from_user.id)
    upload_id = await _id_from(call)
    if not user or upload_id is None:
        return await call.answer()
    await call.answer("⏳ eStudy tekshirilmoqda...")
    result = await svc.check_on_estudy(user, upload_id)
    if result.status == SUCCESS:
        await call.message.answer("✅ eStudy'da topshirilgan holatda. Fayl holati yangilandi.")
    else:
        await call.message.answer(f"ℹ️ {escape(result.message)}")


@router.callback_query(F.data == "up:mine")
async def up_mine(call: CallbackQuery):
    uploads = await list_user_uploads(call.from_user.id)  # faqat o'ziniki
    if not uploads:
        text = "📂 Siz hali fayl yubormagansiz."
    else:
        text = "📂 <b>Mening fayllarim</b>\n\n" + "\n".join(
            f"• {escape(u.course_name[:25])} — {escape(u.title[:35])}\n"
            f"   {escape(u.file_name[:40])}: {STATUS_LABELS.get(u.status, u.status)}"
            for u in uploads)
    rows = [[_btn(f"🗑 Bekor qilish: {u.title[:35]}", f"up:rm:{u.id}")]
            for u in uploads if u.status == SUCCESS]
    rows.append([_btn("⬅️ Fanlar", "up:list")])
    await call.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await call.answer()


# ---------- 6. eStudy'dagi topshirishni bekor qilish (tasdiq bilan) ----------

@router.callback_query(F.data.startswith("up:rm:"))
async def up_remove_ask(call: CallbackQuery):
    upload_id = await _id_from(call)
    if upload_id is None:
        return
    up = await get_upload(call.from_user.id, upload_id)  # faqat o'ziniki
    if not up or up.status != SUCCESS:
        return await call.answer("Bu topshirishni bekor qilib bo'lmaydi.", show_alert=True)
    await call.message.answer(
        "❓ <b>Rostdan ham bekor qilasizmi?</b>\n\n"
        f"<b>Fan:</b> {escape(up.course_name)}\n<b>Topshiriq:</b> {escape(up.title)}\n"
        f"<b>Fayl:</b> {escape(up.file_name)}\n\n"
        "eStudy'dagi topshirish olib tashlanadi va ish <b>topshirilmagan</b> holatga qaytadi.",
        reply_markup=_kb([_btn("🗑 Ha, bekor qilish", f"up:rmy:{up.id}")],
                         [_btn("↩️ Yo'q, qoldirish", f"up:rmn:{up.id}")]))
    await call.answer()


@router.callback_query(F.data.startswith("up:rmn:"))
async def up_remove_no(call: CallbackQuery):
    await call.message.edit_text("👍 Topshirish o'z holicha qoldi.")
    await call.answer()


@router.callback_query(F.data.startswith("up:rmy:"))
async def up_remove_yes(call: CallbackQuery):
    user = await _active_user(call.message, call.from_user.id)
    upload_id = await _id_from(call)
    if not user or upload_id is None:
        return await call.answer()
    await call.answer("⏳")
    await call.message.edit_reply_markup(reply_markup=None)  # qayta bosilmasin
    result = await svc.remove_submission(user, upload_id)
    if result.status == REMOVED:
        await call.message.answer("🗑 eStudy'dagi topshirish bekor qilindi. Ish endi <b>topshirilmagan</b> holatda.\n"
                                  "Yangi faylni 📤 Fayl topshirish orqali yuborishingiz mumkin.")
    else:
        await call.message.answer(f"⚠️ {escape(result.message)}")
