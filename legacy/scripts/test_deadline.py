import getpass
import html
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from estudy.html_provider import BASE, EstudyClient

TZ = ZoneInfo("Asia/Tashkent")

u = input("Login: ")
p = getpass.getpass("Parol: ")

with EstudyClient(u, p) as cl:
    payload = [{
        "index": 0,
        "methodname": "core_calendar_get_action_events_by_timesort",
        "args": {
            "limitnum": 50,
            "timesortfrom": int(time.time()),
            "limittononsuspendedevents": True,
        },
    }]
    r = cl._client.post(
        f"{BASE}/lib/ajax/service.php?sesskey={cl._sesskey}"
        "&info=core_calendar_get_action_events_by_timesort",
        json=payload,
    )
    data = r.json()[0]
    if data.get("error"):
        raise SystemExit(f"AJAX xato: {data}")

    events = data["data"]["events"]
    print("Kelajakdagi tadbirlar:", len(events))
    for i, e in enumerate(events[:10]):
        name = html.unescape(e["name"]).removesuffix(" is due")
        m = re.search(r"id=(\d+)", e.get("url", ""))
        cmid = m.group(1) if m else "?"
        line = (
            f"{datetime.fromtimestamp(e['timesort'], TZ):%d-%b %H:%M}"
            f" | {e.get('course', {}).get('fullname')}"
            f" | {name[:35]}"
            f" | cmid={cmid}"
            f" | actionable={e.get('action', {}).get('actionable')}"
        )
        if i < 5 and cmid != "?":
            line += f" | sahifada: {cl.get_submission_status(e['url'])[1]}"
        print(line)