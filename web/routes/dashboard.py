"""
Dashboard routes — main user workspace.
GET /dashboard
"""
import json
from datetime import datetime, timedelta, date
from fastapi import APIRouter, Request, Depends
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, desc

from db.models import (User, Material, Flashcard, QuizResult,
                       ActivityLog, UserActivity)
from core.services.auth import verify_token, create_token
from .deps import get_db, get_tid, auth_error_html

router = APIRouter()
templates = Jinja2Templates(directory="web/templates")


@router.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request, db: AsyncSession = Depends(get_db), token: str = None):
    tid = verify_token(token) if token else get_tid(request)
    if not tid:
        return HTMLResponse(auth_error_html(), status_code=401)

    user = (await db.execute(
        select(User).where(User.telegram_id == tid)
    )).scalar_one_or_none()
    if not user:
        return HTMLResponse(auth_error_html(), status_code=401)

    materials = (await db.execute(
        select(Material).where(Material.user_id == user.id)
        .order_by(desc(Material.last_opened_at.is_(None)),
                  desc(Material.last_opened_at),
                  desc(Material.created_at))
    )).scalars().all()

    fc_count = (await db.execute(
        select(func.count(Flashcard.id))
        .join(Material, Flashcard.material_id == Material.id)
        .where(Material.user_id == user.id)
    )).scalar() or 0

    quiz_results_raw = (await db.execute(
        select(QuizResult, Material.title, Material.uuid)
        .join(Material, QuizResult.material_id == Material.id)
        .where(QuizResult.user_id == user.id)
        .order_by(desc(QuizResult.taken_at))
        .limit(30)
    )).all()

    quiz_stats = [{
        "title": title, "uuid": muuid,
        "score": r.score, "total": r.total,
        "percent": round(r.score / r.total * 100),
        "date": r.taken_at.strftime("%d.%m.%Y"),
        "time": r.taken_at.strftime("%H:%M"),
    } for r, title, muuid in quiz_results_raw]

    avg_score = round(sum(s["percent"] for s in quiz_stats) / len(quiz_stats)) if quiz_stats else 0

    logs = (await db.execute(
        select(ActivityLog).where(ActivityLog.user_id == user.id)
        .order_by(desc(ActivityLog.created_at)).limit(20)
    )).scalars().all()

    seven_days = []
    for i in range(6, -1, -1):
        d = datetime.utcnow() - timedelta(days=i)
        count = sum(1 for l in logs if l.created_at.date() == d.date())
        seven_days.append({"label": d.strftime("%d.%m"), "count": count})

    total_minutes = (user.total_study_seconds or 0) // 60
    new_token = create_token(tid)

    resp = templates.TemplateResponse("dashboard.html", {
        "request": request, "user": user,
        "materials": materials,
        "fc_count": fc_count,
        "quiz_count": len(quiz_stats),
        "quiz_stats": quiz_stats[:10],
        "avg_score": avg_score,
        "logs": logs,
        "seven_days": json.dumps(seven_days),
        "total_minutes": total_minutes,
        "token": new_token,
    })
    resp.set_cookie("auth_token", new_token, max_age=30*86400, httponly=True, samesite="lax")
    return resp
