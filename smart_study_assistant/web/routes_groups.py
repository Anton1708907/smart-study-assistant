"""
Groups & Personal Flashcard Library — all new routes.
Imported and included in main app.py.
"""
import json
import random
from datetime import datetime
from fastapi import APIRouter, Request, Depends, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy import select, func, desc

from db.models import (engine, User, Material, MaterialGroup, Flashcard,
                       QuizQuestion, QuizResult, UserFlashcard,
                       FlashcardCollection, ActivityLog)
from core.services.auth import verify_token, create_token
from core.ai_service import generate_flashcards, generate_quiz, detect_content_type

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
        raise HTTPException(401, "Unauthorized")
    user = (await db.execute(select(User).where(User.telegram_id == tid))).scalar_one_or_none()
    if not user:
        raise HTTPException(401, "User not found")
    return user


# ══════════════════════════════════════════════════════════════════════════════
# GROUPS PAGES
# ══════════════════════════════════════════════════════════════════════════════

@router.get("/groups", response_class=HTMLResponse)
async def groups_page(request: Request, db: AsyncSession = Depends(get_db), token: str = None):
    tid = verify_token(token) if token else get_tid(request)
    if not tid:
        return HTMLResponse(_auth_error(), status_code=401)
    user = (await db.execute(select(User).where(User.telegram_id == tid))).scalar_one_or_none()
    if not user:
        return HTMLResponse(_auth_error(), status_code=401)

    groups = (await db.execute(
        select(MaterialGroup).where(MaterialGroup.user_id == user.id)
        .order_by(desc(MaterialGroup.updated_at))
    )).scalars().all()

    # Enrich with counts
    group_data = []
    for g in groups:
        mats = (await db.execute(
            select(func.count(Material.id)).where(Material.group_id == g.id)
        )).scalar() or 0
        fcs = (await db.execute(
            select(func.count(Flashcard.id))
            .join(Material, Flashcard.material_id == Material.id)
            .where(Material.group_id == g.id)
        )).scalar() or 0
        qqs = (await db.execute(
            select(func.count(QuizQuestion.id))
            .where(QuizQuestion.group_id == g.id)
        )).scalar() or 0
        group_data.append({"group": g, "mat_count": mats, "fc_count": fcs, "qq_count": qqs})

    # Ungrouped materials
    ungrouped = (await db.execute(
        select(Material).where(Material.user_id == user.id, Material.group_id == None)
        .order_by(desc(Material.created_at))
    )).scalars().all()

    new_token = create_token(tid)
    resp = templates.TemplateResponse("groups.html", {
        "request": request, "user": user,
        "group_data": group_data, "ungrouped": ungrouped,
        "token": new_token,
    })
    resp.set_cookie("auth_token", new_token, max_age=30*86400, httponly=True, samesite="lax")
    return resp


@router.get("/groups/{group_id}", response_class=HTMLResponse)
async def group_detail(request: Request, group_id: int,
                       db: AsyncSession = Depends(get_db), token: str = None):
    tid = verify_token(token) if token else get_tid(request)
    if not tid:
        return HTMLResponse(_auth_error(), status_code=401)
    user = (await db.execute(select(User).where(User.telegram_id == tid))).scalar_one_or_none()
    if not user:
        return HTMLResponse(_auth_error(), status_code=401)

    group = (await db.execute(
        select(MaterialGroup).where(MaterialGroup.id == group_id, MaterialGroup.user_id == user.id)
    )).scalar_one_or_none()
    if not group:
        raise HTTPException(404, "Group not found")

    materials = (await db.execute(
        select(Material).where(Material.group_id == group_id)
        .order_by(desc(Material.created_at))
    )).scalars().all()

    # Group-level quiz questions
    group_quiz = (await db.execute(
        select(QuizQuestion).where(QuizQuestion.group_id == group_id)
    )).scalars().all()

    quiz_data = []
    for q in group_quiz:
        wrong = json.loads(q.wrong_answers)
        opts = wrong + [q.correct_answer]
        random.shuffle(opts)
        quiz_data.append({"id": q.id, "question": q.question,
                          "options": opts, "correct": q.correct_answer,
                          "explanation": q.explanation or ""})

    new_token = create_token(tid)
    resp = templates.TemplateResponse("group_detail.html", {
        "request": request, "user": user, "group": group,
        "materials": materials, "quiz_data": json.dumps(quiz_data, ensure_ascii=False),
        "has_group_quiz": len(group_quiz) > 0,
        "group_quiz_count": len(group_quiz),
        "token": new_token,
    })
    resp.set_cookie("auth_token", new_token, max_age=30*86400, httponly=True, samesite="lax")
    return resp


# ══════════════════════════════════════════════════════════════════════════════
# MY FLASHCARDS PAGE
# ══════════════════════════════════════════════════════════════════════════════

@router.get("/my-flashcards", response_class=HTMLResponse)
async def my_flashcards_page(request: Request, db: AsyncSession = Depends(get_db), token: str = None):
    tid = verify_token(token) if token else get_tid(request)
    if not tid:
        return HTMLResponse(_auth_error(), status_code=401)
    user = (await db.execute(select(User).where(User.telegram_id == tid))).scalar_one_or_none()
    if not user:
        return HTMLResponse(_auth_error(), status_code=401)

    collections = (await db.execute(
        select(FlashcardCollection).where(FlashcardCollection.user_id == user.id)
        .order_by(FlashcardCollection.title)
    )).scalars().all()

    # All personal flashcards
    all_cards = (await db.execute(
        select(UserFlashcard).where(UserFlashcard.user_id == user.id)
        .order_by(desc(UserFlashcard.created_at))
    )).scalars().all()

    coll_data = []
    for c in collections:
        cards = [fc for fc in all_cards if fc.collection_id == c.id]
        coll_data.append({"collection": c, "cards": cards, "count": len(cards)})

    uncollected = [fc for fc in all_cards if fc.collection_id is None]
    new_token = create_token(tid)
    resp = templates.TemplateResponse("my_flashcards.html", {
        "request": request, "user": user,
        "coll_data": coll_data, "uncollected": uncollected,
        "total": len(all_cards), "token": new_token,
    })
    resp.set_cookie("auth_token", new_token, max_age=30*86400, httponly=True, samesite="lax")
    return resp


# ══════════════════════════════════════════════════════════════════════════════
# GROUP API
# ══════════════════════════════════════════════════════════════════════════════

@router.post("/api/groups")
async def create_group(request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    data = await request.json()
    g = MaterialGroup(user_id=user.id,
                      title=data.get("title","Нова група").strip(),
                      description=data.get("description",""))
    db.add(g)
    await db.commit()
    await db.refresh(g)
    return {"ok": True, "id": g.id, "title": g.title}


@router.put("/api/groups/{group_id}")
async def update_group(group_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    data = await request.json()
    g = (await db.execute(
        select(MaterialGroup).where(MaterialGroup.id == group_id, MaterialGroup.user_id == user.id)
    )).scalar_one_or_none()
    if not g:
        raise HTTPException(404)
    if "title" in data:
        g.title = data["title"].strip()
    if "description" in data:
        g.description = data["description"]
    g.updated_at = datetime.utcnow()
    await db.commit()
    return {"ok": True}


@router.delete("/api/groups/{group_id}")
async def delete_group(group_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    g = (await db.execute(
        select(MaterialGroup).where(MaterialGroup.id == group_id, MaterialGroup.user_id == user.id)
    )).scalar_one_or_none()
    if not g:
        raise HTTPException(404)
    # Ungroup materials instead of deleting them
    mats = (await db.execute(select(Material).where(Material.group_id == group_id))).scalars().all()
    for m in mats:
        m.group_id = None
    await db.delete(g)
    await db.commit()
    return {"ok": True}


@router.post("/api/groups/{group_id}/assign")
async def assign_material(group_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    data = await request.json()
    mat_uuid = data.get("material_uuid")
    mat = (await db.execute(
        select(Material).where(Material.uuid == mat_uuid, Material.user_id == user.id)
    )).scalar_one_or_none()
    if not mat:
        raise HTTPException(404)
    mat.group_id = group_id if group_id != 0 else None
    await db.commit()
    return {"ok": True}


@router.post("/api/groups/{group_id}/generate-quiz")
async def generate_group_quiz(group_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    data = await request.json()
    count      = int(data.get("count", 10))
    difficulty = data.get("difficulty", "medium")

    mats = (await db.execute(
        select(Material).where(Material.group_id == group_id)
    )).scalars().all()
    if not mats:
        return JSONResponse({"error": "No materials in group"}, status_code=400)

    # Merge content (summaries preferred, fallback to original)
    combined = "\n\n".join(m.summary or m.original_text[:3000] for m in mats)[:12000]

    # Delete old group questions
    old = (await db.execute(
        select(QuizQuestion).where(QuizQuestion.group_id == group_id)
    )).scalars().all()
    for q in old:
        await db.delete(q)
    await db.flush()

    questions = generate_quiz(combined, count=count, difficulty=difficulty)
    for q in questions:
        db.add(QuizQuestion(
            group_id=group_id,
            question=q.get("question",""),
            correct_answer=q.get("correct",""),
            wrong_answers=json.dumps(q.get("wrong",[]), ensure_ascii=False),
        ))
    await db.commit()
    return {"ok": True, "count": len(questions)}


@router.post("/api/groups/{group_id}/generate-flashcards")
async def generate_group_flashcards(group_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    data = await request.json()
    count      = int(data.get("count", 10))
    difficulty = data.get("difficulty", "medium")

    mats = (await db.execute(
        select(Material).where(Material.group_id == group_id)
    )).scalars().all()
    if not mats:
        return JSONResponse({"error": "No materials in group"}, status_code=400)

    combined = "\n\n".join(m.summary or m.original_text[:2000] for m in mats)[:10000]
    mode = detect_content_type(combined)
    cards = generate_flashcards(combined, count=count, difficulty=difficulty, mode=mode)

    result = []
    for c in cards:
        result.append({"front": c.get("front",""), "back": c.get("back","")})

    return {"ok": True, "cards": result, "count": len(result)}


# ══════════════════════════════════════════════════════════════════════════════
# PERSONAL FLASHCARD API
# ══════════════════════════════════════════════════════════════════════════════

@router.post("/api/my-flashcards")
async def create_user_flashcard(request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    data = await request.json()
    fc = UserFlashcard(
        user_id=user.id,
        front_text=data.get("front","").strip(),
        back_text=data.get("back","").strip(),
        collection_id=data.get("collection_id"),
        source_flashcard_id=data.get("source_id"),
        material_id=data.get("material_id"),
        group_id=data.get("group_id"),
    )
    db.add(fc)
    await db.commit()
    await db.refresh(fc)
    return {"ok": True, "id": fc.id}


@router.post("/api/my-flashcards/bulk")
async def bulk_add_flashcards(request: Request, db: AsyncSession = Depends(get_db)):
    """Add multiple generated flashcards to personal library at once."""
    user = await require_user(request, db)
    data = await request.json()
    cards   = data.get("cards", [])      # [{front, back, source_id?}]
    coll_id = data.get("collection_id")

    added = 0
    for c in cards:
        # Skip if already copied (check source_id)
        src_id = c.get("source_id")
        if src_id:
            exists = (await db.execute(
                select(UserFlashcard).where(
                    UserFlashcard.user_id == user.id,
                    UserFlashcard.source_flashcard_id == src_id
                )
            )).scalar_one_or_none()
            if exists:
                continue
        db.add(UserFlashcard(
            user_id=user.id,
            front_text=c.get("front",""),
            back_text=c.get("back",""),
            collection_id=coll_id,
            source_flashcard_id=src_id,
        ))
        added += 1
    await db.commit()
    return {"ok": True, "added": added}


@router.put("/api/my-flashcards/{fc_id}")
async def update_user_flashcard(fc_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    data = await request.json()
    fc = (await db.execute(
        select(UserFlashcard).where(UserFlashcard.id == fc_id, UserFlashcard.user_id == user.id)
    )).scalar_one_or_none()
    if not fc:
        raise HTTPException(404)
    if "front" in data: fc.front_text = data["front"]
    if "back"  in data: fc.back_text  = data["back"]
    if "collection_id" in data: fc.collection_id = data["collection_id"]
    fc.updated_at = datetime.utcnow()
    await db.commit()
    return {"ok": True}


@router.delete("/api/my-flashcards/{fc_id}")
async def delete_user_flashcard(fc_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    fc = (await db.execute(
        select(UserFlashcard).where(UserFlashcard.id == fc_id, UserFlashcard.user_id == user.id)
    )).scalar_one_or_none()
    if not fc:
        raise HTTPException(404)
    await db.delete(fc)
    await db.commit()
    return {"ok": True}


# ── Collections API ───────────────────────────────────────────────────────────

@router.post("/api/collections")
async def create_collection(request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    data = await request.json()
    c = FlashcardCollection(user_id=user.id,
                             title=data.get("title","Нова колекція").strip(),
                             description=data.get("description",""))
    db.add(c)
    await db.commit()
    await db.refresh(c)
    return {"ok": True, "id": c.id, "title": c.title}


@router.put("/api/collections/{coll_id}")
async def update_collection(coll_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    data = await request.json()
    c = (await db.execute(
        select(FlashcardCollection).where(FlashcardCollection.id == coll_id,
                                          FlashcardCollection.user_id == user.id)
    )).scalar_one_or_none()
    if not c:
        raise HTTPException(404)
    if "title" in data: c.title = data["title"]
    if "description" in data: c.description = data["description"]
    await db.commit()
    return {"ok": True}


@router.delete("/api/collections/{coll_id}")
async def delete_collection(coll_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    c = (await db.execute(
        select(FlashcardCollection).where(FlashcardCollection.id == coll_id,
                                          FlashcardCollection.user_id == user.id)
    )).scalar_one_or_none()
    if not c:
        raise HTTPException(404)
    # Move cards to uncollected
    cards = (await db.execute(
        select(UserFlashcard).where(UserFlashcard.collection_id == coll_id)
    )).scalars().all()
    for fc in cards:
        fc.collection_id = None
    await db.delete(c)
    await db.commit()
    return {"ok": True}


@router.get("/api/collections")
async def list_collections(request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    colls = (await db.execute(
        select(FlashcardCollection).where(FlashcardCollection.user_id == user.id)
        .order_by(FlashcardCollection.title)
    )).scalars().all()
    return [{"id": c.id, "title": c.title} for c in colls]


def _auth_error():
    return """<html><head><script src="https://cdn.tailwindcss.com"></script></head>
<body class="bg-gray-50 flex items-center justify-center min-h-screen">
<div class="text-center p-8 bg-white rounded-2xl shadow max-w-sm">
  <div class="text-5xl mb-4">🔐</div>
  <h2 class="text-xl font-bold text-gray-800 mb-2">Потрібна авторизація</h2>
  <p class="text-gray-500 text-sm">Напиши /dashboard у Telegram-боті.</p>
</div></body></html>"""
