import getpass
from estudy.html_provider import EstudyClient

u = input("Login: ")
p = getpass.getpass("Parol: ")

with EstudyClient(u, p) as cl:
    items = cl.get_upcoming()
    print("Jami:", len(items))
    for a in items:
        print(f"{a.deadline:%d-%b %H:%M} | {a.course_name[:22]} | {a.title[:40]} | {a.assign_id}")