import asyncio
from database.db import init_db
from services.reminder_service import find_due_reminders


async def main():
    await init_db()
    due = await find_due_reminders()

    print(f"\nHozir yuborilishi kerak bo'lgan eslatmalar: {len(due)} ta\n")
    for assignment, reminder_type in due:
        print(f"[{reminder_type}] {assignment.title} — {assignment.course_name}")
        print(f"    Deadline: {assignment.deadline}")


if __name__ == "__main__":
    asyncio.run(main())