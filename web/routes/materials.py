"""
Material routes — view, notes, rename, delete, XP, missions.
Every user action that grants XP does so here, in one place.
"""
import json, random
from datetime import datetime
from fastapi import APIRouter, Request, Depends, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc

from db.models import (User, Material, Flashcard, QuizQuestion,
                       QuizResult, StudySession, ActivityLog)
from core.services.auth        import verify_token, create_token
from core.services.utils       import sm2_update
from core.services.analytics   import record_quiz_complete, record_card_review, record_material_open
from core.services.gamification import grant_xp, update_mission_progress
from .deps import get_db, get_tid

router    = APIRouter()
templates = Jinja2Templates(directory="web/templates")


# ── Helper: resolve user from tid (plain id or token) ────────────────────────

async def _resolve_user(db: AsyncSession, tid_raw) -> User | None:
    if not tid_raw:
        return None
    tid = str(tid_raw).strip()
    if not tid:
        return None
    user = (await db.execute(
        select(User).where(User.telegram_id == tid)
    )).scalar_one_or_none()
    if user:
        return user
    # fallback: maybe it's a raw token
    decoded = verify_token(tid)
    if decoded:
        user = (await db.execute(
            select(User).where(User.telegram_id == decoded)
        )).scalar_one_or_none()
    return user


# ── Material page ─────────────────────────────────────────────────────────────

@router.get("/m/{mat_uuid}", response_class=HTMLResponse)
async def material_page(request: Request, mat_uuid: str,
                        db: AsyncSession = Depends(get_db), token: str = None):
    material = (await db.execute(
        select(Material).where(Material.uuid == mat_uuid)
    )).scalar_one_or_none()
    if not material:
        raise HTTPException(404, "Матеріал не знайдено")

    tid  = verify_token(token) if token else get_tid(request)
    user = await _resolve_user(db, tid)

    material.last_opened_at = datetime.utcnow()
    session_id = None

    if user:
        try:
            db.add(ActivityLog(user_id=user.id, material_id=material.id,
                               action="open_material", detail=material.title))
            sess = StudySession(user_id=user.id, material_id=material.id)
            db.add(sess)
            await db.flush()
            session_id = sess.id

            # Grant XP + missions for opening material — wrapped so errors never 500
            await grant_xp(db, user.id, "study_material")
            await update_mission_progress(db, user.id, "material", 1)
        except Exception as e:
            print(f"[material_page] gamification error (non-fatal): {e}")
            await db.rollback()

    try:
        await db.commit()
    except Exception:
        await db.rollback()

    flashcards = (await db.execute(
        select(Flashcard).where(Flashcard.material_id == material.id)
    )).scalars().all()

    questions = (await db.execute(
        select(QuizQuestion).where(QuizQuestion.material_id == material.id)
    )).scalars().all()

    quiz_data = []
    for q in questions:
        wrong = json.loads(q.wrong_answers)
        opts  = wrong + [q.correct_answer]
        random.shuffle(opts)
        quiz_data.append({"id": q.id, "question": q.question,
                          "options": opts, "correct": q.correct_answer})

    past_results = (await db.execute(
        select(QuizResult)
        .where(QuizResult.material_id == material.id,
               QuizResult.user_id == (user.id if user else -1))
        .order_by(desc(QuizResult.taken_at)).limit(5)
    )).scalars().all()

    new_token = create_token(tid) if tid else ""
    tags = [t.strip() for t in (material.tags or "").split(",") if t.strip()]

    resp = templates.TemplateResponse("material.html", {
        "request":         request,
        "material":        material,
        "flashcards":      flashcards,
        "quiz_data":       json.dumps(quiz_data, ensure_ascii=False),
        "total_cards":     len(flashcards),
        "total_questions": len(questions),
        "token":           new_token,
        "telegram_id":     tid or "",
        "session_id":      session_id or "",
        "past_results":    past_results,
        "tags":            tags,
        "user_streak":     user.current_streak if user else 0,
    })
    if new_token:
        resp.set_cookie("auth_token", new_token, max_age=30*86400,
                        httponly=True, samesite="lax")
    return resp


# ── Session end ───────────────────────────────────────────────────────────────

@router.post("/api/session-end")
async def session_end(request: Request, db: AsyncSession = Depends(get_db)):
    data     = await request.json()
    sess_id  = data.get("session_id")
    duration = int(data.get("duration_seconds", 0))
    if not sess_id:
        return {"ok": False}
    sess = (await db.execute(
        select(StudySession).where(StudySession.id == int(sess_id))
    )).scalar_one_or_none()
    if sess:
        sess.ended_at         = datetime.utcnow()
        sess.duration_seconds = duration
        user = (await db.execute(select(User).where(User.id == sess.user_id))).scalar_one_or_none()
        if user:
            user.total_study_seconds = (user.total_study_seconds or 0) + duration
        mat = (await db.execute(select(Material).where(Material.id == sess.material_id))).scalar_one_or_none()
        if mat:
            mat.total_study_seconds = (mat.total_study_seconds or 0) + duration
        # Record minutes for analytics + mission
        if duration > 0:
            await record_material_open(db, sess.user_id, duration)
            await update_mission_progress(db, sess.user_id, "minutes",
                                          max(1, duration // 60))
        await db.commit()
    return {"ok": True}


# ── Flashcard review ──────────────────────────────────────────────────────────

@router.post("/api/flashcard-review")
async def flashcard_review(request: Request, db: AsyncSession = Depends(get_db)):
    data    = await request.json()
    card_id = data.get("card_id")
    quality = int(data.get("quality", 3))
    tid_raw = data.get("telegram_id") or get_tid(request)

    card = (await db.execute(
        select(Flashcard).where(Flashcard.id == card_id)
    )).scalar_one_or_none()
    if not card:
        return JSONResponse({"error": "card not found"}, status_code=404)

    # SM-2 update
    new_ease, new_interval, new_reps, next_review = sm2_update(
        card.easiness, card.interval, card.repetitions, quality
    )
    card.easiness       = new_ease
    card.interval       = new_interval
    card.repetitions    = new_reps
    card.next_review    = next_review
    card.times_reviewed = (card.times_reviewed or 0) + 1
    card.last_reviewed  = datetime.utcnow()

    xp_result          = {}
    missions_completed = []

    user = await _resolve_user(db, tid_raw)
    if user:
        try:
            await record_card_review(db, user.id)
            xp_result = await grant_xp(db, user.id, "card_review")
            if quality >= 4:
                bonus = await grant_xp(db, user.id, "quiz_correct")
                xp_result["xp_gained"] = (xp_result.get("xp_gained") or 0) + (bonus.get("xp_gained") or 0)
                if bonus.get("leveled_up"):
                    xp_result["leveled_up"] = True
                    xp_result["new_level"]  = bonus.get("new_level")
            missions_completed = await update_mission_progress(db, user.id, "cards", 1)
        except Exception as e:
            print(f"[flashcard_review] gamification error: {e}")
            await db.rollback()

    try:
        await db.commit()
    except Exception:
        await db.rollback()
    return {
        "ok":                True,
        "next_review_days":  new_interval,
        "xp":                xp_result,
        "missions_completed": missions_completed,
    }


# ── Quiz result ───────────────────────────────────────────────────────────────

@router.post("/api/quiz-result")
async def save_quiz_result(request: Request, db: AsyncSession = Depends(get_db)):
    data        = await request.json()
    mat_uuid    = data.get("material_uuid")
    tid_raw     = data.get("telegram_id") or get_tid(request)
    score       = int(data.get("score", 0))
    total       = int(data.get("total", 0))
    duration    = int(data.get("duration_seconds", 0))
    answers     = data.get("answers", [])

    material = (await db.execute(
        select(Material).where(Material.uuid == mat_uuid)
    )).scalar_one_or_none()
    if not material:
        return JSONResponse({"error": "material not found"}, status_code=404)

    xp_result          = {}
    missions_completed = []

    user = await _resolve_user(db, tid_raw)
    if user:
        pct = round(score / total * 100) if total else 0
        try:
            db.add(QuizResult(user_id=user.id, material_id=material.id,
                              score=score, total=total, duration_seconds=duration))
            db.add(ActivityLog(user_id=user.id, material_id=material.id,
                               action="quiz_complete",
                               detail=f"{score}/{total} ({pct}%)"))
            await record_quiz_complete(db, user.id, score, total)
            xp_result = await grant_xp(db, user.id, "quiz_complete")
            correct_count = sum(1 for a in answers if a.get("correct"))
            if correct_count:
                bonus = await grant_xp(db, user.id, "quiz_correct", correct_count)
                xp_result["xp_gained"] = (xp_result.get("xp_gained") or 0) + (bonus.get("xp_gained") or 0)
                if bonus.get("leveled_up"):
                    xp_result["leveled_up"] = True
                    xp_result["new_level"]  = bonus.get("new_level")
            missions_completed = await update_mission_progress(db, user.id, "quiz", 1)
        except Exception as e:
            print(f"[quiz_result] gamification error: {e}")
            await db.rollback()

    # Update per-question accuracy
    for ans in answers:
        q = (await db.execute(
            select(QuizQuestion).where(QuizQuestion.id == ans.get("question_id"))
        )).scalar_one_or_none()
        if q:
            if ans.get("correct"):
                q.times_correct = (q.times_correct or 0) + 1
            else:
                q.times_wrong   = (q.times_wrong   or 0) + 1

    await db.commit()
    return {
        "ok":                True,
        "percent":           round(score / total * 100) if total else 0,
        "xp":                xp_result,
        "missions_completed": missions_completed,
    }


# ── Material management ───────────────────────────────────────────────────────

@router.post("/api/material/rename")
async def rename_material(request: Request, db: AsyncSession = Depends(get_db)):
    data = await request.json()
    mat  = (await db.execute(
        select(Material).where(Material.uuid == data.get("uuid"))
    )).scalar_one_or_none()
    if not mat:
        return JSONResponse({"error": "not found"}, status_code=404)
    mat.title = data.get("title", "").strip() or mat.title
    mat.updated_at = datetime.utcnow()
    await db.commit()
    return {"ok": True}


@router.post("/api/material/notes")
async def save_notes(request: Request, db: AsyncSession = Depends(get_db)):
    data = await request.json()
    mat  = (await db.execute(
        select(Material).where(Material.uuid == data.get("uuid"))
    )).scalar_one_or_none()
    if not mat:
        return JSONResponse({"error": "not found"}, status_code=404)
    mat.notes = data.get("notes", "")
    mat.updated_at = datetime.utcnow()
    await db.commit()
    return {"ok": True}


@router.post("/api/material/favorite")
async def toggle_favorite(request: Request, db: AsyncSession = Depends(get_db)):
    data = await request.json()
    mat  = (await db.execute(
        select(Material).where(Material.uuid == data.get("uuid"))
    )).scalar_one_or_none()
    if not mat:
        return JSONResponse({"error": "not found"}, status_code=404)
    mat.is_favorite = not mat.is_favorite
    await db.commit()
    return {"ok": True, "is_favorite": mat.is_favorite}


@router.post("/api/material/tags")
async def save_tags(request: Request, db: AsyncSession = Depends(get_db)):
    data = await request.json()
    mat  = (await db.execute(
        select(Material).where(Material.uuid == data.get("uuid"))
    )).scalar_one_or_none()
    if not mat:
        return JSONResponse({"error": "not found"}, status_code=404)
    mat.tags = data.get("tags", "")
    mat.updated_at = datetime.utcnow()
    await db.commit()
    return {"ok": True}


@router.delete("/api/material/{mat_uuid}")
async def delete_material(mat_uuid: str, db: AsyncSession = Depends(get_db)):
    mat = (await db.execute(
        select(Material).where(Material.uuid == mat_uuid)
    )).scalar_one_or_none()
    if not mat:
        return JSONResponse({"error": "not found"}, status_code=404)
    await db.delete(mat)
    await db.commit()
    return {"ok": True}
