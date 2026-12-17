"""Bitta talaba nomidan eStudy'ga bir vaqtda faqat BITTA kirish bo'lishi uchun qulf.

Sabab (2026-10-28 da haqiqiy eStudy'da kuzatilgan): bir akkauntga bir vaqtda ikki marta
kirilsa, eStudy ulardan birini login sahifasiga qaytaradi va bot buni "parol noto'g'ri"
deb tushunib qoladi. Shuning uchun sinxronlash, eslatma oldidan tekshirish, baholar va
fayl yuklash — hammasi shu qulf orqali eStudy'ga boradi.
"""
import asyncio
from collections import defaultdict

_locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)


def estudy_lock(telegram_id: int) -> asyncio.Lock:
    return _locks[telegram_id]


def reset_locks():
    """Faqat testlar uchun: har bir test o'z event loop'ida ishlaydi."""
    _locks.clear()
