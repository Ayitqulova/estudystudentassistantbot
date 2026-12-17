from abc import ABC, abstractmethod
from typing import List
from estudy.models import Assignment


class BaseProvider(ABC):
    """estudy'dan vazifalarni olishning umumiy interfeysi.

    Har qanday provayder (iCal, API, HTML) shu klassdan meros olib,
    get_assignments() metodini amalga oshirishi kerak. Shunda
    sync_service.py qaysi provayder ishlatilayotganini bilishi shart emas.
    """

    @abstractmethod
    async def get_assignments(self) -> List[Assignment]:
        """Barcha (yaqin va kelgusi) vazifalar ro'yxatini qaytaradi."""
        raise NotImplementedError