from __future__ import annotations

import bcrypt


def hash_password(plain: str) -> str:
    if len(plain.encode()) > 72:
        raise ValueError("password longer than 72 bytes is not supported by bcrypt")
    return bcrypt.hashpw(plain.encode(), bcrypt.gensalt(rounds=12)).decode()


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode()[:72], hashed.encode())
    except ValueError:
        return False
