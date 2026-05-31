"""
User preferences and personal flashcard library routes.
POST /api/user/darkmode
GET  /api/my-flashcards
POST /api/my-flashcards
POST /api/my-flashcards/bulk
PUT  /api/my-flashcards/{id}
DELETE /api/my-flashcards/{id}
GET  /api/collections
POST /api/collections
PUT  /api/collections/{id}
DELETE /api/collections/{id}
GET  /my-flashcards  (page)
"""
from datetime import datetime
from fastapi import APIRouter, Request, Depends, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc

from db.models import (User, UserFlashcard, FlashcardCollection)
from core.services.auth import verify_token, create_token
from .deps import get_db, get_tid, require_user, auth_error_html

router = APIRouter()
templates = Jinja2Templates(directory="web/templates")


# ── Page ──────────────────────────────────────────────────────────────────────

@router.get("/my-flashcards", response_class=HTMLResponse)
async def my_flashcards_page(request: Request, db: AsyncSession = Depends(get_db), token: str = None):
    tid = verify_token(token) if token else get_tid(request)
    if not tid:
        return HTMLResponse(auth_error_html(), status_code=401)
    user = (await db.execute(
        select(User).where(User.telegram_id == tid)
    )).scalar_one_or_none()
    if not user:
        return HTMLResponse(auth_error_html(), status_code=401)

    collections = (await db.execute(
        select(FlashcardCollection).where(FlashcardCollection.user_id == user.id)
        .order_by(FlashcardCollection.title)
    )).scalars().all()

    all_cards = (await db.execute(
        select(UserFlashcard).where(UserFlashcard.user_id == user.id)
        .order_by(desc(UserFlashcard.created_at))
    )).scalars().all()

    coll_data = [{"collection": c,
                  "cards": [fc for fc in all_cards if fc.collection_id == c.id],
                  "count": sum(1 for fc in all_cards if fc.collection_id == c.id)}
                 for c in collections]
    uncollected = [fc for fc in all_cards if fc.collection_id is None]
    new_token = create_token(tid)
    resp = templates.TemplateResponse("my_flashcards.html", {
        "request": request, "user": user,
        "coll_data": coll_data, "uncollected": uncollected,
        "total": len(all_cards), "token": new_token,
    })
    resp.set_cookie("auth_token", new_token, max_age=30*86400, httponly=True, samesite="lax")
    return resp


# ── Preferences ───────────────────────────────────────────────────────────────

@router.post("/api/user/darkmode")
async def toggle_darkmode(request: Request, db: AsyncSession = Depends(get_db)):
    data = await request.json()
    tid  = get_tid(request)
    if not tid:
        return {"ok": False}
    user = (await db.execute(
        select(User).where(User.telegram_id == tid)
    )).scalar_one_or_none()
    if user:
        user.dark_mode = data.get("dark", False)
        await db.commit()
    return {"ok": True}


# ── Personal flashcards API ───────────────────────────────────────────────────

@router.post("/api/my-flashcards")
async def create_flashcard(request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    data = await request.json()
    fc = UserFlashcard(
        user_id=user.id,
        front_text=data.get("front", "").strip(),
        back_text=data.get("back", "").strip(),
        collection_id=data.get("collection_id") or None,
        source_flashcard_id=data.get("source_id") or None,
    )
    db.add(fc)
    await db.commit()
    await db.refresh(fc)
    return {"ok": True, "id": fc.id}


@router.post("/api/my-flashcards/bulk")
async def bulk_add(request: Request, db: AsyncSession = Depends(get_db)):
    user    = await require_user(request, db)
    data    = await request.json()
    cards   = data.get("cards", [])
    coll_id = data.get("collection_id") or None
    added   = 0
    for c in cards:
        src_id = c.get("source_id")
        if src_id:
            exists = (await db.execute(
                select(UserFlashcard)
                .where(UserFlashcard.user_id == user.id,
                       UserFlashcard.source_flashcard_id == src_id)
            )).scalar_one_or_none()
            if exists:
                continue
        db.add(UserFlashcard(user_id=user.id,
                             front_text=c.get("front", ""),
                             back_text=c.get("back", ""),
                             collection_id=coll_id,
                             source_flashcard_id=src_id))
        added += 1
    await db.commit()
    return {"ok": True, "added": added}


@router.put("/api/my-flashcards/{fc_id}")
async def update_flashcard(fc_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    data = await request.json()
    fc = (await db.execute(
        select(UserFlashcard)
        .where(UserFlashcard.id == fc_id, UserFlashcard.user_id == user.id)
    )).scalar_one_or_none()
    if not fc:
        raise HTTPException(404)
    if "front" in data: fc.front_text   = data["front"]
    if "back"  in data: fc.back_text    = data["back"]
    if "collection_id" in data: fc.collection_id = data["collection_id"]
    fc.updated_at = datetime.utcnow()
    await db.commit()
    return {"ok": True}


@router.delete("/api/my-flashcards/{fc_id}")
async def delete_flashcard(fc_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    fc = (await db.execute(
        select(UserFlashcard)
        .where(UserFlashcard.id == fc_id, UserFlashcard.user_id == user.id)
    )).scalar_one_or_none()
    if not fc:
        raise HTTPException(404)
    await db.delete(fc)
    await db.commit()
    return {"ok": True}


# ── Collections API ───────────────────────────────────────────────────────────

@router.get("/api/collections")
async def list_collections(request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    colls = (await db.execute(
        select(FlashcardCollection)
        .where(FlashcardCollection.user_id == user.id)
        .order_by(FlashcardCollection.title)
    )).scalars().all()
    return [{"id": c.id, "title": c.title} for c in colls]


@router.post("/api/collections")
async def create_collection(request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    data = await request.json()
    c = FlashcardCollection(user_id=user.id,
                             title=data.get("title", "Нова колекція").strip(),
                             description=data.get("description", ""))
    db.add(c)
    await db.commit()
    await db.refresh(c)
    return {"ok": True, "id": c.id, "title": c.title}


@router.put("/api/collections/{coll_id}")
async def update_collection(coll_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    data = await request.json()
    c = (await db.execute(
        select(FlashcardCollection)
        .where(FlashcardCollection.id == coll_id, FlashcardCollection.user_id == user.id)
    )).scalar_one_or_none()
    if not c:
        raise HTTPException(404)
    if "title" in data: c.title = data["title"]
    await db.commit()
    return {"ok": True}


@router.delete("/api/collections/{coll_id}")
async def delete_collection(coll_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    user = await require_user(request, db)
    c = (await db.execute(
        select(FlashcardCollection)
        .where(FlashcardCollection.id == coll_id, FlashcardCollection.user_id == user.id)
    )).scalar_one_or_none()
    if not c:
        raise HTTPException(404)
    cards = (await db.execute(
        select(UserFlashcard).where(UserFlashcard.collection_id == coll_id)
    )).scalars().all()
    for fc in cards:
        fc.collection_id = None
    await db.delete(c)
    await db.commit()
    return {"ok": True}
