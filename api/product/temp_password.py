"""Temporary passwords a company sets for a customer who forgot theirs.

The password is shown to the company once and never stored: the user table keeps its ordinary bcrypt hash, and a marker row
(holding only a random value) says the password must be changed at the next sign-in and stops working after a day."""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from api.db.models import UserModel
from api.db.product_models import ProductAuthTokenModel
from api.utils.auth import hash_password

KIND = "temppw"
HOURS = 24
_LETTERS = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # nothing that reads two ways (0/O, 1/l/I)


async def clear(session: AsyncSession, user_id: int) -> None:
    """The user's password is their own again (they changed it, or someone set a new one another way)."""
    await session.execute(update(ProductAuthTokenModel).where(
        ProductAuthTokenModel.user_id == user_id, ProductAuthTokenModel.kind == KIND, ProductAuthTokenModel.used_at.is_(None)).values(used_at=datetime.now(UTC)))


async def pending(session: AsyncSession, user_id: int) -> ProductAuthTokenModel | None:
    """The marker when this user's current password is a temporary one."""
    return await session.scalar(select(ProductAuthTokenModel).where(
        ProductAuthTokenModel.user_id == user_id, ProductAuthTokenModel.kind == KIND, ProductAuthTokenModel.used_at.is_(None)).limit(1))


def expired(row: ProductAuthTokenModel) -> bool:
    exp = row.expires_at if row.expires_at.tzinfo else row.expires_at.replace(tzinfo=UTC)
    return exp < datetime.now(UTC)


async def issue(session: AsyncSession, user: UserModel) -> tuple[str, datetime]:
    password = "-".join("".join(secrets.choice(_LETTERS) for _ in range(4)) for _ in range(3))
    await clear(session, user.id)
    user.password_hash = hash_password(password)
    until = datetime.now(UTC) + timedelta(hours=HOURS)
    session.add(ProductAuthTokenModel(user_id=user.id, kind=KIND, token_hash=hashlib.sha256(secrets.token_bytes(32)).hexdigest(), expires_at=until))
    await session.flush()
    return password, until
