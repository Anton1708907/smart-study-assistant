"""
Gamification API routes.
GET  /api/gamification          — current XP/level
POST /api/gamification/xp       — manual XP grant (internal use)
GET  /api/missions              — today's missions
POST /api/missions/progress     — update mission progress
GET  /api/assistant/history     — chat history
POST /api/assistant/chat        — send message to AI assistant
POST /api/assistant/recommend   — get study recommendation
GET  /api/onboarding            — onboarding status
POST /api/onboarding/complete   — mark tutorial done
"""
from datetime import datetime
from fastapi import APIRouter, Request, Depends, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from db.models import (User, UserOnboarding, UserAvatar,
                       AssistantChat, Material)
from core.services.gamification import (grant_xp, get_gamification,
                                         get_today_missions,
                                         update_mission_progress,
                                         get_motivation_message)
from core.services.assistant import chat, get_recommendation, get_chat_history
from core.services.analytics  import get_today_progress
from .deps import get_db, get_tid, require_user

router = APIRouter()


# ── Gamification ──────────────────────────────────────────────────────────────

@router.get("/api/gamification")
async def get_game_state(request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    return await get_gamification(db, user.id)


@router.post("/api/gamification/xp")
async def add_xp(request: Request, db: AsyncSession = Depends(get_db)):
    user   = await require_user(request, db)
    data   = await request.json()
    action = data.get("action", "study_material")
    result = await grant_xp(db, user.id, action)
    return result


# ── Missions ──────────────────────────────────────────────────────────────────

@router.get("/api/missions")
async def missions(request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    return await get_today_missions(db, user.id)


@router.post("/api/missions/progress")
async def mission_progress(request: Request, db: AsyncSession = Depends(get_db)):
    user   = await require_user(request, db)
    data   = await request.json()
    mtype  = data.get("type")
    amount = int(data.get("amount", 1))
    completed = await update_mission_progress(db, user.id, mtype, amount)
    xp_result = {}
    for m in completed:
        xp_result = await grant_xp(db, user.id, "mission_complete")
    return {"completed": completed, "xp": xp_result}


# ── Motivation ────────────────────────────────────────────────────────────────

@router.get("/api/motivation")
async def motivation(request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    today = await get_today_progress(db, user.id)
    msg   = get_motivation_message(
        user.current_streak or 0,
        today.get("cards", 0),
        today.get("goal_cards", 20)
    )
    return {"message": msg}


# ── AI Assistant ──────────────────────────────────────────────────────────────

@router.get("/api/assistant/history")
async def assistant_history(request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    return await get_chat_history(db, user.id)


@router.post("/api/assistant/chat")
async def assistant_chat(request: Request, db: AsyncSession = Depends(get_db)):
    user    = await require_user(request, db)
    data    = await request.json()
    message = data.get("message", "").strip()
    mat_uuid= data.get("material_uuid")

    if not message:
        return JSONResponse({"error": "empty message"}, status_code=400)

    # Get material context if viewing a material
    context = None
    if mat_uuid:
        mat = (await db.execute(
            select(Material).where(Material.uuid == mat_uuid)
        )).scalar_one_or_none()
        if mat:
            context = f"Material: {mat.title}\n\n{mat.summary or mat.original_text[:2000]}"

    response = await chat(db, user.id, message, context)

    # Grant XP for using assistant
    await grant_xp(db, user.id, "study_material")

    return {"response": response}


@router.post("/api/assistant/recommend")
async def assistant_recommend(request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    rec  = await get_recommendation(db, user.id)
    return {"recommendation": rec}


# ── Onboarding ────────────────────────────────────────────────────────────────

@router.get("/api/onboarding")
async def onboarding_status(request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    ob = (await db.execute(
        select(UserOnboarding).where(UserOnboarding.user_id == user.id)
    )).scalar_one_or_none()
    return {
        "completed": ob.tutorial_completed if ob else False,
        "step":      ob.current_step if ob else 0,
    }


@router.post("/api/onboarding/complete")
async def onboarding_complete(request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    ob = (await db.execute(
        select(UserOnboarding).where(UserOnboarding.user_id == user.id)
    )).scalar_one_or_none()
    if not ob:
        ob = UserOnboarding(user_id=user.id)
        db.add(ob)
    ob.tutorial_completed = True
    ob.completed_at       = datetime.utcnow()
    await db.commit()
    # XP bonus for completing tutorial
    result = await grant_xp(db, user.id, "daily_goal")
    return {"ok": True, "xp": result}


@router.post("/api/onboarding/step")
async def onboarding_step(request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    data = await request.json()
    step = int(data.get("step", 0))
    ob = (await db.execute(
        select(UserOnboarding).where(UserOnboarding.user_id == user.id)
    )).scalar_one_or_none()
    if not ob:
        ob = UserOnboarding(user_id=user.id)
        db.add(ob)
    ob.current_step = step
    await db.commit()
    return {"ok": True}


# ── Avatar ────────────────────────────────────────────────────────────────────

@router.get("/api/avatar")
async def get_avatar(request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    av = (await db.execute(
        select(UserAvatar).where(UserAvatar.user_id == user.id)
    )).scalar_one_or_none()
    if not av:
        av = UserAvatar(user_id=user.id)
        db.add(av)
        await db.commit()
    return {
        "tier":          av.avatar_type,
        "color_scheme":  av.color_scheme,
        "unlocked_items": av.unlocked_items,
    }
