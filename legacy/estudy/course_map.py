"""estudy kalendaridagi CATEGORIES kodini to'liq fan nomiga moslashtiradi.

Har semestr boshida bu kodlar yangilanishi mumkin (yil raqami o'zgaradi,
masalan 2627 -> 2728). Shunda faqat shu faylni yangilash kifoya.
"""

COURSE_CODE_MAP = {
    "fb2627": "Foydalanishlarni boshqarish",
    "ku2627": "Kriptografiya usullari",
    "tx2627": "Tarmoq xavfsizligi",
    "ptd2627": "Python tilida dasturlash",
    "ktt2627": "Kotlin dasturlash tili",
}


def resolve_course_name(code: str) -> str:
    """Kodni to'liq nomga aylantiradi. Noma'lum kod bo'lsa, kodning
    o'zini qaytaradi (bot ishlashdan to'xtamasligi uchun)."""
    return COURSE_CODE_MAP.get(code, f"Noma'lum fan ({code})")