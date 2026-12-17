"""Rollar, ruxsatlar va boshqaruv amallari. Har bir amal SERVER TOMONIDA tekshiriladi:
tugmani yashirish yetarli emas — soxta callback yuborilsa ham shu yerda rad etiladi.

Rollar:
- super_admin: faqat config.SUPER_ADMIN_ID (bazadagi yozuv yoki buyruq bilan berilmaydi);
- admin: Super Admin tayinlaydi (users.role = 'admin');
- user: oddiy talaba.
"""
from typing import Optional

from config import config
from database import admin_repo, repository as repo
from utils.logger import get_logger

logger = get_logger(__name__)

SUPER_ADMIN, ADMIN, USER = "super_admin", "admin", "user"
_RANK = {USER: 0, ADMIN: 1, SUPER_ADMIN: 2}


class PermissionDenied(Exception):
    """Foydalanuvchiga ko'rsatiladigan tushunarli sabab bilan."""


def is_super_admin(telegram_id: int) -> bool:
    return bool(config.SUPER_ADMIN_ID) and telegram_id == config.SUPER_ADMIN_ID


async def role_of(telegram_id: int) -> str:
    if is_super_admin(telegram_id):
        return SUPER_ADMIN
    user = await repo.get_user(telegram_id)
    if user and user.role == ADMIN and not user.is_blocked:
        return ADMIN
    return USER


async def is_staff(telegram_id: int) -> bool:
    """Admin panelga kira oladimi (Admin yoki Super Admin)."""
    return await role_of(telegram_id) in (ADMIN, SUPER_ADMIN)


async def is_blocked(telegram_id: int) -> bool:
    if is_super_admin(telegram_id):
        return False  # Super Admin hech qachon bloklanmaydi
    user = await repo.get_user(telegram_id)
    return bool(user and user.is_blocked)


async def _require_staff(actor_id: int) -> str:
    role = await role_of(actor_id)
    if role not in (ADMIN, SUPER_ADMIN):
        raise PermissionDenied("Bu bo'lim faqat administratorlar uchun.")
    return role


async def _target_user(target_id: int):
    user = await repo.get_user(target_id)
    if not user:
        raise PermissionDenied("Foydalanuvchi topilmadi.")
    return user


# ---------- Amallar ----------

async def grant_admin(actor_id: int, target_id: int):
    """Faqat Super Admin Admin tayinlaydi."""
    if not is_super_admin(actor_id):
        raise PermissionDenied("Admin tayinlash faqat Super Admin'ga ruxsat etilgan.")
    if is_super_admin(target_id):
        raise PermissionDenied("Super Admin rolini o'zgartirib bo'lmaydi.")
    target = await _target_user(target_id)
    if target.is_blocked:
        raise PermissionDenied("Bloklangan foydalanuvchini Admin qilib bo'lmaydi. Avval blokdan chiqaring.")
    await admin_repo.set_role(target_id, ADMIN)
    await admin_repo.audit(actor_id, "grant_admin", target_id)
    logger.info(f"AUDIT: {actor_id} -> {target_id} Admin qilindi")


async def add_admin_by_id(actor_id: int, target_id: int):
    """Super Admin istalgan Telegram ID'ni Admin qiladi — u botda ro'yxatdan o'tmagan bo'lsa ham."""
    if not is_super_admin(actor_id):
        raise PermissionDenied("Admin tayinlash faqat Super Admin'ga ruxsat etilgan.")
    if target_id <= 0:
        raise PermissionDenied("Telegram ID noto'g'ri.")
    if is_super_admin(target_id):
        raise PermissionDenied("Bu Super Admin'ning o'zi.")
    await admin_repo.ensure_user(target_id)
    await grant_admin(actor_id, target_id)


async def list_admins(actor_id: int):
    if not is_super_admin(actor_id):
        raise PermissionDenied("Adminlar ro'yxati faqat Super Admin uchun.")
    return await admin_repo.list_admins()


async def revoke_admin(actor_id: int, target_id: int):
    """Faqat Super Admin Admin huquqini bekor qiladi."""
    if not is_super_admin(actor_id):
        raise PermissionDenied("Admin huquqini bekor qilish faqat Super Admin'ga ruxsat etilgan.")
    if is_super_admin(target_id):
        raise PermissionDenied("Super Admin rolini bekor qilib bo'lmaydi.")
    await _target_user(target_id)
    await admin_repo.set_role(target_id, USER)
    await admin_repo.audit(actor_id, "revoke_admin", target_id)
    logger.info(f"AUDIT: {actor_id} -> {target_id} Admin huquqi olindi")


async def set_block(actor_id: int, target_id: int, blocked: bool):
    """Admin — faqat oddiy foydalanuvchini; Super Admin — Admin va oddiyni.
    Super Adminni hech kim bloklay olmaydi, o'zini ham bloklab bo'lmaydi."""
    actor_role = await _require_staff(actor_id)
    if is_super_admin(target_id):
        raise PermissionDenied("Super Admin'ni bloklab bo'lmaydi.")
    if target_id == actor_id:
        raise PermissionDenied("O'zingizni bloklay olmaysiz.")
    target = await _target_user(target_id)
    if target.role == ADMIN and actor_role != SUPER_ADMIN:
        raise PermissionDenied("Admin'ni faqat Super Admin bloklay oladi.")
    await admin_repo.set_blocked(target_id, blocked)
    if blocked and target.role == ADMIN:
        await admin_repo.set_role(target_id, USER)  # bloklangan Admin huquqini yo'qotadi
    await admin_repo.audit(actor_id, "block" if blocked else "unblock", target_id)
    logger.info(f"AUDIT: {actor_id} -> {target_id} {'bloklandi' if blocked else 'blokdan chiqarildi'}")


async def view_user(actor_id: int, target_id: int):
    """Foydalanuvchi kartasi: faqat Admin/Super Admin. Parol va login ko'rsatilmaydi."""
    await _require_staff(actor_id)
    return await _target_user(target_id)


async def list_users(actor_id: int, offset: int = 0, limit: int = 10):
    await _require_staff(actor_id)
    return await admin_repo.list_users(offset, limit)


async def search_users(actor_id: int, query: str):
    await _require_staff(actor_id)
    return await admin_repo.search_users(query)


# ---------- Faqat Super Admin: talabalar holatini ko'rish va boshqarish ----------
# Ko'rinadi: bot bazasidagi ma'lumotlar (vazifalar, muddatlar, topshirilganlik, fayllar, faollik).
# KO'RINMAYDI: parol va eStudy login; talaba nomidan eStudy'ga kirib baholarni olish
# (bu talabaning shaxsiy akkauntiga roziligisiz kirish bo'lardi).

def _require_super(actor_id: int):
    if not is_super_admin(actor_id):
        raise PermissionDenied("Bu imkoniyat faqat Super Admin uchun.")


async def view_user_assignments(actor_id: int, target_id: int) -> dict:
    """Talabaning vazifalari guruhlarga bo'lingan: faol oyna (7 kun), keyinroq, muddati o'tgan, topshirilgan."""
    _require_super(actor_id)
    await _target_user(target_id)
    from datetime import datetime, timezone
    from utils.timeutils import active_window_end, is_active, is_overdue
    now = datetime.now(timezone.utc)
    items = [a for a in (await repo.get_all_assignments(target_id)).values() if a.in_window or a.submitted]
    groups = {
        "active": sorted([a for a in items if not a.submitted and is_active(a.deadline, now)],
                         key=lambda a: a.deadline),
        "later": sorted([a for a in items if not a.submitted and a.deadline > active_window_end(now)],
                        key=lambda a: a.deadline),
        "overdue": sorted([a for a in items if not a.submitted and is_overdue(a.deadline, now)],
                          key=lambda a: a.deadline, reverse=True),
        "submitted": sorted([a for a in items if a.submitted], key=lambda a: a.deadline, reverse=True),
    }
    await admin_repo.audit(actor_id, "view_assignments", target_id)
    return groups


async def view_user_uploads(actor_id: int, target_id: int):
    _require_super(actor_id)
    await _target_user(target_id)
    from database.upload_repo import list_user_uploads
    await admin_repo.audit(actor_id, "view_uploads", target_id)
    return await list_user_uploads(target_id, limit=15)


async def group_overview(actor_id: int) -> list:
    """Har bir talaba bo'yicha qisqa holat (bazadan). Faol oyna bo'yicha topshirilmaganlar ko'p bo'lganlar avval."""
    _require_super(actor_id)
    from datetime import datetime, timezone
    from utils.timeutils import is_active, is_overdue
    now = datetime.now(timezone.utc)
    rows = []
    for u in await admin_repo.list_users(0, 1000):
        items = (await repo.get_all_assignments(u.telegram_id)).values()
        pending = [a for a in items if not a.submitted and a.in_window]
        rows.append({
            "user": u,
            "active": sum(1 for a in pending if is_active(a.deadline, now)),
            "overdue": sum(1 for a in pending if is_overdue(a.deadline, now)),
            "submitted": sum(1 for a in items if a.submitted),
            "next": min((a.deadline for a in pending if is_active(a.deadline, now)), default=None),
        })
    rows.sort(key=lambda r: (-r["active"], -r["overdue"]))
    await admin_repo.audit(actor_id, "view_group")
    return rows


async def set_user_notify(actor_id: int, target_id: int, enabled: bool):
    _require_super(actor_id)
    await _target_user(target_id)
    await repo.set_notify(target_id, enabled)
    await admin_repo.audit(actor_id, "notify_on" if enabled else "notify_off", target_id)


async def force_sync(actor_id: int, target_id: int) -> str:
    """Talaba uchun eStudy'ni hozir tekshirish — bot har soatda qiladigan ishning o'zi
    (talaba ro'yxatdan o'tganda rozilik bergan maqsad). Natija: ok / unavailable / bad_login / error."""
    _require_super(actor_id)
    target = await _target_user(target_id)
    if not target.is_active or target.is_blocked:
        raise PermissionDenied("Talaba eStudy'ga ulanmagan yoki bloklangan.")
    from services.sync_service import sync_and_notify
    status, _ = await sync_and_notify(target)
    await admin_repo.audit(actor_id, "force_sync", target_id, status)
    return status


def can_manage_target(actor_role: str, target_id: int, target_role: str) -> bool:
    """Kartada qaysi tugmalar ko'rinsin (faqat qulaylik uchun — tekshiruv amallarning o'zida)."""
    if target_id == config.SUPER_ADMIN_ID:
        return False
    return _RANK[actor_role] > _RANK.get(target_role, 0)


def role_label(telegram_id: int, role: Optional[str]) -> str:
    if is_super_admin(telegram_id):
        return "👑 Super Admin"
    return "🛡 Admin" if role == ADMIN else "👤 Foydalanuvchi"
