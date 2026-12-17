"""eStudy (Moodle) ga login/parol orqali kirib, vazifalar va topshirilganlik holatini o'qiydi."""
import html
import re
import time
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup

from config import config

BASE = "https://estudy.iiau.uz"
TZ = ZoneInfo(config.TIMEZONE)

SUBMITTED_MARKERS = ("submitted for grading", "topshirilgan", "graded")


@dataclass
class AssignmentInfo:
    course_id: int
    course_name: str
    assign_id: int
    title: str
    url: str
    submitted: bool
    status_text: str


@dataclass
class UpcomingAssignment:
    assign_id: int        # cmid (mod/assign/view.php?id=XXX)
    course_name: str
    title: str
    deadline: datetime    # timezone-aware (Asia/Tashkent)
    url: str
    independent: bool = False  # bo'lim nomi bo'yicha mustaqil ish (sync_service to'ldiradi)
    description: str = ""      # vazifa tavsifi (oddiy matn, qisqartirilgan)


@dataclass
class GradeItem:
    """Fandagi bitta baholanadigan ish (laboratoriya, mustaqil ish, test...)."""
    name: str
    module: str               # "assign", "quiz", ...
    grade: str | None         # "8" yoki "8.5"; None — hali baholanmagan
    max_grade: str | None     # "10"
    feedback: str             # ustoz izohi (bo'lishi mumkin bo'sh)
    url: str


def _num(value) -> str:
    """8.00 -> "8", 8.50 -> "8.5", "9,25" -> "9.25"."""
    try:
        return f"{float(str(value).replace(',', '.')):.2f}".rstrip("0").rstrip(".")
    except ValueError:
        return str(value).strip()


def _range_max(text: str) -> str | None:
    """"0–10" -> "10"."""
    nums = re.findall(r"\d+(?:[.,]\d+)?", text)
    return _num(nums[-1]) if nums else None


def _clean_text(raw_html: str, limit: int | None = None) -> str:
    """HTML'dan oddiy matn; limit berilsa, shuncha belgigacha qisqartiradi."""
    text = " ".join(BeautifulSoup(raw_html, "html.parser").get_text(" ").split())
    if limit and len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0] + "…"
    return text


class LoginError(Exception):
    """Login yoki parol noto'g'ri (eStudy aniq rad etdi)."""


class EstudyUnavailable(Exception):
    """eStudy vaqtincha ishlamayapti yoki javobi g'alati. Parol bilan bog'liq emas."""


class SessionExpired(EstudyUnavailable):
    """eStudy so'rov o'rtasida sessiyani yopdi (masalan, talaba o'zi shu paytda kirgan).
    Qayta kirib urinish mumkin."""


def _raise_ajax_error(data: dict, what: str):
    exc = data.get("exception") or {}
    if exc.get("errorcode") in ("servicerequireslogin", "invalidsesskey", "requireloginerror"):
        raise SessionExpired(f"{what}: sessiya tugagan ({exc.get('errorcode')})")
    raise RuntimeError(f"{what}: {exc.get('errorcode') or data}")


LOGIN_ATTEMPTS = 3
RETRY_DELAYS = (5, 15)  # urinishlar orasidagi kutish (soniya)
MAX_CALENDAR_PAGES = 10  # kalendardan ko'pi bilan 10 sahifa (10 x 50 = 500 hodisa)


def _section_name(soup: BeautifulSoup) -> str:
    """Moodle yo'l satridan (breadcrumb) vazifa turgan bo'lim nomini oladi:
    "Kurs > Mustaqil ta'lim > Topshiriq 3" -> "Mustaqil ta'lim".
    Topilmasa bo'sh satr (u holda faqat vazifa nomiga qaraladi)."""
    items = [li.get_text(" ", strip=True) for li in soup.select(".breadcrumb li")]
    # Oxirgisi — vazifaning o'zi, undan oldingisi — bo'lim
    return items[-2] if len(items) >= 2 else ""


class EstudyClient:
    def __init__(self, username: str, password: str):
        self._username = username
        self._password = password
        self._client = httpx.Client(follow_redirects=True, timeout=30)
        self._sesskey = None
        self.covered_until = 0.0  # get_upcoming() to'ldiradi

    def __enter__(self):
        self.login()
        return self

    def __exit__(self, *exc):
        self._client.close()

    def login(self) -> None:
        """Vaqtinchalik xatoda bir necha marta qayta urinadi.
        "Parol noto'g'ri" javobi bir marta qayta tekshiriladi: eStudy ba'zan bir vaqtdagi
        boshqa kirish tufayli ham login sahifasiga qaytaradi — talabani adashib o'chirmaslik uchun."""
        bad_login_seen = False
        for attempt in range(LOGIN_ATTEMPTS):
            try:
                self._login_once()
                return
            except LoginError:
                if bad_login_seen:
                    raise
                bad_login_seen = True
            except EstudyUnavailable:
                if attempt == LOGIN_ATTEMPTS - 1:
                    raise
            time.sleep(RETRY_DELAYS[min(attempt, len(RETRY_DELAYS) - 1)])
        raise EstudyUnavailable("eStudy'ga kirib bo'lmadi")

    def _login_once(self) -> None:
        try:
            r = self._client.get(f"{BASE}/login/index.php")
            if r.status_code >= 500:
                raise EstudyUnavailable(f"Login sahifasi: HTTP {r.status_code}")
            tok = BeautifulSoup(r.text, "html.parser").find("input", {"name": "logintoken"})
            if not tok:
                raise EstudyUnavailable("Login formasi topilmadi")

            r = self._client.post(f"{BASE}/login/index.php", data={
                "username": self._username,
                "password": self._password,
                "logintoken": tok["value"],
            })
            if r.status_code >= 500:
                raise EstudyUnavailable(f"Login: HTTP {r.status_code}")
            # Moodle noto'g'ri parolda yana login sahifasiga qaytaradi
            if "login/index.php" in str(r.url):
                raise LoginError("Login yoki parol noto'g'ri")

            r = self._client.get(f"{BASE}/my/courses.php")
        except httpx.HTTPError as e:
            # Internet yo'q, vaqt tugadi, ulanish uzildi va h.k.
            raise EstudyUnavailable(f"Tarmoq xatosi: {e}") from e

        m = re.search(r'"sesskey":"([^"]+)"', r.text)
        if not m:
            raise EstudyUnavailable("sesskey topilmadi")
        self._sesskey = m.group(1)

    def _ajax(self, method: str, args: dict):
        """Moodle AJAX xizmatini chaqiradi. Xato bo'lsa RuntimeError."""
        r = self._client.post(
            f"{BASE}/lib/ajax/service.php?sesskey={self._sesskey}&info={method}",
            json=[{"index": 0, "methodname": method, "args": args}],
        )
        data = r.json()[0]
        if data.get("error"):
            _raise_ajax_error(data, method)
        return data["data"]

    def get_courses(self, classification: str = "inprogress") -> list[tuple[int, str]]:
        """Talabaning fanlari: (kurs id, nomi). "inprogress" — hozir o'qilayotganlar."""
        data = self._ajax("core_course_get_enrolled_courses_by_timeline_classification", {
            "offset": 0, "limit": 0, "classification": classification,
            "sort": "fullname", "customfieldname": "", "customfieldvalue": "",
        })
        return [(c["id"], html.unescape(c["fullname"])) for c in data["courses"]]

    def get_grades(self, course_id: int) -> list["GradeItem"]:
        """Talabaning shu fandagi baholari (faqat o'ziniki: eStudy'ga o'z logini bilan kirilgan).
        Avval rasmiy AJAX xizmati, u ruxsat bermasa "Baholar" sahifasining jadvali o'qiladi."""
        try:
            return self._grades_ajax(course_id)
        except Exception:
            return self._grades_html(course_id)

    def _grades_ajax(self, course_id: int) -> list["GradeItem"]:
        data = self._ajax("gradereport_user_get_grade_items", {"courseid": course_id})
        result = []
        for g in data["usergrades"][0]["gradeitems"]:
            if g.get("itemtype") != "mod":
                continue  # kurs yoki bo'lim jami — bu topshiriq emas
            raw = g.get("graderaw")
            result.append(GradeItem(
                name=html.unescape(g.get("itemname") or "?"),
                module=g.get("itemmodule") or "",
                grade=None if raw is None else _num(raw),
                max_grade=_num(g["grademax"]) if g.get("grademax") is not None else None,
                feedback=_clean_text(g.get("feedback") or ""),
                url=(f"{BASE}/mod/{g['itemmodule']}/view.php?id={g['cmid']}"
                     if g.get("cmid") and g.get("itemmodule") else ""),
            ))
        return result

    def _grades_html(self, course_id: int) -> list["GradeItem"]:
        page = self._client.get(f"{BASE}/grade/report/user/index.php?id={course_id}").text
        soup = BeautifulSoup(page, "html.parser")
        result = []
        for row in soup.select("table.user-grade tr"):
            name_cell = row.select_one(".column-itemname")
            grade_cell = row.select_one(".column-grade")
            link = name_cell.select_one("a[href*='/mod/']") if name_cell else None
            if not link or not grade_cell:
                continue  # sarlavha, bo'lim yoki kurs jami qatori
            m = re.search(r"/mod/(\w+)/", link["href"])
            # Katakda ball bilan birga "Actions / Grade analysis" menyu matni ham bo'ladi —
            # faqat birinchi sonni olamiz; son bo'lmasa ("-") hali baholanmagan
            grade_num = re.search(r"\d+(?:[.,]\d+)?", grade_cell.get_text(" ", strip=True))
            range_cell = row.select_one(".column-range")
            feedback_cell = row.select_one(".column-feedback")
            result.append(GradeItem(
                name=link.get_text(" ", strip=True),
                module=m.group(1) if m else "",
                grade=_num(grade_num.group()) if grade_num else None,
                max_grade=_range_max(range_cell.get_text(strip=True)) if range_cell else None,
                feedback=feedback_cell.get_text(" ", strip=True) if feedback_cell else "",
                url=link["href"],
            ))
        return result

    def get_assignment_links(self, course_id: int) -> list[tuple[int, str, str]]:
        """Kursdagi vazifalar: (assign_id, nomi, url)."""
        page = self._client.get(f"{BASE}/mod/assign/index.php?id={course_id}").text
        soup = BeautifulSoup(page, "html.parser")
        result, seen = [], set()
        for a in soup.select("a[href*='/mod/assign/view.php?id=']"):
            m = re.search(r"id=(\d+)", a["href"])
            if not m or m.group(1) in seen:
                continue
            seen.add(m.group(1))
            result.append((int(m.group(1)), a.get_text(strip=True), a["href"]))
        return result

    def get_submission_status(self, url: str) -> tuple[bool, str, str]:
        """Bitta vazifa sahifasidan holatni o'qiydi: (topshirilganmi, matn, bo'lim nomi)."""
        soup = BeautifulSoup(self._client.get(url).text, "html.parser")
        section = _section_name(soup)
        for row in soup.select("table.generaltable tr"):
            cells = [x.get_text(" ", strip=True) for x in row.find_all(["th", "td"])]
            if len(cells) == 2 and ("submission status" in cells[0].lower()
                                    or "topshir" in cells[0].lower()):
                text = cells[1]
                low = text.lower()
                return any(mk in low for mk in SUBMITTED_MARKERS), text, section
        return False, "?", section

    def get_upcoming(self, limit: int = 50, horizon_days: int | None = None) -> list[UpcomingAssignment]:
        """Muddati hali o'tmagan vazifalar (horizon_days kungacha, standart 180).
        Uzoq muddatlilar ham olinadi va bazada saqlanadi; ularni faqat faol oyna (7 kun)
        ichiga kirganda kuzatish sync_service'da hal qilinadi.
        Moodle bir so'rovda ko'pi bilan `limit` ta beradi, shuning uchun sahifalab olamiz."""
        days = config.FETCH_HORIZON_DAYS if horizon_days is None else horizon_days
        horizon_ts = int(time.time() + days * 86400)

        events, after_id = [], None
        for _ in range(MAX_CALENDAR_PAGES):
            page = self._calendar_page(limit, horizon_ts, after_id)
            events.extend(page)
            if len(page) < limit:
                # Hammasi olindi
                self.covered_until = horizon_ts
                break
            after_id = page[-1]["id"]  # keyingi sahifa shu hodisadan keyin boshlanadi
        else:
            # Sahifalar chegarasiga yetdik: oxirgi hodisadan keyingilari olinmagan bo'lishi mumkin
            self.covered_until = min(horizon_ts, events[-1]["timesort"])

        result, seen = [], set()
        for e in events:
            if e.get("modulename") != "assign":
                continue
            if e["timesort"] > horizon_ts:
                continue  # muddati juda uzoq, hozircha e'tiborga olinmaydi
            m = re.search(r"id=(\d+)", e.get("url", ""))
            if not m or m.group(1) in seen:
                continue
            seen.add(m.group(1))
            title = html.unescape(e.get("activityname") or e["name"])
            title = re.sub(r"\s*(is due|- срок сдачи)\s*$", "", title).strip()
            result.append(UpcomingAssignment(
                assign_id=int(m.group(1)),
                course_name=e.get("course", {}).get("fullname", "?"),
                title=title,
                deadline=datetime.fromtimestamp(e["timesort"], TZ),
                url=e["url"],
                description=_clean_text(e.get("description") or "", limit=300),
            ))
        return result

    def _calendar_page(self, limit: int, timesort_to: int, after_id: int | None) -> list[dict]:
        """Kalendardan bitta sahifa hodisa: hozirdan timesort_to gacha."""
        args = {
            "limitnum": limit,
            "timesortfrom": int(time.time()),
            "timesortto": timesort_to,
            "limittononsuspendedevents": True,
        }
        if after_id:
            args["aftereventid"] = after_id
        r = self._client.post(
            f"{BASE}/lib/ajax/service.php?sesskey={self._sesskey}"
            "&info=core_calendar_get_action_events_by_timesort",
            json=[{"index": 0, "methodname": "core_calendar_get_action_events_by_timesort",
                   "args": args}],
        )
        data = r.json()[0]
        if data.get("error"):
            _raise_ajax_error(data, "Kalendar")
        return data["data"]["events"]