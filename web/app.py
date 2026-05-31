"""
Smart Study Assistant — FastAPI application factory.

Route modules:
  web/routes/dashboard.py   — main dashboard
  web/routes/materials.py   — material page + CRUD + quiz/flashcard APIs
  web/routes/generation.py  — AI generation endpoints
  web/routes/user.py        — personal flashcard library + preferences
  web/routes_groups.py      — groups management
  web/routes_analytics.py   — analytics dashboard + goals + badges
"""
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles

from db.models import init_db

# ── App lifecycle ─────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    yield


app = FastAPI(
    title="Smart Study Assistant",
    description="AI-powered learning platform with Telegram bot integration",
    version="6.0.0",
    lifespan=lifespan,
)


# ── Middleware ────────────────────────────────────────────────────────────────

@app.middleware("http")
async def add_ngrok_header(request: Request, call_next):
    """Skip ngrok browser warning for all responses."""
    response = await call_next(request)
    response.headers["ngrok-skip-browser-warning"] = "true"
    return response


# ── Routers ───────────────────────────────────────────────────────────────────

from web.routes.dashboard   import router as dashboard_router
from web.routes.materials   import router as materials_router
from web.routes.generation  import router as generation_router
from web.routes.user        import router as user_router
from web.routes_groups      import router as groups_router
from web.routes_analytics      import router as analytics_router
from web.routes.gamification   import router as gamification_router

app.include_router(dashboard_router)
app.include_router(materials_router)
app.include_router(generation_router)
app.include_router(user_router)
app.include_router(groups_router)
app.include_router(analytics_router)
app.include_router(gamification_router)
