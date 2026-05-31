"""
Analytics helpers — streak tracking, activity aggregation, badge awarding,
weak-topic detection. All functions are async-safe and called from routes.
"""
from datetime import datetime, date, timedelta
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, desc
from db.models import (User, UserActivity, UserBadge, QuizQuestion,
                       QuizResult, Flashcard, Material, UserGoals)


BADGES = {
    "first_quiz":   ("🧠", "Перший тест",        "Пройшов перший тест"),
    "cards_10":     ("📇", "10 карток",          "Переглянуто 10 карток"),
    "cards_100":    ("📚", "100 карток",         "Переглянуто 100 карток"),
    "cards_500":    ("🎓", "500 карток",         "Переглянуто 500 карток"),
    "streak_3":     ("🔥", "3 дні поспіль",      "Навчався 3 дні підряд"),
    "streak_7":     ("🔥", "7 днів поспіль",     "Навчався 7 днів підряд"),
    "streak_30":    ("🏆", "30 днів поспіль",    "Навчався 30 днів підряд"),
    "materials_5":  ("📄", "5 матеріалів",       "Завантажено 5 матеріалів"),
    "perfect_quiz": ("⭐", "100% тест",          "Ідеальний результат тесту"),
    "speed_learner":("⚡", "Швидкий учень",      "Переглянуто 20 карток за 5 хв"),
}


async def get_or_create_today_activity(db: AsyncSession, user_id: int) -> UserActivity:
    today = date.today()
    act = (await db.execute(
        select(UserActivity).where(UserActivity.user_id == user_id,
                                   UserActivity.date == today)
    )).scalar_one_or_none()
    if not act:
        act = UserActivity(user_id=user_id, date=today)
        db.add(act)
        await db.flush()
    return act


async def record_card_review(db: AsyncSession, user_id: int, count: int = 1):
    act = await get_or_create_today_activity(db, user_id)
    act.cards_reviewed = (act.cards_reviewed or 0) + count
    await update_streak(db, user_id)
    await check_badges(db, user_id, "card")
    await db.flush()  # caller commits


async def record_quiz_complete(db: AsyncSession, user_id: int, score: int, total: int):
    act = await get_or_create_today_activity(db, user_id)
    act.quizzes_completed = (act.quizzes_completed or 0) + 1
    await update_streak(db, user_id)
    if total > 0 and score == total:
        await award_badge(db, user_id, "perfect_quiz")
    await check_badges(db, user_id, "quiz")
    await db.flush()  # caller commits


async def record_material_open(db: AsyncSession, user_id: int, duration_seconds: int = 0):
    act = await get_or_create_today_activity(db, user_id)
    act.materials_opened = (act.materials_opened or 0) + 1
    act.study_minutes    = (act.study_minutes or 0) + (duration_seconds // 60)
    await update_streak(db, user_id)
    await db.flush()  # caller commits


async def update_streak(db: AsyncSession, user_id: int):
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if not user:
        return
    today = date.today()
    last  = user.last_active_date
    if last == today:
        return  # already counted today
    if last == today - timedelta(days=1):
        user.current_streak = (user.current_streak or 0) + 1
    else:
        user.current_streak = 1  # reset
    if (user.current_streak or 0) > (user.longest_streak or 0):
        user.longest_streak = user.current_streak
    user.last_active_date = today
    # Badge checks
    for key, days in [("streak_3", 3), ("streak_7", 7), ("streak_30", 30)]:
        if user.current_streak >= days:
            await award_badge(db, user_id, key)


async def award_badge(db: AsyncSession, user_id: int, key: str):
    if key not in BADGES:
        return
    exists = (await db.execute(
        select(UserBadge).where(UserBadge.user_id == user_id, UserBadge.badge_key == key)
    )).scalar_one_or_none()
    if exists:
        return
    icon, title, desc = BADGES[key]
    db.add(UserBadge(user_id=user_id, badge_key=key, title=title,
                     description=desc, icon=icon))


async def check_badges(db: AsyncSession, user_id: int, event: str):
    if event == "card":
        total = (await db.execute(
            select(func.sum(UserActivity.cards_reviewed))
            .where(UserActivity.user_id == user_id)
        )).scalar() or 0
        for key, threshold in [("cards_10", 10), ("cards_100", 100), ("cards_500", 500)]:
            if total >= threshold:
                await award_badge(db, user_id, key)
    if event == "quiz":
        count = (await db.execute(
            select(func.count(QuizResult.id)).where(QuizResult.user_id == user_id)
        )).scalar() or 0
        if count >= 1:
            await award_badge(db, user_id, "first_quiz")


async def get_weak_topics(db: AsyncSession, user_id: int, limit: int = 5) -> list[dict]:
    """Find quiz questions with lowest accuracy for this user's materials."""
    questions = (await db.execute(
        select(QuizQuestion)
        .join(Material, QuizQuestion.material_id == Material.id)
        .where(Material.user_id == user_id,
               (QuizQuestion.times_correct + QuizQuestion.times_wrong) > 0)
        .order_by(
            (QuizQuestion.times_correct * 1.0 /
             (QuizQuestion.times_correct + QuizQuestion.times_wrong))
        )
        .limit(limit * 3)
    )).scalars().all()

    seen, result = set(), []
    for q in questions:
        total = (q.times_correct or 0) + (q.times_wrong or 0)
        if total == 0:
            continue
        acc = round((q.times_correct or 0) / total * 100)
        tag = q.topic_tag or q.question[:40]
        if tag not in seen:
            seen.add(tag)
            result.append({"topic": tag, "accuracy": acc, "attempts": total})
        if len(result) >= limit:
            break
    return result


async def get_heatmap_data(db: AsyncSession, user_id: int, days: int = 90) -> list[dict]:
    """Return daily activity for heatmap (last N days)."""
    from datetime import date, timedelta
    start = date.today() - timedelta(days=days)
    rows  = (await db.execute(
        select(UserActivity)
        .where(UserActivity.user_id == user_id, UserActivity.date >= start)
        .order_by(UserActivity.date)
    )).scalars().all()

    by_date = {r.date.isoformat(): r for r in rows}
    result  = []
    for i in range(days + 1):
        d   = (start + timedelta(days=i)).isoformat()
        row = by_date.get(d)
        total = 0
        if row:
            total = (row.cards_reviewed or 0) + (row.quizzes_completed or 0) + (row.materials_opened or 0)
        result.append({"date": d, "count": total,
                        "cards": row.cards_reviewed if row else 0,
                        "quizzes": row.quizzes_completed if row else 0,
                        "minutes": row.study_minutes if row else 0})
    return result


async def get_today_progress(db: AsyncSession, user_id: int) -> dict:
    """Return today's activity vs goals."""
    today = date.today()
    act = (await db.execute(
        select(UserActivity).where(UserActivity.user_id == user_id,
                                   UserActivity.date == today)
    )).scalar_one_or_none()
    goals = (await db.execute(
        select(UserGoals).where(UserGoals.user_id == user_id)
    )).scalar_one_or_none()

    return {
        "cards":   act.cards_reviewed    if act else 0,
        "quizzes": act.quizzes_completed if act else 0,
        "minutes": act.study_minutes     if act else 0,
        "goal_cards":   goals.cards_per_day   if goals else 20,
        "goal_quizzes": goals.quizzes_per_day if goals else 5,
        "goal_minutes": goals.minutes_per_day if goals else 20,
    }
