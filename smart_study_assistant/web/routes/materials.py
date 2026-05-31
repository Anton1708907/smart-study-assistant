"""
Material routes — view, notes, rename, delete, favorites, tags.
GET  /m/{uuid}
POST /api/material/rename
POST /api/material/notes
POST /api/material/favorite
POST /api/material/tags
DELETE /api/material/{uuid}
POST /api/session-end
POST /api/flashcard-review
POST /api/quiz-result
"""
import json
import random
from datetime import datetime
from fastapi import APIRouter, Request, Depends, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc

from db.models import (User, Material, Flashcard, QuizQuestion,
                       QuizResult, StudySession, ActivityLog)
from core.services.auth import verify_token, create_token
from core.services.utils import sm2_update
from core.services.analytics import (record_quiz_complete, record_card_review,
                                      record_material_open)
from .deps import get_db, get_tid, auth_error_html

router = APIRouter()
templates = Jinja2Templates(directory="web/templates")


@router.get("/m/{mat_uuid}", response_class=HTMLResponse)
async def material_page(request: Request, mat_uuid: str,
                        db: AsyncSession = Depends(get_db), token: str = None):
    material = (await db.execute(
        select(Material).where(Material.uuid == mat_uuid)
    )).scalar_one_or_none()
    if not material:
        raise HTTPException(404, "Матеріал не знайдено")

    tid = verify_token(token) if token else get_tid(request)
    user, session_id = None, None

    if tid:
        user = (await db.execute(
            select(User).where(User.telegram_id == tid)
        )).scalar_one_or_none()

    material.last_opened_at = datetime.utcnow()

    if user:
        db.add(ActivityLog(user_id=user.id, material_id=material.id,
                           action="open_material", detail=material.title))
        sess = StudySession(user_id=user.id, material_id=material.id)
        db.add(sess)
        await db.flush()
        session_id = sess.id

    await db.commit()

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
        quiz_data.append({
            "id": q.id, "question": q.question,
            "options": opts, "correct": q.correct_answer,
        })

    past_results = (await db.execute(
        select(QuizResult)
        .where(QuizResult.material_id == material.id,
               QuizResult.user_id == (user.id if user else -1))
        .order_by(desc(QuizResult.taken_at)).limit(5)
    )).scalars().all()

    new_token = create_token(tid) if tid else ""
    resp = templates.TemplateResponse("material.html", {
        "request": request, "material": material,
        "flashcards": flashcards,
        "quiz_data": json.dumps(quiz_data, ensure_ascii=False),
        "total_cards": len(flashcards),
        "total_questions": len(questions),
        "token": new_token,
        "telegram_id": tid or "",
        "session_id": session_id or "",
        "past_results": past_results,
        "tags": (material.tags or "").split(",") if material.tags else [],
    })
    if new_token:
        resp.set_cookie("auth_token", new_token, max_age=30*86400, httponly=True, samesite="lax")
    return resp


# ── Session tracking ──────────────────────────────────────────────────────────

@router.post("/api/session-end")
async def session_end(request: Request, db: AsyncSession = Depends(get_db)):
    data     = await request.json()
    sess_id  = data.get("session_id")
    duration = data.get("duration_seconds", 0)
    if not sess_id:
        return {"ok": False}
    sess = (await db.execute(
        select(StudySession).where(StudySession.id == sess_id)
    )).scalar_one_or_none()
    if sess:
        sess.ended_at         = datetime.utcnow()
        sess.duration_seconds = duration
        user = (await db.execute(
            select(User).where(User.id == sess.user_id)
        )).scalar_one_or_none()
        if user:
            user.total_study_seconds = (user.total_study_seconds or 0) + duration
        mat = (await db.execute(
            select(Material).where(Material.id == sess.material_id)
        )).scalar_one_or_none()
        if mat:
            mat.total_study_seconds = (mat.total_study_seconds or 0) + duration
        await record_material_open(db, sess.user_id, duration)
    return {"ok": True}


# ── Flashcard review ──────────────────────────────────────────────────────────

@router.post("/api/flashcard-review")
async def flashcard_review(request: Request, db: AsyncSession = Depends(get_db)):
    data    = await request.json()
    card_id = data.get("card_id")
    quality = data.get("quality", 3)
    tid     = data.get("telegram_id")

    card = (await db.execute(
        select(Flashcard).where(Flashcard.id == card_id)
    )).scalar_one_or_none()
    if not card:
        return JSONResponse({"error": "not found"}, status_code=404)

    new_ease, new_interval, new_reps, next_review = sm2_update(
        card.easiness, card.interval, card.repetitions, quality
    )
    card.easiness      = new_ease
    card.interval      = new_interval
    card.repetitions   = new_reps
    card.next_review   = next_review
    card.times_reviewed = (card.times_reviewed or 0) + 1
    card.last_reviewed  = datetime.utcnow()

    if tid:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(tid))
        )).scalar_one_or_none()
        if user:
            await record_card_review(db, user.id)

    await db.commit()
    return {"ok": True, "next_review_days": new_interval}


# ── Quiz result ───────────────────────────────────────────────────────────────

@router.post("/api/quiz-result")
async def save_quiz_result(request: Request, db: AsyncSession = Depends(get_db)):
    data        = await request.json()
    mat_uuid    = data.get("material_uuid")
    telegram_id = data.get("telegram_id")
    score       = data.get("score", 0)
    total       = data.get("total", 0)
    duration    = data.get("duration_seconds", 0)
    answers     = data.get("answers", [])

    material = (await db.execute(
        select(Material).where(Material.uuid == mat_uuid)
    )).scalar_one_or_none()
    if not material:
        return JSONResponse({"error": "not found"}, status_code=404)

    user = None
    if telegram_id:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()

    if user:
        db.add(QuizResult(user_id=user.id, material_id=material.id,
                          score=score, total=total, duration_seconds=duration))
        pct = round(score / total * 100) if total else 0
        db.add(ActivityLog(user_id=user.id, material_id=material.id,
                           action="quiz_complete",
                           detail=f"Score: {score}/{total} ({pct}%)"))
        await record_quiz_complete(db, user.id, score, total)

    for ans in answers:
        q = (await db.execute(
            select(QuizQuestion).where(QuizQuestion.id == ans.get("question_id"))
        )).scalar_one_or_none()
        if q:
            if ans.get("correct"):
                q.times_correct = (q.times_correct or 0) + 1
            else:
                q.times_wrong = (q.times_wrong or 0) + 1

    await db.commit()
    return {"ok": True, "percent": round(score / total * 100) if total else 0}


# ── Material management ───────────────────────────────────────────────────────

@router.post("/api/material/rename")
async def rename_material(request: Request, db: AsyncSession = Depends(get_db)):
    data      = await request.json()
    mat_uuid  = data.get("uuid")
    new_title = data.get("title", "").strip()
    if not new_title:
        return JSONResponse({"error": "empty title"}, status_code=400)
    mat = (await db.execute(
        select(Material).where(Material.uuid == mat_uuid)
    )).scalar_one_or_none()
    if not mat:
        return JSONResponse({"error": "not found"}, status_code=404)
    mat.title      = new_title
    mat.updated_at = datetime.utcnow()
    await db.commit()
    return {"ok": True}


@router.post("/api/material/notes")
async def save_notes(request: Request, db: AsyncSession = Depends(get_db)):
    data     = await request.json()
    mat_uuid = data.get("uuid")
    notes    = data.get("notes", "")
    mat = (await db.execute(
        select(Material).where(Material.uuid == mat_uuid)
    )).scalar_one_or_none()
    if not mat:
        return JSONResponse({"error": "not found"}, status_code=404)
    mat.notes      = notes
    mat.updated_at = datetime.utcnow()
    await db.commit()
    return {"ok": True}


@router.post("/api/material/favorite")
async def toggle_favorite(request: Request, db: AsyncSession = Depends(get_db)):
    data     = await request.json()
    mat_uuid = data.get("uuid")
    mat = (await db.execute(
        select(Material).where(Material.uuid == mat_uuid)
    )).scalar_one_or_none()
    if not mat:
        return JSONResponse({"error": "not found"}, status_code=404)
    mat.is_favorite = not mat.is_favorite
    await db.commit()
    return {"ok": True, "is_favorite": mat.is_favorite}


@router.post("/api/material/tags")
async def save_tags(request: Request, db: AsyncSession = Depends(get_db)):
    data     = await request.json()
    mat_uuid = data.get("uuid")
    tags     = data.get("tags", "")
    mat = (await db.execute(
        select(Material).where(Material.uuid == mat_uuid)
    )).scalar_one_or_none()
    if not mat:
        return JSONResponse({"error": "not found"}, status_code=404)
    mat.tags       = tags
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
