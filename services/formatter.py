import random
from datetime import datetime, timezone
from html import escape
from typing import Dict, List

from services.assignment_kind import is_independent
from utils.timeutils import format_local

# Telegram bitta xabarga 4096 belgigacha ruxsat beradi; zaxira bilan 3500 olamiz
MAX_MESSAGE_LEN = 3500

SECTION_TASKS = "📋 <b>Laboratoriya va amaliy topshiriqlar</b>"
SECTION_INDEPENDENT = "📚 <b>Mustaqil ishlar</b>"


NEW_ASSIGNMENT_INTROS = [
    "📢 Diqqat, e'lon bor!",
    "🚨 Yangi topshiriq keldi!",
    "📌 Hushyor bo'ling, yangilik bor!",
    "🔔 Ding-dong! Yangi vazifa!",
]


# ---------- Bitta vazifa ----------

def _deadline_line(a) -> str:
    """Muddat qatori. Muddat belgilanmagan bo'lsa, noto'g'ri sana chiqarmaymiz."""
    deadline = getattr(a, "deadline", None)
    return f"<b>Deadline:</b> {format_local(deadline)}" if deadline else "<b>Deadline:</b> belgilanmagan"


def format_time_left(a, now: datetime | None = None) -> str:
    """Muddatgacha qolgan vaqt: "1 soat 45 daqiqa", "23 soat", "40 daqiqa"."""
    now = now or datetime.now(timezone.utc)
    minutes = max(0, int((a.deadline - now).total_seconds() // 60))
    hours, mins = divmod(minutes, 60)
    if hours and mins:
        return f"{hours} soat {mins} daqiqa"
    return f"{hours} soat" if hours else f"{mins} daqiqa"


def format_new_assignment(a) -> str:
    """a: course_name, title, deadline, url (ixtiyoriy: description) maydonlari bor obyekt.
    "Vazifani ko'rish" tugmasi xabarga alohida qo'shiladi (bot.keyboards.open_assignment)."""
    if is_independent(a):
        intro, label = "📚 <b>Yangi mustaqil ish yuklandi!</b>", "Mustaqil ish"
    else:
        intro, label = "📚 <b>Yangi vazifa yuklandi!</b>", "Vazifa"
    text = (
        f"{intro}\n\n"
        f"<b>Fan:</b> {escape(a.course_name)}\n"
        f"<b>{label}:</b> {escape(a.title)}\n"
        f"{_deadline_line(a)}"
    )
    description = getattr(a, "description", "")
    if description:
        text += f"\n\n📄 {escape(description)}"
    return text + "\n\nVazifani batafsil ko'rish uchun quyidagi tugmani bosing:"


# Eslatma turi -> (bitta vazifa sarlavhasi, ko'p vazifa sarlavhasi, yakuniy so'z)
REMINDER_TEXTS = {
    "2h": ("⏰ <b>Deadline yaqinlashmoqda!</b>",
           "⏰ <b>Deadline yaqinlashmoqda!</b>",
           "Vazifani topshirishni unutmang!"),
    "24h": ("⏳ <b>Muddatga 1 kun qoldi</b>",
            "⏳ <b>Muddatga 1 kun qoldi</b>",
            "Siz hali topshirmagansiz. Bugun boshlab qo'ying! 💪"),
}


def format_reminder(a, kind: str = "2h") -> str:
    title, _, footer = REMINDER_TEXTS[kind]
    label = "Mustaqil ish" if is_independent(a) else "Vazifa"
    return (
        f"{title}\n\n"
        f"<b>Fan:</b> {escape(a.course_name)}\n"
        f"<b>{label}:</b> {escape(a.title)}\n"
        f"{_deadline_line(a)}\n"
        f"<b>Qolgan vaqt:</b> {format_time_left(a)}\n\n"
        f"{footer}"
    )


# ---------- Bir nechta vazifa: bitta xabarga jamlash ----------

def _link(a) -> str:
    """Vazifa nomi. URL bo'lsa, bosiladigan havola bo'ladi."""
    title = escape(a.title)
    url = getattr(a, "url", "")
    if url:
        return f'<a href="{escape(url, quote=True)}">{title}</a>'
    return title


def _group_by_course(items) -> Dict[str, list]:
    """Fan bo'yicha guruhlaydi; fanlar eng yaqin muddat bo'yicha tartiblanadi."""
    groups: Dict[str, list] = {}
    for a in sorted(items, key=lambda x: x.deadline):
        groups.setdefault(a.course_name, []).append(a)
    return groups


def _course_block(course: str, items) -> str:
    lines = [f"🔹 <b>{escape(course)}</b>"]
    for a in items:
        lines.append(f"   • {_link(a)} — 🗓 {format_local(a.deadline)}")
    return "\n".join(lines)


def _sectioned_blocks(items) -> List[str]:
    """Avval laboratoriya/amaliy topshiriqlar, keyin mustaqil ishlar; har biri fan bo'yicha."""
    blocks: List[str] = []
    tasks = [a for a in items if not is_independent(a)]
    independent = [a for a in items if is_independent(a)]
    for title, group in ((SECTION_TASKS, tasks), (SECTION_INDEPENDENT, independent)):
        if not group:
            continue
        course_blocks = [_course_block(c, g) for c, g in _group_by_course(group).items()]
        course_blocks[0] = f"{title}\n\n{course_blocks[0]}"
        blocks.extend(course_blocks)
    return blocks


def _chunk(header: str, blocks: List[str]) -> List[str]:
    """Bloklarni Telegram limitidan oshmaydigan xabarlarga bo'ladi."""
    messages: List[str] = []
    current = header
    for block in blocks:
        candidate = f"{current}\n\n{block}"
        if len(candidate) > MAX_MESSAGE_LEN and current != header:
            messages.append(current)
            current = f"📋 <b>(davomi)</b>\n\n{block}"
        else:
            current = candidate
    messages.append(current)
    return messages


def format_new_assignments(items) -> List[str]:
    """Bir talabaga bir vaqtda topilgan yangi vazifalar uchun xabar(lar).
    Bitta bo'lsa — oddiy xabar; ko'p bo'lsa — fan bo'yicha guruhlangan bitta xabar."""
    if not items:
        return []
    if len(items) == 1:
        return [format_new_assignment(items[0])]

    header = (
        f"{random.choice(NEW_ASSIGNMENT_INTROS)}\n"
        f"<b>{len(items)} ta yangi vazifa yuklandi</b>"
    )
    return _chunk(header, _sectioned_blocks(items))


def format_reminders(items, kind: str = "2h") -> List[str]:
    """Bir talabaga bir vaqtda eslatiladigan bir turdagi vazifalarni bitta xabarga jamlaydi."""
    if not items:
        return []
    if len(items) == 1:
        return [format_reminder(items[0], kind)]

    _, title, footer = REMINDER_TEXTS[kind]
    header = f"{title} ({len(items)} ta vazifa)"
    messages = _chunk(header, _sectioned_blocks(items))
    messages[-1] += f"\n\n{footer}"
    return messages