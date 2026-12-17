from dataclasses import dataclass
from datetime import datetime


@dataclass
class Assignment:
    """estudy tizimidagi bitta vazifa/tadbirni ifodalaydi."""
    id: str            # kalendardagi UID — takrorlanmas identifikator
    title: str         # vazifa nomi
    course_name: str   # qaysi fanga tegishli
    deadline: datetime # topshirish muddati (timezone-aware)
    url: str = ""      # vazifaga havola (bo'lmasligi ham mumkin)

    def __repr__(self):
        return f"<Assignment {self.title!r} deadline={self.deadline}>"