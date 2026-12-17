"""Parolni shifrlash va ochish (Fernet)."""
from cryptography.fernet import Fernet, InvalidToken

from config import config


class CryptoError(Exception):
    pass


def _fernet() -> Fernet:
    if not config.ENCRYPTION_KEY:
        raise CryptoError("ENCRYPTION_KEY .env faylida yo'q")
    return Fernet(config.ENCRYPTION_KEY.encode())


def encrypt(text: str) -> str:
    return _fernet().encrypt(text.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        raise CryptoError("Parolni ochib bo'lmadi (kalit o'zgargan bo'lishi mumkin)")