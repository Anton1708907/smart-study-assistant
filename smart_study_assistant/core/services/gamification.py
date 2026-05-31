"""
Gamification service — XP, levels, missions, avatar tier, sound hooks.
All functions are async and called from route handlers.
"""
from datetime import datetime, date, timedelta
import json
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from db.models import (User, UserGamification, DailyMission,
                       UserAvatar, UserBadge, UserActivity)

# ── XP rewards ────────────────────────────────────────────────────────────────
XP = {
    "card_review":      5,
    "quiz_correct":    10,
    "quiz_complete":   30,
    "study_material":  15,
    "daily_goal":      50,
    "streak_bonus":    20,
    "mission_complete":30,
}

# ── Level thresholds ──────────────────────────────────────────────────────────
def xp_for_level(level: int) -> int:
    """XP needed to reach the next level. Scales quadratically."""
    return int(100 * (level ** 1.5))


def get_avatar_tier(level: int) -> int:
    """Map level to avatar tier (1-5)."""
    if level >= 20: return 5
    if level >= 10: return 4
    if level >=  5: return 3
    if level >=  2: return 2
    return 1


# ── Core XP grant ─────────────────────────────────────────────────────────────

async def grant_xp(db: AsyncSession, user_id: int, action: str,
                   multiplier: int = 1) -> dict:
    """
    Award XP for an action. Returns dict with:
      xp_gained, new_level, leveled_up, total_xp, current_xp, xp_to_next
    """
    amount = XP.get(action, 0) * multiplier
    if amount == 0:
        return {"xp_gained": 0, "leveled_up": False}

    g = await _get_or_create_gamification(db, user_id)
    g.current_xp += amount
    g.total_xp   += amount
    leveled_up    = False
    old_level     = g.level

    # Check level-ups (can gain multiple levels)
    while g.current_xp >= g.xp_to_next_level:
        g.current_xp     -= g.xp_to_next_level
        g.level          += 1
        g.xp_to_next_level = xp_for_level(g.level)
        leveled_up = True
        # Unlock avatar tier on level up
        await _update_avatar_tier(db, user_id, g.level)

    g.updated_at = datetime.utcnow()
    await db.commit()
    return {
        "xp_gained":    amount,
        "leveled_up":   leveled_up,
        "new_level":    g.level,
        "old_level":    old_level,
        "current_xp":   g.current_xp,
        "xp_to_next":   g.xp_to_next_level,
        "total_xp":     g.total_xp,
    }


async def _get_or_create_gamification(db: AsyncSession, user_id: int) -> UserGamification:
    g = (await db.execute(
        select(UserGamification).where(UserGamification.user_id == user_id)
    )).scalar_one_or_none()
    if not g:
        g = UserGamification(user_id=user_id, xp_to_next_level=xp_for_level(1))
        db.add(g)
        await db.flush()
    return g


async def _update_avatar_tier(db: AsyncSession, user_id: int, level: int):
    tier = get_avatar_tier(level)
    av = (await db.execute(
        select(UserAvatar).where(UserAvatar.user_id == user_id)
    )).scalar_one_or_none()
    if not av:
        av = UserAvatar(user_id=user_id)
        db.add(av)
    if av.avatar_type < tier:
        av.avatar_type = tier
        av.updated_at  = datetime.utcnow()


async def get_gamification(db: AsyncSession, user_id: int) -> dict:
    g = await _get_or_create_gamification(db, user_id)
    await db.commit()
    return {
        "level":         g.level,
        "current_xp":    g.current_xp,
        "xp_to_next":    g.xp_to_next_level,
        "total_xp":      g.total_xp,
        "xp_percent":    round(g.current_xp / g.xp_to_next_level * 100),
        "avatar_tier":   get_avatar_tier(g.level),
    }


# ── Daily Missions ────────────────────────────────────────────────────────────

MISSION_TEMPLATES = [
    {"title": "Огляд карток",    "type": "cards",   "target": 20, "xp": 40,  "desc": "Переглянь 20 флеш-карток"},
    {"title": "Пройди тест",     "type": "quiz",    "target": 1,  "xp": 50,  "desc": "Пройди хоча б 1 тест"},
    {"title": "Час навчання",    "type": "minutes", "target": 15, "xp": 35,  "desc": "Навчайся 15 хвилин"},
    {"title": "Відкрий матеріал","type": "material","target": 2,  "xp": 25,  "desc": "Відкрий 2 матеріали"},
    {"title": "Серія тестів",    "type": "quiz",    "target": 2,  "xp": 60,  "desc": "Пройди 2 тести поспіль"},
    {"title": "Марафон карток",  "type": "cards",   "target": 50, "xp": 80,  "desc": "Переглянь 50 карток"},
]


async def ensure_daily_missions(db: AsyncSession, user_id: int):
    """Create 3 missions for today if not yet created."""
    today = date.today()
    existing = (await db.execute(
        select(DailyMission).where(DailyMission.user_id == user_id,
                                   DailyMission.date == today)
    )).scalars().all()
    if len(existing) >= 3:
        return

    import random
    templates = random.sample(MISSION_TEMPLATES, 3)
    for t in templates:
        db.add(DailyMission(
            user_id=user_id, date=today,
            title=t["title"], description=t["desc"],
            mission_type=t["type"], target=t["target"],
            xp_reward=t["xp"],
        ))
    await db.commit()


async def update_mission_progress(db: AsyncSession, user_id: int,
                                   mission_type: str, amount: int = 1) -> list[dict]:
    """
    Increment progress for all matching incomplete missions today.
    Returns list of newly completed missions for XP/feedback.
    """
    today = date.today()
    missions = (await db.execute(
        select(DailyMission)
        .where(DailyMission.user_id == user_id,
               DailyMission.date == today,
               DailyMission.mission_type == mission_type,
               DailyMission.completed == False)
    )).scalars().all()

    completed = []
    for m in missions:
        m.progress = min(m.progress + amount, m.target)
        if m.progress >= m.target:
            m.completed    = True
            m.completed_at = datetime.utcnow()
            completed.append({"title": m.title, "xp": m.xp_reward})
            await grant_xp(db, user_id, "mission_complete", m.xp_reward // XP["mission_complete"])

    if missions:
        await db.commit()
    return completed


async def get_today_missions(db: AsyncSession, user_id: int) -> list[dict]:
    await ensure_daily_missions(db, user_id)
    today = date.today()
    missions = (await db.execute(
        select(DailyMission).where(DailyMission.user_id == user_id,
                                   DailyMission.date == today)
        .order_by(DailyMission.id)
    )).scalars().all()
    return [{
        "id":        m.id,
        "title":     m.title,
        "desc":      m.description,
        "type":      m.mission_type,
        "target":    m.target,
        "progress":  m.progress,
        "xp":        m.xp_reward,
        "completed": m.completed,
        "percent":   round(m.progress / m.target * 100) if m.target else 0,
    } for m in missions]


# ── Motivation messages ───────────────────────────────────────────────────────

def get_motivation_message(streak: int, cards_today: int, goal_cards: int) -> str:
    remaining = max(0, goal_cards - cards_today)
    if remaining == 0:
        return "Ціль досягнута! Ти молодець!"
    if remaining <= 5:
        return f"Ще {remaining} карток до цілі — ти майже там!"
    if streak >= 7:
        return f"Неймовірно! {streak} днів без перерви!"
    if streak >= 3:
        return f"Гарна серія — {streak} дні поспіль!"
    if cards_today == 0:
        return "Починаємо! Перша картка — найважча."
    return "Так тримати! Продовжуй навчатись."
