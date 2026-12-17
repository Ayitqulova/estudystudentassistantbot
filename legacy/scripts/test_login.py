import getpass
import httpx
from bs4 import BeautifulSoup

BASE = "https://estudy.iiau.uz"

username = input("Login: ")
password = getpass.getpass("Parol (ko'rinmaydi): ")

with httpx.Client(follow_redirects=True, timeout=30) as c:
    r = c.get(f"{BASE}/login/index.php")
    soup = BeautifulSoup(r.text, "html.parser")
    tok = soup.find("input", {"name": "logintoken"})

    r = c.post(f"{BASE}/login/index.php", data={
        "username": username,
        "password": password,
        "logintoken": tok["value"] if tok else "",
    })

    if "login/index.php" in str(r.url):
        print("Login muvaffaqiyatsiz (parol xato yoki CAPTCHA/2FA bor)")
    else:
        print("Login OK ->", r.url)
        r = c.get(f"{BASE}/my/courses.php")
        s = BeautifulSoup(r.text, "html.parser")
        for a in s.select("a[href*='course/view.php?id=']"):
            print(a.get_text(strip=True)[:40], "->", a["href"])