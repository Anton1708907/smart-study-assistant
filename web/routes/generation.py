"""
AI generation routes — summaries, flashcards, quizzes, from-selection.
POST /api/generate/summary
POST /api/generate/flashcards
POST /api/generate/quiz
POST /api/generate/from-selection
GET  /api/settings/generation
POST /api/settings/generation
GET  /api/material/{uuid}/score
POST /api/search
"""
import json
from datetime import datetime
from fastapi import APIRouter, Request, Depends, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from db.models import (User, Material, Flashcard, QuizQuestion,
                       GenerationSettings, SelectedContent)
from core.services.ai_service import (summarize_text, generate_flashcards,
                                       generate_quiz, generate_from_selection,
                                       detect_content_type, score_material)
from .deps import get_db, get_tid, require_user

router = APIRouter()


# ── Generation settings ───────────────────────────────────────────────────────

@router.get("/api/settings/generation")
async def get_gen_settings(request: Request, db: AsyncSession = Depends(get_db)):
    tid = get_tid(request)
    default = {"flashcard_count": 8, "quiz_count": 5, "difficulty": "medium"}
    if not tid:
        return default
    user = (await db.execute(
        select(User).where(User.telegram_id == tid)
    )).scalar_one_or_none()
    if not user:
        return default
    s = (await db.execute(
        select(GenerationSettings).where(GenerationSettings.user_id == user.id)
    )).scalar_one_or_none()
    if not s:
        return default
    return {"flashcard_count": s.flashcard_count,
            "quiz_count": s.quiz_count,
            "difficulty": s.difficulty}


@router.post("/api/settings/generation")
async def save_gen_settings(request: Request, db: AsyncSession = Depends(get_db)):
    data = await request.json()
    user = await require_user(request, db)
    s = (await db.execute(
        select(GenerationSettings).where(GenerationSettings.user_id == user.id)
    )).scalar_one_or_none()
    if not s:
        s = GenerationSettings(user_id=user.id)
        db.add(s)
    s.flashcard_count = int(data.get("flashcard_count", 8))
    s.quiz_count      = int(data.get("quiz_count", 5))
    s.difficulty      = data.get("difficulty", "medium")
    s.updated_at      = datetime.utcnow()
    await db.commit()
    return {"ok": True}


# ── Regenerate content ────────────────────────────────────────────────────────

@router.post("/api/generate/flashcards")
async def regenerate_flashcards(request: Request, db: AsyncSession = Depends(get_db)):
    data       = await request.json()
    mat_uuid   = data.get("material_uuid")
    count      = int(data.get("count", 8))
    difficulty = data.get("difficulty", "medium")

    mat = (await db.execute(
        select(Material).where(Material.uuid == mat_uuid)
    )).scalar_one_or_none()
    if not mat:
        return JSONResponse({"error": "not found"}, status_code=404)

    old = (await db.execute(
        select(Flashcard).where(Flashcard.material_id == mat.id)
    )).scalars().all()
    for c in old:
        await db.delete(c)
    await db.flush()

    mode  = detect_content_type(mat.original_text)
    cards = generate_flashcards(mat.original_text, count=count,
                                difficulty=difficulty, mode=mode)
    for card in cards:
        db.add(Flashcard(material_id=mat.id,
                         front=card.get("front", ""),
                         back=card.get("back", "")))
    await db.commit()
    return {"ok": True, "count": len(cards)}


@router.post("/api/generate/quiz")
async def regenerate_quiz(request: Request, db: AsyncSession = Depends(get_db)):
    data       = await request.json()
    mat_uuid   = data.get("material_uuid")
    count      = int(data.get("count", 5))
    difficulty = data.get("difficulty", "medium")

    mat = (await db.execute(
        select(Material).where(Material.uuid == mat_uuid)
    )).scalar_one_or_none()
    if not mat:
        return JSONResponse({"error": "not found"}, status_code=404)

    old = (await db.execute(
        select(QuizQuestion).where(QuizQuestion.material_id == mat.id)
    )).scalars().all()
    for q in old:
        await db.delete(q)
    await db.flush()

    questions = generate_quiz(mat.original_text, count=count, difficulty=difficulty)
    for q in questions:
        db.add(QuizQuestion(
            material_id=mat.id,
            question=q.get("question", ""),
            correct_answer=q.get("correct", ""),
            wrong_answers=json.dumps(q.get("wrong", []), ensure_ascii=False),
        ))
    await db.commit()
    return {"ok": True, "count": len(questions)}


@router.post("/api/generate/summary")
async def regenerate_summary(request: Request, db: AsyncSession = Depends(get_db)):
    data     = await request.json()
    mat_uuid = data.get("material_uuid")
    mat = (await db.execute(
        select(Material).where(Material.uuid == mat_uuid)
    )).scalar_one_or_none()
    if not mat:
        return JSONResponse({"error": "not found"}, status_code=404)
    mode    = detect_content_type(mat.original_text)
    summary = summarize_text(mat.original_text, mat.title, mode=mode)
    mat.summary = summary
    await db.commit()
    return {"ok": True, "summary": summary}


# ── Generate from selection ───────────────────────────────────────────────────

@router.post("/api/generate/from-selection")
async def from_selection(request: Request, db: AsyncSession = Depends(get_db)):
    data          = await request.json()
    selected_text = data.get("selected_text", "").strip()
    gen_type      = data.get("type", "flashcard")
    mat_uuid      = data.get("material_uuid")
    tid           = data.get("telegram_id") or get_tid(request)

    if not selected_text:
        return JSONResponse({"error": "empty selection"}, status_code=400)

    result = generate_from_selection(selected_text, gen_type)

    if tid:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(tid))
        )).scalar_one_or_none()
        if user:
            mat = None
            if mat_uuid:
                mat = (await db.execute(
                    select(Material).where(Material.uuid == mat_uuid)
                )).scalar_one_or_none()
            db.add(SelectedContent(
                user_id=user.id,
                material_id=mat.id if mat else None,
                selected_text=selected_text,
                generated_type=gen_type,
                generated_data=json.dumps(result, ensure_ascii=False),
            ))
            if gen_type == "flashcard" and mat:
                db.add(Flashcard(material_id=mat.id,
                                 front=result.get("front", selected_text),
                                 back=result.get("back", "")))
            elif gen_type == "quiz" and mat:
                db.add(QuizQuestion(
                    material_id=mat.id,
                    question=result.get("question", ""),
                    correct_answer=result.get("correct", ""),
                    wrong_answers=json.dumps(result.get("wrong", []), ensure_ascii=False),
                ))
            await db.commit()

    return {"ok": True, "result": result, "type": gen_type}


# ── Material score ────────────────────────────────────────────────────────────

@router.get("/api/material/{mat_uuid}/score")
async def material_score(mat_uuid: str, db: AsyncSession = Depends(get_db)):
    mat = (await db.execute(
        select(Material).where(Material.uuid == mat_uuid)
    )).scalar_one_or_none()
    if not mat:
        return JSONResponse({"error": "not found"}, status_code=404)
    return {"score": score_material(mat.original_text),
            "mode":  detect_content_type(mat.original_text)}


# ── Global search ─────────────────────────────────────────────────────────────

@router.get("/api/search")
async def search(request: Request, q: str = "", db: AsyncSession = Depends(get_db)):
    tid = get_tid(request)
    if not tid or not q.strip():
        return {"results": []}
    user = (await db.execute(
        select(User).where(User.telegram_id == tid)
    )).scalar_one_or_none()
    if not user:
        return {"results": []}
    q_lower = f"%{q.lower()}%"
    materials = (await db.execute(
        select(Material)
        .where(Material.user_id == user.id, Material.title.ilike(q_lower))
        .limit(5)
    )).scalars().all()
    flashcards = (await db.execute(
        select(Flashcard, Material.title, Material.uuid)
        .join(Material).where(Material.user_id == user.id,
                               Flashcard.front.ilike(q_lower))
        .limit(5)
    )).all()
    results = [{"type": "material", "title": m.title, "uuid": m.uuid}
               for m in materials]
    results += [{"type": "flashcard", "title": fc.front, "uuid": mat_uuid,
                 "context": mat_title}
                for fc, mat_title, mat_uuid in flashcards]
    return {"results": results}
