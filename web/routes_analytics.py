"""
Analytics & Advanced routes v6:
- /analytics  — full analytics dashboard
- /api/analytics/* — data endpoints
- /api/goals  — daily goals
- /api/translate-card — flashcard translation
- Group flashcards tab
"""
import json
from datetime import datetime, date, timedelta
from fastapi import APIRouter, Request, Depends, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy import select, func, desc

from db.models import (engine, User, Material, MaterialGroup, Flashcard,
                       QuizQuestion, QuizResult, UserActivity, UserGoals,
                       UserBadge, GroupFlashcard, FlashcardTranslation,
                       ActivityLog, GenerationSettings)
from core.services.auth import verify_token, create_token
from core.services.analytics import (get_heatmap_data, get_weak_topics,
                                        get_today_progress, record_card_review,
                                        record_quiz_complete, award_badge)

router = APIRouter()
async_session = async_sessionmaker(engine, expire_on_commit=False)
templates = Jinja2Templates(directory="web/templates")


def get_tid(request: Request) -> str | None:
    token = request.query_params.get("token") or request.cookies.get("auth_token")
    return verify_token(token) if token else None


async def get_db():
    async with async_session() as session:
        yield session


async def require_user(request: Request, db: AsyncSession) -> User:
    tid = get_tid(request)
    if not tid:
        raise HTTPException(401)
    user = (await db.execute(select(User).where(User.telegram_id == tid))).scalar_one_or_none()
    if not user:
        raise HTTPException(401)
    return user


# ── Analytics Page ────────────────────────────────────────────────────────────

@router.get("/analytics", response_class=HTMLResponse)
async def analytics_page(request: Request, db: AsyncSession = Depends(get_db), token: str = None):
    tid = verify_token(token) if token else get_tid(request)
    if not tid:
        return HTMLResponse(_auth_err(), status_code=401)
    user = (await db.execute(select(User).where(User.telegram_id == tid))).scalar_one_or_none()
    if not user:
        return HTMLResponse(_auth_err(), status_code=401)

    heatmap   = await get_heatmap_data(db, user.id, 90)
    weak      = await get_weak_topics(db, user.id)
    today_p   = await get_today_progress(db, user.id)
    badges    = (await db.execute(
        select(UserBadge).where(UserBadge.user_id == user.id)
        .order_by(desc(UserBadge.achieved_at))
    )).scalars().all()

    # Quiz accuracy over last 14 days
    acc_days = []
    for i in range(13, -1, -1):
        d = date.today() - timedelta(days=i)
        rows = (await db.execute(
            select(QuizResult)
            .where(QuizResult.user_id == user.id,
                   func.date(QuizResult.taken_at) == d)
        )).scalars().all()
        if rows:
            avg = sum(r.score/r.total*100 for r in rows if r.total) / len(rows)
            acc_days.append({"date": d.strftime("%d.%m"), "acc": round(avg)})
        else:
            acc_days.append({"date": d.strftime("%d.%m"), "acc": None})

    # Study minutes per day (last 7)
    study_days = []
    for i in range(6, -1, -1):
        d = date.today() - timedelta(days=i)
        act = (await db.execute(
            select(UserActivity).where(UserActivity.user_id == user.id,
                                       UserActivity.date == d)
        )).scalar_one_or_none()
        study_days.append({"date": d.strftime("%d.%m"), "minutes": act.study_minutes if act else 0})

    # Missed days this month
    today = date.today()
    month_start = today.replace(day=1)
    all_days = (today - month_start).days + 1
    active_days_count = (await db.execute(
        select(func.count(UserActivity.id))
        .where(UserActivity.user_id == user.id,
               UserActivity.date >= month_start,
               UserActivity.cards_reviewed + UserActivity.quizzes_completed > 0)
    )).scalar() or 0
    missed_days = max(0, all_days - active_days_count)

    new_token = create_token(tid)
    resp = templates.TemplateResponse("analytics.html", {
        "request": request,
        "user": user,
        "heatmap": json.dumps(heatmap),
        "weak_topics": weak,
        "today": today_p,
        "badges": badges,
        "acc_days": json.dumps(acc_days),
        "study_days": json.dumps(study_days),
        "missed_days": missed_days,
        "token": new_token,
    })
    resp.set_cookie("auth_token", new_token, max_age=30*86400, httponly=True, samesite="lax")
    return resp


# ── Goals API ─────────────────────────────────────────────────────────────────

@router.post("/api/goals")
async def save_goals(request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    data = await request.json()
    g = (await db.execute(select(UserGoals).where(UserGoals.user_id == user.id))).scalar_one_or_none()
    if not g:
        g = UserGoals(user_id=user.id)
        db.add(g)
    g.cards_per_day   = int(data.get("cards", 20))
    g.quizzes_per_day = int(data.get("quizzes", 5))
    g.minutes_per_day = int(data.get("minutes", 20))
    g.updated_at      = datetime.utcnow()
    await db.commit()
    return {"ok": True}


@router.get("/api/goals")
async def get_goals(request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    g = (await db.execute(select(UserGoals).where(UserGoals.user_id == user.id))).scalar_one_or_none()
    return {"cards": g.cards_per_day if g else 20,
            "quizzes": g.quizzes_per_day if g else 5,
            "minutes": g.minutes_per_day if g else 20}


# ── Analytics data endpoints ──────────────────────────────────────────────────

@router.get("/api/analytics/heatmap")
async def api_heatmap(request: Request, days: int = 90, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    return await get_heatmap_data(db, user.id, days)


@router.get("/api/analytics/today")
async def api_today(request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    return await get_today_progress(db, user.id)


@router.get("/api/analytics/weak-topics")
async def api_weak(request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    return await get_weak_topics(db, user.id)


# ── Flashcard translation ─────────────────────────────────────────────────────

@router.post("/api/translate-card")
async def translate_card(request: Request, db: AsyncSession = Depends(get_db)):
    data        = await request.json()
    card_id     = data.get("card_id")
    target_lang = data.get("target_lang", "en")

    card = (await db.execute(select(Flashcard).where(Flashcard.id == card_id))).scalar_one_or_none()
    if not card:
        raise HTTPException(404)

    # Check cache
    existing = (await db.execute(
        select(FlashcardTranslation)
        .where(FlashcardTranslation.original_flashcard_id == card_id,
               FlashcardTranslation.language_code == target_lang)
    )).scalar_one_or_none()
    if existing:
        return {"front": existing.translated_front, "back": existing.translated_back, "cached": True}

    # Generate via AI
    from core.ai_service import _chat
    lang_names = {"en":"English","uk":"Ukrainian","pl":"Polish","de":"German","es":"Spanish"}
    lang_name  = lang_names.get(target_lang, target_lang)

    raw = _chat(f"""Translate this flashcard to {lang_name}.
Return ONLY a JSON object, no extra text.

Front: {card.front}
Back: {card.back}

Format: {{"front": "translated front", "back": "translated back"}}""", max_tokens=300)

    import re
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"): raw = raw[4:]

    result = json.loads(raw.strip())
    db.add(FlashcardTranslation(
        original_flashcard_id=card_id,
        language_code=target_lang,
        translated_front=result["front"],
        translated_back=result["back"],
    ))
    await db.commit()
    return {"front": result["front"], "back": result["back"], "cached": False}


# ── Group Flashcards ──────────────────────────────────────────────────────────

@router.get("/api/groups/{group_id}/flashcards")
async def get_group_flashcards(group_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    cards = (await db.execute(
        select(GroupFlashcard).where(GroupFlashcard.group_id == group_id)
        .order_by(GroupFlashcard.created_at)
    )).scalars().all()
    return [{"id": c.id, "front": c.front_text, "back": c.back_text} for c in cards]


@router.post("/api/groups/{group_id}/flashcards/generate")
async def gen_group_flashcards_save(group_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    data = await request.json()
    count      = int(data.get("count", 10))
    difficulty = data.get("difficulty", "medium")

    mats = (await db.execute(select(Material).where(Material.group_id == group_id))).scalars().all()
    if not mats:
        return JSONResponse({"error": "No materials"}, status_code=400)

    combined = "\n\n".join(m.summary or m.original_text[:2000] for m in mats)[:10000]
    from core.services.ai_service import generate_flashcards, detect_content_type
    mode  = detect_content_type(combined)
    cards = generate_flashcards(combined, count=count, difficulty=difficulty, mode=mode)

    # Replace old group flashcards
    old = (await db.execute(select(GroupFlashcard).where(GroupFlashcard.group_id == group_id))).scalars().all()
    for c in old: await db.delete(c)
    await db.flush()

    for c in cards:
        db.add(GroupFlashcard(group_id=group_id, front_text=c.get("front",""), back_text=c.get("back","")))
    await db.commit()
    return {"ok": True, "count": len(cards)}


@router.post("/api/groups/{group_id}/flashcards/copy-to-library")
async def copy_group_cards_to_library(group_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    from db.models import UserFlashcard
    user = await require_user(request, db)
    data = await request.json()
    card_ids = data.get("card_ids", [])  # empty = all

    query = select(GroupFlashcard).where(GroupFlashcard.group_id == group_id)
    if card_ids:
        query = query.where(GroupFlashcard.id.in_(card_ids))
    cards = (await db.execute(query)).scalars().all()

    added = 0
    for c in cards:
        db.add(UserFlashcard(user_id=user.id, group_id=group_id,
                             front_text=c.front_text, back_text=c.back_text))
        added += 1
    await db.commit()
    return {"ok": True, "added": added}


def _auth_err():
    return """<html><head><script src="https://cdn.tailwindcss.com"></script></head>
<body class="flex items-center justify-center min-h-screen bg-gray-50">
<div class="text-center p-8 bg-white rounded-2xl shadow max-w-sm">
  <div class="text-5xl mb-4">🔐</div>
  <p class="text-gray-600 text-sm">Напиши /dashboard у Telegram-боті.</p>
</div></body></html>"""
