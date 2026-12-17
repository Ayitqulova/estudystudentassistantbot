"""Bot tugmalari: pastki menyu va xabar ostidagi (inline) tugmalar."""
from typing import List, Tuple

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

BTN_ALL = "📝 Vazifalarim"
BTN_SOON = "⏰ Yaqin 24 soat"
BTN_LABS = "🧪 Laboratoriyalar"
BTN_INDEPENDENT = "📚 Mustaqil ishlar"
BTN_GRADES = "📊 Baholar"
BTN_REFRESH = "🔄 Yangilash"
BTN_NOTIFY = "🔔 Bildirishnoma sozlamalari"
BTN_LOGOUT = "🚪 Chiqish"
BTN_SUBMIT = "📤 Fayl topshirish"
BTN_ADMIN = "🛠 Admin panel"

_USER_ROWS = [
    [KeyboardButton(text=BTN_ALL), KeyboardButton(text=BTN_SOON)],
    [KeyboardButton(text=BTN_LABS), KeyboardButton(text=BTN_INDEPENDENT)],
    [KeyboardButton(text=BTN_SUBMIT), KeyboardButton(text=BTN_GRADES)],
    [KeyboardButton(text=BTN_REFRESH), KeyboardButton(text=BTN_NOTIFY)],
    [KeyboardButton(text=BTN_LOGOUT)],
]


def _menu(rows) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=rows,
        resize_keyboard=True,      # tugmalar ixcham bo'ladi
        is_persistent=True,        # menyu doim ko'rinib turadi
        input_field_placeholder="Bo'limni tanlang",
    )


MAIN_MENU = _menu(_USER_ROWS)
# Admin va Super Admin uchun: qo'shimcha "Admin panel" tugmasi.
# (Tugma faqat qulaylik — ruxsat har bir amalda server tomonida tekshiriladi.)
STAFF_MENU = _menu(_USER_ROWS + [[KeyboardButton(text=BTN_ADMIN)]])


def menu_for(is_staff: bool) -> ReplyKeyboardMarkup:
    return STAFF_MENU if is_staff else MAIN_MENU


def confirm_keyboard(yes_data: str, no_data: str, yes_text: str = "✅ Ha", no_text: str = "❌ Yo'q"):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=yes_text, callback_data=yes_data),
        InlineKeyboardButton(text=no_text, callback_data=no_data),
    ]])

LOGOUT_CONFIRM = InlineKeyboardMarkup(inline_keyboard=[[
    InlineKeyboardButton(text="✅ Ha, o'chirish", callback_data="logout:yes"),
    InlineKeyboardButton(text="❌ Yo'q", callback_data="logout:no"),
]])


def open_assignment(url: str) -> InlineKeyboardMarkup:
    """Xabar ostida: vazifani eStudy'da ochish."""
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="📄 Vazifani ko'rish", url=url),
    ]])


def courses_keyboard(courses: List[Tuple[int, str]]) -> InlineKeyboardMarkup:
    """Baholar: fanlar ro'yxati, har biri alohida qatorda."""
    rows = [[InlineKeyboardButton(text=name if len(name) <= 60 else name[:57] + "...",
                                  callback_data=f"gr:{cid}")]
            for cid, name in courses]
    return InlineKeyboardMarkup(inline_keyboard=rows)


BACK_TO_COURSES = InlineKeyboardMarkup(inline_keyboard=[[
    InlineKeyboardButton(text="⬅️ Fanlar ro'yxati", callback_data="gr:list"),
]])


def notify_keyboard(enabled: bool) -> InlineKeyboardMarkup:
    """Bildirishnoma sozlamasi: hozirgi holatga qarama-qarshi tugma."""
    if enabled:
        button = InlineKeyboardButton(text="🔕 O'chirish", callback_data="notify:off")
    else:
        button = InlineKeyboardButton(text="🔔 Yoqish", callback_data="notify:on")
    return InlineKeyboardMarkup(inline_keyboard=[[button]])
