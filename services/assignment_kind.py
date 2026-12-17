"""Vazifa mustaqil ishmi yoki yo'qligini aniqlash. Bitta joyda, hamma shu yerdan foydalanadi."""
import re

# Katta-kichik harf farqi yo'q: "Mustaqil ish 2", "mustaqil ta'lim", "Самостоятельная работа"
_WORDS = re.compile(r"mustaqil|самостоятельн|self[- ]?study|independent work", re.IGNORECASE)

# Qisqartmalar faqat KATTA harfda va alohida so'z bo'lsa: "MI-2", "MI 3", "СРС", "СРО"
_ABBREVIATIONS = re.compile(r"(?<![A-Za-zА-Яа-я])(MI|M\.I\.|СРС|СРО)(?![A-Za-zА-Яа-я])")


def looks_independent(*texts: str) -> bool:
    """Berilgan matnlardan (nom, bo'lim nomi) biri mustaqil ishga o'xshasa True."""
    for text in texts:
        if text and (_WORDS.search(text) or _ABBREVIATIONS.search(text)):
            return True
    return False


def is_independent(a) -> bool:
    """a: vazifa obyekti. Sinxronlashda bo'lim nomi bo'yicha aniqlangan bo'lsa
    (a.independent), shunga ishonamiz; aks holda nomiga qaraymiz."""
    return bool(getattr(a, "independent", False)) or looks_independent(a.title)
