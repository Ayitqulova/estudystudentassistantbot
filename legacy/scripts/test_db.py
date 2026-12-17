import asyncio
from datetime import datetime, timedelta, timezone

from database.db import init_db
from database import repository as repo


async def main():
    await init_db()
    await repo.add_user(111, "test_login", "gAAAA_fake")
    print("Users:", await repo.get_all_users())

    dl = datetime.now(timezone.utc) + timedelta(days=1)
    print("Yangimi?", await repo.upsert_assignment(111, 1, "Fan", "Vazifa 1", dl, "http://x", False))
    print("Yangimi?", await repo.upsert_assignment(111, 1, "Fan", "Vazifa 1", dl, "http://x", False))
    print("Pending:", await repo.get_pending_assignments(111))

    print("Yuborilganmi?", await repo.is_reminder_sent(111, 1, "2h"))
    await repo.mark_reminder_sent(111, 1, "2h")
    print("Yuborilganmi?", await repo.is_reminder_sent(111, 1, "2h"))

    await repo.remove_user(111)
    print("Logoutdan keyin:", await repo.get_all_users(), await repo.get_pending_assignments(111))


asyncio.run(main())