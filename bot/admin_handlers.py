"""Admin / Super Admin paneli.

Xavfsizlik: HAR BIR handler avval rolni server tomonida tekshiradi; amallar esa
services.admin_service ichida yana tekshiriladi. Shuning uchun soxta callback
("adm:do:grant:123") yuborilsa ham, oddiy foydalanuvchi yoki Admin ruxsatsiz amal bajara olmaydi.
Muhim amallar (bloklash, Admin tayinlash/bekor qilish) oldidan tasdiqlash so'raladi.
"""
from datetime import datetime
from html import escape

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.keyboards import BTN_ADMIN, confirm_keyboard
from database import upload_repo
from services import admin_service as svc, stats_service
from services.admin_service import ADMIN, SUPER_ADMIN, PermissionDenied
from utils.timeutils import format_local

router = Router()

PAGE = 8
DENIED = "⛔ Bu bo'lim faqat administratorlar uchun."

ACTIONS = {  # amal -> (tasdiqlash savoli, natija matni)
    "block": ("bloklansinmi? U botdan foydalana olmaydi.", "bloklandi"),
    "unblock": ("blokdan chiqarilsinmi?", "blokdan chiqarildi"),
    "grant": ("Admin qilib tayinlansinmi?", "Admin qilib tayinlandi"),
    "revoke": ("Admin huquqi bekor qilinsinmi?", "Admin huquqi bekor qilindi"),
}


class AdminSearch(StatesGroup):
    query = State()


class AdminAdd(StatesGroup):
    telegram_id = State()


def _btn(text, data):
    return InlineKeyboardButton(text=text, callback_data=data)


def _panel_keyboard(role: str) -> InlineKeyboardMarkup:
    rows = [
        [_btn("👥 Foydalanuvchilar", "adm:users:0"), _btn("🔎 Qidirish", "adm:search")],
        [_btn("📊 Statistika", "adm:stats"), _btn("🟢 Bot holati", "adm:status")],
        [_btn("📤 Yuklashlar", "adm:uploads"), _btn("⚠️ Xatolar", "adm:errors")],
    ]
    if role == SUPER_ADMIN:
        rows.append([_btn("📈 Guruh holati", "adm:group"), _btn("📜 Audit jurnali", "adm:audit")])
        rows.append([_btn("🛡 Adminlar", "adm:admins"), _btn("➕ Admin qo'shish", "adm:addadmin")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


BACK = InlineKeyboardMarkup(inline_keyboard=[[_btn("⬅️ Panel", "adm:menu")]])


def _fmt(value) -> str:
    if not value:
        return "—"
    return format_local(datetime.fromisoformat(value))


async def _staff_or_deny(event) -> str | None:
    """Rolni qaytaradi; xodim bo'lmasa, rad javobini yuboradi va None qaytaradi."""
    role = await svc.role_of(event.from_user.id)
    if role in (ADMIN, SUPER_ADMIN):
        return role
    if isinstance(event, CallbackQuery):
        await event.answer(DENIED, show_alert=True)
    else:
        await event.answer(DENIED)
    return None


# ---------- Panel ----------

@router.message(Command("admin"))
@router.message(F.text == BTN_ADMIN)
async def admin_panel(message: Message, state: FSMContext):
    role = await _staff_or_deny(message)
    if not role:
        return
    await state.clear()
    title = "👑 Super Admin paneli" if role == SUPER_ADMIN else "🛡 Admin paneli"
    await message.answer(f"<b>{title}</b>", reply_markup=_panel_keyboard(role))


@router.callback_query(F.data == "adm:menu")
async def admin_menu_cb(call: CallbackQuery, state: FSMContext):
    role = await _staff_or_deny(call)
    if not role:
        return
    await state.clear()
    title = "👑 Super Admin paneli" if role == SUPER_ADMIN else "🛡 Admin paneli"
    await call.message.edit_text(f"<b>{title}</b>", reply_markup=_panel_keyboard(role))
    await call.answer()


# ---------- Foydalanuvchilar ro'yxati, qidiruv, karta ----------

def _user_line(u) -> str:
    name = escape(u.full_name or "—")
    uname = f" @{escape(u.username)}" if u.username else ""
    flags = ("⛔" if u.is_blocked else "") + ("🛡" if u.role == ADMIN else "") + \
            ("👑" if svc.is_super_admin(u.telegram_id) else "")
    return f"{flags}{name}{uname} — <code>{u.telegram_id}</code>"


def _users_keyboard(users, offset: int, has_more: bool) -> InlineKeyboardMarkup:
    rows = [[_btn(f"{(u.full_name or str(u.telegram_id))[:40]}", f"adm:user:{u.telegram_id}")]
            for u in users]
    nav = []
    if offset > 0:
        nav.append(_btn("◀️", f"adm:users:{max(0, offset - PAGE)}"))
    if has_more:
        nav.append(_btn("▶️", f"adm:users:{offset + PAGE}"))
    if nav:
        rows.append(nav)
    rows.append([_btn("⬅️ Panel", "adm:menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data.startswith("adm:users:"))
async def admin_users(call: CallbackQuery):
    if not await _staff_or_deny(call):
        return
    try:
        offset = max(0, int(call.data.rsplit(":", 1)[1]))
    except ValueError:
        return await call.answer()
    users = await svc.list_users(call.from_user.id, offset, PAGE + 1)
    page, has_more = users[:PAGE], len(users) > PAGE
    text = "👥 <b>Foydalanuvchilar</b>\n\n" + ("\n".join(_user_line(u) for u in page) or "Hali yo'q.")
    await call.message.edit_text(text, reply_markup=_users_keyboard(page, offset, has_more))
    await call.answer()


@router.callback_query(F.data == "adm:search")
async def admin_search_start(call: CallbackQuery, state: FSMContext):
    if not await _staff_or_deny(call):
        return
    await state.set_state(AdminSearch.query)
    await call.message.answer("🔎 Telegram ID, @username yoki ism yozing (bekor qilish: /cancel):")
    await call.answer()


@router.message(AdminSearch.query)
async def admin_search_query(message: Message, state: FSMContext):
    if not await _staff_or_deny(message):
        await state.clear()
        return
    if not message.text or message.text.startswith("/"):
        await state.clear()
        await message.answer("Qidiruv bekor qilindi.")
        return
    await state.clear()
    users = await svc.search_users(message.from_user.id, message.text)
    if not users:
        await message.answer("Hech kim topilmadi.", reply_markup=BACK)
        return
    await message.answer("🔎 <b>Natijalar</b>\n\n" + "\n".join(_user_line(u) for u in users),
                         reply_markup=_users_keyboard(users, 0, False))


async def _user_card(actor_id: int, target_id: int):
    actor_role = await svc.role_of(actor_id)
    u = await svc.view_user(actor_id, target_id)
    n_assign, n_uploads = await upload_repo.user_counts(target_id)
    text = (
        f"👤 <b>{escape(u.full_name or '—')}</b>"
        + (f" @{escape(u.username)}" if u.username else "") + "\n\n"
        f"ID: <code>{u.telegram_id}</code>\n"
        f"Rol: {svc.role_label(u.telegram_id, u.role)}\n"
        f"Holat: {'⛔ bloklangan' if u.is_blocked else '✅ faol'}\n"
        f"eStudy: {'ulangan' if u.is_active else 'uzilgan (parol o`zgargan yoki bot bloklangan)'}\n"
        f"Bildirishnomalar: {'yoqilgan' if u.notify else 'o`chirilgan'}\n"
        f"Birinchi faollik (ro'yxatdan o'tgan): {_fmt(u.created_at)}\n"
        f"Oxirgi faollik: {_fmt(u.last_active_at)}\n"
        f"Bazadagi vazifalar: {n_assign}, yuborilgan fayllar: {n_uploads}"
    )
    rows = []
    if svc.can_manage_target(actor_role, u.telegram_id, u.role):
        rows.append([_btn("✅ Blokdan chiqarish", f"adm:ask:unblock:{u.telegram_id}") if u.is_blocked
                     else _btn("⛔ Bloklash", f"adm:ask:block:{u.telegram_id}")])
        if actor_role == SUPER_ADMIN and not u.is_blocked:
            rows.append([_btn("🛡 Admin huquqini olish", f"adm:ask:revoke:{u.telegram_id}")
                         if u.role == ADMIN else _btn("🛡 Admin qilish", f"adm:ask:grant:{u.telegram_id}")])
    if actor_role == SUPER_ADMIN:
        tid = u.telegram_id
        rows.append([_btn("📋 Vazifalari", f"adm:tasks:{tid}"), _btn("📤 Fayllari", f"adm:files:{tid}")])
        rows.append([_btn("🔕 Bildirishnomani o'chirish" if u.notify else "🔔 Bildirishnomani yoqish",
                          f"adm:nt:{tid}"),
                     _btn("🔄 eStudy'ni tekshirish", f"adm:sync:{tid}")])
    rows.append([_btn("👥 Ro'yxat", "adm:users:0"), _btn("⬅️ Panel", "adm:menu")])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data.startswith("adm:user:"))
async def admin_user(call: CallbackQuery):
    if not await _staff_or_deny(call):
        return
    try:
        target_id = int(call.data.rsplit(":", 1)[1])
        text, kb = await _user_card(call.from_user.id, target_id)
    except (ValueError, PermissionDenied) as e:
        return await call.answer(str(e) if isinstance(e, PermissionDenied) else "Xato so'rov",
                                 show_alert=True)
    await call.message.edit_text(text, reply_markup=kb)
    await call.answer()


# ---------- Muhim amallar: avval tasdiqlash, keyin bajarish ----------

def _parse_action(data: str):
    """'adm:ask:block:123' -> ('block', 123). Noto'g'ri bo'lsa ValueError."""
    _, _, action, target = data.split(":")
    if action not in ACTIONS:
        raise ValueError(action)
    return action, int(target)


@router.callback_query(F.data.startswith("adm:ask:"))
async def admin_ask(call: CallbackQuery):
    if not await _staff_or_deny(call):
        return
    try:
        action, target_id = _parse_action(call.data)
        if not (action == "grant" and svc.is_super_admin(call.from_user.id)):
            await svc.view_user(call.from_user.id, target_id)  # grant: botda bo'lmasa ham mumkin
    except (ValueError, PermissionDenied):
        return await call.answer("Xato so'rov", show_alert=True)
    question = ACTIONS[action][0]
    await call.message.edit_text(
        f"❓ Foydalanuvchi <code>{target_id}</code> {question}",
        reply_markup=confirm_keyboard(f"adm:do:{action}:{target_id}", f"adm:user:{target_id}"),
    )
    await call.answer()


@router.callback_query(F.data.startswith("adm:do:"))
async def admin_do(call: CallbackQuery):
    if not await _staff_or_deny(call):
        return
    try:
        action, target_id = _parse_action(call.data)
        actor = call.from_user.id
        if action == "block":
            await svc.set_block(actor, target_id, True)
        elif action == "unblock":
            await svc.set_block(actor, target_id, False)
        elif action == "grant":
            await svc.add_admin_by_id(actor, target_id)  # botda bo'lmasa ham yozuv yaratiladi
        elif action == "revoke":
            await svc.revoke_admin(actor, target_id)
    except PermissionDenied as e:
        return await call.answer(f"⛔ {e}", show_alert=True)
    except ValueError:
        return await call.answer("Xato so'rov", show_alert=True)
    await call.answer(f"✅ {ACTIONS[action][1]}")
    text, kb = await _user_card(call.from_user.id, target_id)
    await call.message.edit_text(text, reply_markup=kb)


# ---------- Faqat Super Admin: adminlarni boshqarish ----------

@router.callback_query(F.data == "adm:admins")
async def admin_admins(call: CallbackQuery):
    if not await _staff_or_deny(call):
        return
    try:
        admins = await svc.list_admins(call.from_user.id)
    except PermissionDenied as e:
        return await call.answer(f"⛔ {e}", show_alert=True)
    text = "🛡 <b>Adminlar</b>\n\n" + ("\n".join(_user_line(u) for u in admins) or "Hali Admin yo'q.")
    rows = [[_btn(f"❌ {(u.full_name or str(u.telegram_id))[:30]}", f"adm:ask:revoke:{u.telegram_id}")]
            for u in admins]
    rows.append([_btn("➕ Admin qo'shish", "adm:addadmin"), _btn("⬅️ Panel", "adm:menu")])
    await call.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await call.answer()


@router.callback_query(F.data == "adm:addadmin")
async def admin_add_start(call: CallbackQuery, state: FSMContext):
    if not await _staff_or_deny(call):
        return
    if not svc.is_super_admin(call.from_user.id):
        return await call.answer("⛔ Admin qo'shish faqat Super Admin uchun.", show_alert=True)
    await state.set_state(AdminAdd.telegram_id)
    await call.message.answer(
        "➕ Admin qilinadigan odamning <b>Telegram ID</b> raqamini yozing.\n"
        "U botga /id yozsa, ID'sini ko'radi. U botda ro'yxatdan o'tmagan bo'lsa ham bo'ladi.\n"
        "Bekor qilish: /cancel")
    await call.answer()


@router.message(AdminAdd.telegram_id)
async def admin_add_id(message: Message, state: FSMContext):
    await state.clear()
    if not svc.is_super_admin(message.from_user.id):
        await message.answer(DENIED)
        return
    text = (message.text or "").strip()
    if not text.isdigit():
        await message.answer("Bekor qilindi." if text.startswith("/") else "ID faqat raqamlardan iborat bo'lishi kerak.")
        return
    tid = int(text)
    await message.answer(f"❓ <code>{tid}</code> Admin qilib tayinlansinmi?",
                         reply_markup=confirm_keyboard(f"adm:do:grant:{tid}", "adm:menu"))


# ---------- Faqat Super Admin: talabalar holati ----------

def _target_from(call: CallbackQuery) -> int:
    return int(call.data.rsplit(":", 1)[1])


def _back_to_user(tid: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[_btn("⬅️ Foydalanuvchi", f"adm:user:{tid}"),
                                                  _btn("⬅️ Panel", "adm:menu")]])


def _task_lines(items, limit=15) -> str:
    lines = [f"• {escape(a.course_name[:28])}: {escape(a.title[:45])} — {format_local(a.deadline)}"
             for a in items[:limit]]
    if len(items) > limit:
        lines.append(f"  … yana {len(items) - limit} ta")
    return "\n".join(lines)


@router.callback_query(F.data.startswith("adm:tasks:"))
async def admin_user_tasks(call: CallbackQuery):
    if not await _staff_or_deny(call):
        return
    try:
        tid = _target_from(call)
        g = await svc.view_user_assignments(call.from_user.id, tid)
    except (ValueError, PermissionDenied) as e:
        return await call.answer(f"⛔ {e}" if isinstance(e, PermissionDenied) else "Xato so'rov",
                                 show_alert=True)
    parts = [f"📋 <b>Vazifalari</b> — <code>{tid}</code>"]
    parts.append(f"⏰ <b>7 kun ichida, topshirilmagan ({len(g['active'])})</b>\n"
                 + (_task_lines(g["active"]) or "yo'q"))
    if g["overdue"]:
        parts.append(f"⌛ <b>Muddati o'tgan, topshirilmagan ({len(g['overdue'])})</b>\n"
                     + _task_lines(g["overdue"], 8))
    parts.append(f"✅ <b>Topshirilgan</b>: {len(g['submitted'])} ta")
    parts.append(f"🗓 7 kundan keyingi: {len(g['later'])} ta")
    text = "\n\n".join(parts)
    await call.message.edit_text(text[:4000], reply_markup=_back_to_user(tid))
    await call.answer()


@router.callback_query(F.data.startswith("adm:files:"))
async def admin_user_files(call: CallbackQuery):
    if not await _staff_or_deny(call):
        return
    try:
        tid = _target_from(call)
        uploads = await svc.view_user_uploads(call.from_user.id, tid)
    except (ValueError, PermissionDenied) as e:
        return await call.answer(f"⛔ {e}" if isinstance(e, PermissionDenied) else "Xato so'rov",
                                 show_alert=True)
    from database.upload_repo import STATUS_LABELS
    text = f"📤 <b>Fayllari</b> — <code>{tid}</code>\n\n" + ("\n".join(
        f"• {escape(u.course_name[:25])} — {escape(u.title[:35])}\n"
        f"   {escape(u.file_name[:40])}: {STATUS_LABELS.get(u.status, u.status)} ({_fmt(u.updated_at)})"
        + (f"\n   ❗ {escape(u.error[:80])}" if u.error else "")
        for u in uploads) or "Fayl yubormagan.")
    await call.message.edit_text(text[:4000], reply_markup=_back_to_user(tid))
    await call.answer()


@router.callback_query(F.data.startswith("adm:nt:"))
async def admin_user_notify(call: CallbackQuery):
    if not await _staff_or_deny(call):
        return
    try:
        tid = _target_from(call)
        target = await svc.view_user(call.from_user.id, tid)
        await svc.set_user_notify(call.from_user.id, tid, not target.notify)
        text, kb = await _user_card(call.from_user.id, tid)
    except (ValueError, PermissionDenied) as e:
        return await call.answer(f"⛔ {e}" if isinstance(e, PermissionDenied) else "Xato so'rov",
                                 show_alert=True)
    await call.message.edit_text(text, reply_markup=kb)
    await call.answer("🔔 Yoqildi" if not target.notify else "🔕 O'chirildi")


@router.callback_query(F.data.startswith("adm:sync:"))
async def admin_user_sync(call: CallbackQuery):
    if not await _staff_or_deny(call):
        return
    try:
        tid = _target_from(call)
        await call.answer("⏳ eStudy tekshirilmoqda...")
        status = await svc.force_sync(call.from_user.id, tid)
    except (ValueError, PermissionDenied) as e:
        return await call.message.answer(f"⛔ {e}" if isinstance(e, PermissionDenied) else "Xato so'rov")
    names = {"ok": "✅ tekshirildi", "unavailable": "⚠️ eStudy javob bermadi",
             "bad_login": "🔑 talabaning paroli o'zgargan — u /start bilan qayta ulanishi kerak",
             "error": "⚠️ kutilmagan xato (logda)"}
    await call.message.answer(f"<code>{tid}</code>: {names.get(status, status)}", reply_markup=_back_to_user(tid))


@router.callback_query(F.data == "adm:group")
async def admin_group(call: CallbackQuery):
    if not await _staff_or_deny(call):
        return
    try:
        rows = await svc.group_overview(call.from_user.id)
    except PermissionDenied as e:
        return await call.answer(f"⛔ {e}", show_alert=True)
    lines = ["📈 <b>Guruh holati</b>",
             "<i>⏰ 7 kunda topshirilmagan · ⌛ muddati o'tgan · ✅ topshirilgan</i>", ""]
    for r in rows[:40]:
        u = r["user"]
        state = "⛔" if u.is_blocked else ("" if u.is_active else "🔌")
        nxt = f", eng yaqini {format_local(r['next'])}" if r["next"] else ""
        lines.append(f"{state}{escape((u.full_name or str(u.telegram_id))[:28])} — "
                     f"⏰{r['active']} ⌛{r['overdue']} ✅{r['submitted']}{nxt}")
    if len(rows) > 40:
        lines.append(f"… yana {len(rows) - 40} kishi (qidiruv orqali toping)")
    lines.append("\n🔌 — eStudy uzilgan (parol o'zgargan). Batafsil: 👥 Foydalanuvchilar → ism → 📋 Vazifalari")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [_btn(f"{(r['user'].full_name or str(r['user'].telegram_id))[:30]}", f"adm:user:{r['user'].telegram_id}")]
        for r in rows[:10]] + [[_btn("⬅️ Panel", "adm:menu")]])
    await call.message.edit_text("\n".join(lines)[:4000], reply_markup=kb)
    await call.answer()


# ---------- Statistika, holat, xatolar, audit, yuklashlar ----------

@router.callback_query(F.data.in_({"adm:stats", "adm:status", "adm:errors", "adm:audit", "adm:uploads"}))
async def admin_reports(call: CallbackQuery):
    role = await _staff_or_deny(call)
    if not role:
        return
    if call.data == "adm:audit" and role != SUPER_ADMIN:
        return await call.answer("⛔ Audit jurnali faqat Super Admin uchun.", show_alert=True)
    builders = {
        "adm:stats": stats_service.build_stats_text,
        "adm:status": stats_service.build_status_text,
        "adm:errors": stats_service.build_errors_text,
        "adm:audit": stats_service.build_audit_text,
        "adm:uploads": upload_repo.build_uploads_overview,
    }
    await call.message.edit_text(await builders[call.data](), reply_markup=BACK)
    await call.answer()
