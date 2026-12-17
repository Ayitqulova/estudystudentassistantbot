from services.crypto_service import encrypt, decrypt

secret = encrypt("sinov_parol")
print("Shifrlangan:", secret)
print("Ochilgan:", decrypt(secret))