import getpass
import re
import json
import httpx
from bs4 import BeautifulSoup

BASE = "https://estudy.iiau.uz"

username = input("Login: ")
password = getpass.getpass("Parol (ko'rinmaydi): ")

with httpx.Client(follow_redirects=True, timeout=30) as c:
    r = c.get(f"{BASE}/login/index.php")
    tok = BeautifulSoup(r.text, "html.parser").find("input", {"name": "logintoken"})
    r = c.post(f"{BASE}/login/index.php", data={
        "username": username, "password": password,
        "logintoken": tok["value"] if tok else "",
    })
    if "login/index.php" in str(r.url):
        raise SystemExit("Login muvaffaqiyatsiz")
    print("Login OK")

    # sesskey ni sahifadan olamiz
    html = c.get(f"{BASE}/my/courses.php").text
    m = re.search(r'"sesskey":"([^"]+)"', html)
    if not m:
        raise SystemExit("sesskey topilmadi")
    sesskey = m.group(1)

    # Kurslar ro'yxatini Moodle AJAX orqali olamiz
    payload = [{
        "index": 0,
        "methodname": "core_course_get_enrolled_courses_by_timeline_classification",
        "args": {"offset": 0, "limit": 0, "classification": "all",
                 "sort": "fullname", "customfieldname": "", "customfieldvalue": ""},
    }]
    r = c.post(
        f"{BASE}/lib/ajax/service.php?sesskey={sesskey}"
        "&info=core_course_get_enrolled_courses_by_timeline_classification",
        json=payload,
    )
    data = r.json()
    if data[0].get("error"):
        print("AJAX xato:", data[0].get("exception", data[0]))
        raise SystemExit
    courses = data[0]["data"]["courses"]
    print("Kurslar:", [(x["id"], x["fullname"]) for x in courses])

    # Har bir kursdagi vazifalar va topshirilganlik holati
    for course in courses:
        cid = course["id"]
        html = c.get(f"{BASE}/mod/assign/index.php?id={cid}").text
        s = BeautifulSoup(html, "html.parser")
        links = s.select("a[href*='/mod/assign/view.php?id=']")
        print(f"\n[{course['fullname']}] vazifalar: {len(links)}")
        for a in links:
            page = BeautifulSoup(c.get(a["href"]).text, "html.parser")
            status = "?"
            for row in page.select("table.generaltable tr"):
                cells = [x.get_text(" ", strip=True) for x in row.find_all(["th", "td"])]
                if len(cells) == 2 and ("Submission status" in cells[0] or "topshir" in cells[0].lower()):
                    status = cells[1]
                    break
            print("  ", a.get_text(strip=True)[:45], "->", status)