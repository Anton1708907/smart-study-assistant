"""
Gamification service — XP, levels, missions, avatar tier.
RULE: all functions use flush() only. Caller does the single commit().
Exception: get_gamification and get_today_missions are standalone reads → they commit.
"""
from datetime import datetime, date, timedelta
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from db.models import (UserGamification, DailyMission, UserAvatar)

# ── XP table ──────────────────────────────────────────────────────────────────
XP = {
    "card_review":     5,
    "quiz_correct":   10,
    "quiz_complete":  30,
    "study_material": 15,
    "mission_complete":30,
}

def xp_for_level(level: int) -> int:
    return max(100, int(100 * (level ** 1.5)))

def get_avatar_tier(level: int) -> int:
    if level >= 20: return 5
    if level >= 10: return 4
    if level >=  5: return 3
    if level >=  2: return 2
    return 1


# ── Internal helpers ──────────────────────────────────────────────────────────

async def _get_or_create_gamification(db: AsyncSession, user_id: int) -> UserGamification:
    g = (await db.execute(
        select(UserGamification).where(UserGamification.user_id == user_id)
    )).scalar_one_or_none()
    if not g:
        g = UserGamification(user_id=user_id,
                             level=1, current_xp=0, total_xp=0,
                             xp_to_next_level=xp_for_level(1))
        db.add(g)
        await db.flush()
    return g


async def _update_avatar_tier(db: AsyncSession, user_id: int, level: int):
    tier = get_avatar_tier(level)
    av = (await db.execute(
        select(UserAvatar).where(UserAvatar.user_id == user_id)
    )).scalar_one_or_none()
    if not av:
        av = UserAvatar(user_id=user_id, avatar_type=1)
        db.add(av)
    if (av.avatar_type or 1) < tier:
        av.avatar_type = tier
        av.updated_at  = datetime.utcnow()


# ── grant_xp ─────────────────────────────────────────────────────────────────

async def grant_xp(db: AsyncSession, user_id: int,
                   action: str, multiplier: int = 1) -> dict:
    """
    Award XP. Uses flush() — caller must commit().
    Returns: {xp_gained, leveled_up, new_level, current_xp, xp_to_next, total_xp}
    """
    amount = XP.get(action, 0) * max(1, multiplier)
    if amount == 0:
        return {"xp_gained": 0, "leveled_up": False, "new_level": 1}

    try:
        g = await _get_or_create_gamification(db, user_id)
        g.current_xp = (g.current_xp or 0) + amount
        g.total_xp   = (g.total_xp   or 0) + amount
        leveled_up   = False
        old_level    = g.level or 1

        while g.current_xp >= (g.xp_to_next_level or 100):
            g.current_xp     -= (g.xp_to_next_level or 100)
            g.level           = (g.level or 1) + 1
            g.xp_to_next_level = xp_for_level(g.level)
            leveled_up = True
            await _update_avatar_tier(db, user_id, g.level)

        g.updated_at = datetime.utcnow()
        await db.flush()
        return {
            "xp_gained":  amount,
            "leveled_up": leveled_up,
            "new_level":  g.level,
            "old_level":  old_level,
            "current_xp": g.current_xp,
            "xp_to_next": g.xp_to_next_level,
            "total_xp":   g.total_xp,
        }
    except Exception as e:
        # Never crash the whole request because of gamification
        print(f"[grant_xp] error: {e}")
        return {"xp_gained": amount, "leveled_up": False, "new_level": 1}


# ── get_gamification (standalone read) ────────────────────────────────────────

async def get_gamification(db: AsyncSession, user_id: int) -> dict:
    g = await _get_or_create_gamification(db, user_id)
    await db.commit()
    level        = g.level or 1
    current_xp   = g.current_xp or 0
    xp_to_next   = g.xp_to_next_level or xp_for_level(level)
    return {
        "level":       level,
        "current_xp":  current_xp,
        "xp_to_next":  xp_to_next,
        "total_xp":    g.total_xp or 0,
        "xp_percent":  min(99, round(current_xp / xp_to_next * 100)) if xp_to_next else 0,
        "avatar_tier": get_avatar_tier(level),
    }


# ── Daily Missions ────────────────────────────────────────────────────────────

MISSION_TEMPLATES = [
    {"title": "Огляд карток",     "type": "cards",    "target": 20, "xp": 40, "desc": "Переглянь 20 флеш-карток"},
    {"title": "Пройди тест",      "type": "quiz",     "target": 1,  "xp": 50, "desc": "Пройди хоча б 1 тест"},
    {"title": "Час навчання",     "type": "minutes",  "target": 15, "xp": 35, "desc": "Навчайся 15 хвилин"},
    {"title": "Відкрий матеріал", "type": "material", "target": 2,  "xp": 25, "desc": "Відкрий 2 матеріали"},
    {"title": "Серія тестів",     "type": "quiz",     "target": 3,  "xp": 60, "desc": "Пройди 3 тести"},
    {"title": "Марафон карток",   "type": "cards",    "target": 50, "xp": 80, "desc": "Переглянь 50 карток"},
]


async def ensure_daily_missions(db: AsyncSession, user_id: int):
    """Create exactly 3 missions for today if missing. Uses flush — caller commits."""
    today = date.today()
    existing = (await db.execute(
        select(DailyMission).where(DailyMission.user_id == user_id,
                                   DailyMission.date == today)
    )).scalars().all()
    if len(existing) >= 3:
        return

    import random
    # Pick 3 different types: always include cards + quiz + one random other
    must_have = [t for t in MISSION_TEMPLATES if t["type"] in ("cards", "quiz")]
    others    = [t for t in MISSION_TEMPLATES if t["type"] not in ("cards", "quiz")]
    chosen    = random.sample(must_have, min(2, len(must_have)))
    chosen   += random.sample(others,   min(3 - len(chosen), len(others)))
    random.shuffle(chosen)

    # Only add missing ones
    existing_types = {m.mission_type for m in existing}
    for t in chosen:
        if len(existing) + len([x for x in chosen if x == t]) > 3:
            break
        db.add(DailyMission(
            user_id      = user_id,
            date         = today,
            title        = t["title"],
            description  = t["desc"],
            mission_type = t["type"],
            target       = t["target"],
            xp_reward    = t["xp"],
            progress     = 0,
            completed    = False,
        ))
    await db.flush()


async def update_mission_progress(db: AsyncSession, user_id: int,
                                   mission_type: str, amount: int = 1) -> list[dict]:
    """
    Increment progress for matching missions today.
    Also ensures missions exist.
    Uses flush — caller must commit().
    Returns list of newly completed missions: [{title, xp}]
    """
    try:
        # Make sure missions exist for today
        await ensure_daily_missions(db, user_id)

        today = date.today()
        missions = (await db.execute(
            select(DailyMission)
            .where(DailyMission.user_id == user_id,
                   DailyMission.date    == today,
                   DailyMission.mission_type == mission_type,
                   DailyMission.completed == False)
        )).scalars().all()

        completed = []
        for m in missions:
            m.progress = min((m.progress or 0) + amount, m.target)
            if m.progress >= m.target:
                m.completed    = True
                m.completed_at = datetime.utcnow()
                completed.append({"title": m.title, "xp": m.xp_reward})
                # Grant mission XP bonus
                g = await _get_or_create_gamification(db, user_id)
                g.current_xp = (g.current_xp or 0) + m.xp_reward
                g.total_xp   = (g.total_xp   or 0) + m.xp_reward
                while g.current_xp >= (g.xp_to_next_level or 100):
                    g.current_xp      -= (g.xp_to_next_level or 100)
                    g.level            = (g.level or 1) + 1
                    g.xp_to_next_level = xp_for_level(g.level)
                g.updated_at = datetime.utcnow()

        await db.flush()
        return completed
    except Exception as e:
        print(f"[update_mission_progress] error: {e}")
        return []


async def get_today_missions(db: AsyncSession, user_id: int) -> list[dict]:
    """Standalone read — commits its own transaction."""
    await ensure_daily_missions(db, user_id)
    await db.commit()  # commit the missions creation if needed

    today = date.today()
    missions = (await db.execute(
        select(DailyMission)
        .where(DailyMission.user_id == user_id, DailyMission.date == today)
        .order_by(DailyMission.id)
    )).scalars().all()

    return [{
        "id":        m.id,
        "title":     m.title,
        "desc":      m.description or "",
        "type":      m.mission_type,
        "target":    m.target,
        "progress":  m.progress or 0,
        "xp":        m.xp_reward,
        "completed": m.completed,
        "percent":   min(100, round((m.progress or 0) / m.target * 100)) if m.target else 0,
    } for m in missions]


# ── Motivation ────────────────────────────────────────────────────────────────

def get_motivation_message(streak: int, cards_today: int, goal_cards: int) -> str:
    remaining = max(0, goal_cards - cards_today)
    if remaining == 0:       return "Ціль досягнута! Ти молодець!"
    if remaining <= 5:       return f"Ще {remaining} карток — ти майже там!"
    if streak >= 7:          return f"Неймовірно! {streak} днів без перерви!"
    if streak >= 3:          return f"Гарна серія — {streak} дні поспіль!"
    if cards_today == 0:     return "Починаємо! Перша картка — найважча."
    return "Так тримати! Продовжуй навчатись."
