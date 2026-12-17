"""Talabaning fanlari va baholari: eStudy'dan jonli olinadi (bazada saqlanmaydi)."""
import asyncio
import re
from html import escape
from typing import List, Tuple

from estudy.html_provider import EstudyClient, GradeItem
from services.assignment_kind import looks_independent
from services.crypto_service import decrypt
from services.locks import estudy_lock


def _fetch_courses(login: str, password: str) -> List[Tuple[int, str]]:
    with EstudyClient(login, password) as cl:
        # Semestr almashganda "inprogress" bo'sh bo'lishi mumkin — unda hammasini olamiz
        return cl.get_courses() or cl.get_courses("all")


def _fetch_grades(login: str, password: str, course_id: int) -> List[GradeItem]:
    with EstudyClient(login, password) as cl:
        return cl.get_grades(course_id)


async def fetch_courses(user) -> List[Tuple[int, str]]:
    """LoginError / EstudyUnavailable chiqarishi mumkin — chaqiruvchi ushlaydi."""
    async with estudy_lock(user.telegram_id):
        return await asyncio.to_thread(_fetch_courses, user.estudy_login, decrypt(user.encrypted_password))


async def fetch_grades(user, course_id: int) -> List[GradeItem]:
    async with estudy_lock(user.telegram_id):
        return await asyncio.to_thread(
            _fetch_grades, user.estudy_login, decrypt(user.encrypted_password), course_id
        )


# "3-laboratoriya topshirig'i", "10-laboratoya", "Laboratoriya ishi 3" -> raqami
_LAB_NUMBER = (
    re.compile(r"^\s*(\d+)\s*[-–.]?\s*labora\w*", re.IGNORECASE),
    re.compile(r"labora\w*\s*(?:ishi\s*)?(?:№\s*)?(\d+)", re.IGNORECASE),
)


def short_name(name: str) -> str:
    """Laboratoriya nomini qisqartiradi: "3-laboratoriya topshirig'i" -> "№3".
    Boshqa nomlar (mustaqil ish, test...) o'zgarmaydi."""
    for pattern in _LAB_NUMBER:
        m = pattern.search(name)
        if m:
            return f"№{m.group(1)}"
    return name


def _grade_line(g: GradeItem) -> str:
    name = escape(short_name(g.name))
    if g.grade is None:
        line = f"⏳ {name} — baholanmagan"
    else:
        score = f"{g.grade}/{g.max_grade}" if g.max_grade else g.grade
        line = f"✅ {name} — <b>{score}</b>"
    if g.feedback:
        line += f"\n      💬 <i>{escape(g.feedback[:200])}</i>"
    return line


def format_grades(course_name: str, items: List[GradeItem]) -> str:
    """Fan bo'yicha baholar: sodda ro'yxat, avval laboratoriyalar, keyin mustaqil ishlar."""
    header = f"📊 <b>{escape(course_name)}</b>"
    if not items:
        return f"{header}\n\nBu fanda hali baholanadigan ish yo'q."

    # Mustaqil ishlar ro'yxat oxirida
    ordered = ([g for g in items if not looks_independent(g.name)]
               + [g for g in items if looks_independent(g.name)])
    graded = sum(1 for g in items if g.grade is not None)
    waiting = len(items) - graded
    footer = f"Baholangan: {graded} ta" + (f", kutilmoqda: {waiting} ta" if waiting else "")
    return f"{header}\n\n" + "\n".join(_grade_line(g) for g in ordered) + f"\n\n{footer}"
