"""
Shared dependencies used across all route modules.
"""
from fastapi import Request, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from db.models import engine, User
from sqlalchemy import select
from core.services.auth import verify_token, create_token

async_session = async_sessionmaker(engine, expire_on_commit=False)


async def get_db():
    async with async_session() as session:
        yield session


def get_tid(request: Request) -> str | None:
    """Extract telegram_id from token in query param or cookie."""
    token = request.query_params.get("token") or request.cookies.get("auth_token")
    return verify_token(token) if token else None


async def require_user(request: Request, db: AsyncSession) -> User:
    """Get current User or raise 401."""
    tid = get_tid(request)
    if not tid:
        raise HTTPException(status_code=401, detail="Unauthorized")
    user = (await db.execute(
        select(User).where(User.telegram_id == tid)
    )).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    return user


def auth_error_html() -> str:
    return """<html><head><script src="https://cdn.tailwindcss.com"></script></head>
<body class="bg-gray-50 flex items-center justify-center min-h-screen">
<div class="text-center p-8 bg-white rounded-2xl shadow-lg max-w-sm mx-4">
  <div class="text-5xl mb-4">🔐</div>
  <h2 class="text-xl font-bold text-gray-800 mb-2">Потрібна авторизація</h2>
  <p class="text-gray-500 text-sm">Напиши <b>/dashboard</b> у Telegram-боті щоб отримати посилання.</p>
</div></body></html>"""
