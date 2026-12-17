import httpx
from datetime import datetime, date, time, timezone
from typing import List
from icalendar import Calendar

from estudy.base import BaseProvider
from estudy.models import Assignment
from estudy.course_map import resolve_course_name
from utils.logger import get_logger

logger = get_logger(__name__)


class ICalProvider(BaseProvider):
    """estudy (Moodle) kalendarining .ics eksport havolasidan
    vazifalarni o'qiydigan provayder."""

    def __init__(self, ical_url: str):
        self.ical_url = ical_url

    async def get_assignments(self) -> List[Assignment]:
        raw_data = await self._fetch_ical()
        return self._parse_ical(raw_data)

    async def _fetch_ical(self) -> bytes:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.get(self.ical_url)
            response.raise_for_status()
            return response.content

    def _parse_ical(self, raw_data: bytes) -> List[Assignment]:
        calendar = Calendar.from_ical(raw_data)
        assignments: List[Assignment] = []

        for component in calendar.walk():
            if component.name != "VEVENT":
                continue

            uid = str(component.get("UID", ""))
            summary = str(component.get("SUMMARY", "Nomsiz vazifa"))
            dtstart = component.get("DTSTART")

            if dtstart is None:
                logger.warning(f"DTSTART topilmadi: {summary}")
                continue

            deadline = self._normalize_datetime(dtstart.dt)
            course_name = self._extract_course_name(component)

            assignments.append(
                Assignment(
                    id=uid,
                    title=summary.strip(),
                    course_name=course_name,
                    deadline=deadline,
                    url="",  # bu iCal formatida odatda bo'lmaydi
                )
            )

        logger.info(f"iCal'dan {len(assignments)} ta tadbir o'qildi")
        return assignments

    @staticmethod
    def _extract_course_name(component) -> str:
        """CATEGORIES maydonidagi kodni to'liq fan nomiga aylantiradi."""
        categories = component.get("CATEGORIES")
        if not categories:
            return "Noma'lum fan"
        code = str(categories.cats[0]) if categories.cats else ""
        return resolve_course_name(code)

    @staticmethod
    def _normalize_datetime(value) -> datetime:
        if isinstance(value, datetime):
            if value.tzinfo is None:
                return value.replace(tzinfo=timezone.utc)
            return value
        if isinstance(value, date):
            return datetime.combine(value, time(23, 59), tzinfo=timezone.utc)
        raise ValueError(f"Noma'lum sana formati: {value!r}")