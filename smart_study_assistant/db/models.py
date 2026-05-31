"""
Database models v6 — analytics, streaks, multilingual, group flashcards, badges.
Single source of truth. Every table defined exactly once.
"""
from sqlalchemy import Column, Integer, String, Float, DateTime, ForeignKey, Text, Boolean, Date
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import DeclarativeBase, relationship
from datetime import datetime, date
import os

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite+aiosqlite:///./study_assistant.db")
if DATABASE_URL.startswith("sqlite:///") and "aiosqlite" not in DATABASE_URL:
    DATABASE_URL = DATABASE_URL.replace("sqlite:///", "sqlite+aiosqlite:///")

engine = create_async_engine(DATABASE_URL, echo=False)


class Base(DeclarativeBase):
    pass


# ─────────────────────────────────────────────────────────────────────────────
# USER
# ─────────────────────────────────────────────────────────────────────────────

class User(Base):
    __tablename__ = "users"
    id                  = Column(Integer, primary_key=True)
    telegram_id         = Column(String, unique=True, index=True, nullable=False)
    username            = Column(String, nullable=True)
    created_at          = Column(DateTime, default=datetime.utcnow)
    dark_mode           = Column(Boolean, default=False)
    total_study_seconds = Column(Integer, default=0)
    interface_lang      = Column(String, default="uk")   # ui language preference
    current_streak      = Column(Integer, default=0)
    longest_streak      = Column(Integer, default=0)
    last_active_date    = Column(Date, nullable=True)

    materials        = relationship("Material",           back_populates="user", cascade="all, delete-orphan")
    groups           = relationship("MaterialGroup",      back_populates="user", cascade="all, delete-orphan")
    activity_logs    = relationship("ActivityLog",        back_populates="user", cascade="all, delete-orphan")
    study_sessions   = relationship("StudySession",       back_populates="user", cascade="all, delete-orphan")
    user_flashcards  = relationship("UserFlashcard",      back_populates="user", cascade="all, delete-orphan")
    fc_collections   = relationship("FlashcardCollection",back_populates="user", cascade="all, delete-orphan")
    daily_activities = relationship("UserActivity",       back_populates="user", cascade="all, delete-orphan")
    goals            = relationship("UserGoals",          back_populates="user", uselist=False, cascade="all, delete-orphan")
    badges           = relationship("UserBadge",          back_populates="user", cascade="all, delete-orphan")


# ─────────────────────────────────────────────────────────────────────────────
# GROUPS
# ─────────────────────────────────────────────────────────────────────────────

class MaterialGroup(Base):
    __tablename__ = "material_groups"
    id          = Column(Integer, primary_key=True)
    user_id     = Column(Integer, ForeignKey("users.id"))
    title       = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    created_at  = Column(DateTime, default=datetime.utcnow)
    updated_at  = Column(DateTime, default=datetime.utcnow)

    user             = relationship("User", back_populates="groups")
    materials        = relationship("Material", back_populates="group")
    group_flashcards = relationship("GroupFlashcard", back_populates="group", cascade="all, delete-orphan")


class GroupFlashcard(Base):
    """Flashcards generated/attached at the group level."""
    __tablename__ = "group_flashcards"
    id          = Column(Integer, primary_key=True)
    group_id    = Column(Integer, ForeignKey("material_groups.id"))
    front_text  = Column(Text, nullable=False)
    back_text   = Column(Text, nullable=False)
    created_at  = Column(DateTime, default=datetime.utcnow)
    lang        = Column(String, default="uk")

    group = relationship("MaterialGroup", back_populates="group_flashcards")


# ─────────────────────────────────────────────────────────────────────────────
# MATERIAL
# ─────────────────────────────────────────────────────────────────────────────

class Material(Base):
    __tablename__ = "materials"
    id                  = Column(Integer, primary_key=True)
    uuid                = Column(String, unique=True, index=True, nullable=False)
    user_id             = Column(Integer, ForeignKey("users.id"))
    group_id            = Column(Integer, ForeignKey("material_groups.id"), nullable=True)
    title               = Column(String, nullable=False)
    original_text       = Column(Text, nullable=False)
    summary             = Column(Text, nullable=True)
    created_at          = Column(DateTime, default=datetime.utcnow)
    updated_at          = Column(DateTime, default=datetime.utcnow)
    last_opened_at      = Column(DateTime, nullable=True)
    tags                = Column(String, nullable=True)
    is_favorite         = Column(Boolean, default=False)
    notes               = Column(Text, nullable=True)
    total_study_seconds = Column(Integer, default=0)
    language_code       = Column(String, default="uk")   # detected/assigned language

    user           = relationship("User",          back_populates="materials")
    group          = relationship("MaterialGroup", back_populates="materials")
    flashcards     = relationship("Flashcard",     back_populates="material", cascade="all, delete-orphan")
    quiz_questions = relationship("QuizQuestion",  back_populates="material", cascade="all, delete-orphan")
    quiz_results   = relationship("QuizResult",    back_populates="material", cascade="all, delete-orphan")
    study_sessions = relationship("StudySession",  back_populates="material", cascade="all, delete-orphan")


# ─────────────────────────────────────────────────────────────────────────────
# FLASHCARDS
# ─────────────────────────────────────────────────────────────────────────────

class Flashcard(Base):
    __tablename__ = "flashcards"
    id             = Column(Integer, primary_key=True)
    material_id    = Column(Integer, ForeignKey("materials.id"))
    front          = Column(Text, nullable=False)
    back           = Column(Text, nullable=False)
    easiness       = Column(Float, default=2.5)
    interval       = Column(Integer, default=1)
    repetitions    = Column(Integer, default=0)
    next_review    = Column(DateTime, default=datetime.utcnow)
    times_reviewed = Column(Integer, default=0)
    last_reviewed  = Column(DateTime, nullable=True)
    language_code  = Column(String, default="uk")

    material     = relationship("Material", back_populates="flashcards")
    translations = relationship("FlashcardTranslation", back_populates="flashcard", cascade="all, delete-orphan")


class FlashcardTranslation(Base):
    """Auto-generated translation of a flashcard into another language."""
    __tablename__ = "flashcard_translations"
    id                  = Column(Integer, primary_key=True)
    original_flashcard_id = Column(Integer, ForeignKey("flashcards.id"))
    language_code       = Column(String, nullable=False)
    translated_front    = Column(Text, nullable=False)
    translated_back     = Column(Text, nullable=False)
    created_at          = Column(DateTime, default=datetime.utcnow)

    flashcard = relationship("Flashcard", back_populates="translations")


# ─────────────────────────────────────────────────────────────────────────────
# QUIZ
# ─────────────────────────────────────────────────────────────────────────────

class QuizQuestion(Base):
    __tablename__ = "quiz_questions"
    id             = Column(Integer, primary_key=True)
    material_id    = Column(Integer, ForeignKey("materials.id"), nullable=True)
    group_id       = Column(Integer, ForeignKey("material_groups.id"), nullable=True)
    question       = Column(Text, nullable=False)
    correct_answer = Column(Text, nullable=False)
    wrong_answers  = Column(Text, nullable=False)
    explanation    = Column(Text, nullable=True)
    times_correct  = Column(Integer, default=0)
    times_wrong    = Column(Integer, default=0)
    language_code  = Column(String, default="uk")
    topic_tag      = Column(String, nullable=True)   # for weak-topic detection

    material = relationship("Material", back_populates="quiz_questions")


class QuizResult(Base):
    __tablename__ = "quiz_results"
    id               = Column(Integer, primary_key=True)
    user_id          = Column(Integer, ForeignKey("users.id"))
    material_id      = Column(Integer, ForeignKey("materials.id"), nullable=True)
    group_id         = Column(Integer, ForeignKey("material_groups.id"), nullable=True)
    score            = Column(Integer, nullable=False)
    total            = Column(Integer, nullable=False)
    taken_at         = Column(DateTime, default=datetime.utcnow)
    duration_seconds = Column(Integer, default=0)
    language_code    = Column(String, default="uk")

    material = relationship("Material", back_populates="quiz_results")


# ─────────────────────────────────────────────────────────────────────────────
# PERSONAL FLASHCARD LIBRARY
# ─────────────────────────────────────────────────────────────────────────────

class FlashcardCollection(Base):
    __tablename__ = "flashcard_collections"
    id          = Column(Integer, primary_key=True)
    user_id     = Column(Integer, ForeignKey("users.id"))
    title       = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    created_at  = Column(DateTime, default=datetime.utcnow)

    user       = relationship("User", back_populates="fc_collections")
    flashcards = relationship("UserFlashcard", back_populates="collection", cascade="all, delete-orphan")


class UserFlashcard(Base):
    __tablename__ = "user_flashcards"
    id                  = Column(Integer, primary_key=True)
    user_id             = Column(Integer, ForeignKey("users.id"))
    collection_id       = Column(Integer, ForeignKey("flashcard_collections.id"), nullable=True)
    source_flashcard_id = Column(Integer, ForeignKey("flashcards.id"), nullable=True)
    material_id         = Column(Integer, ForeignKey("materials.id"), nullable=True)
    group_id            = Column(Integer, ForeignKey("material_groups.id"), nullable=True)
    front_text          = Column(Text, nullable=False)
    back_text           = Column(Text, nullable=False)
    created_at          = Column(DateTime, default=datetime.utcnow)
    updated_at          = Column(DateTime, default=datetime.utcnow)

    user       = relationship("User", back_populates="user_flashcards")
    collection = relationship("FlashcardCollection", back_populates="flashcards")


# ─────────────────────────────────────────────────────────────────────────────
# ANALYTICS & ACTIVITY
# ─────────────────────────────────────────────────────────────────────────────

class UserActivity(Base):
    """One row per user per day — aggregated activity."""
    __tablename__ = "user_activity"
    id                 = Column(Integer, primary_key=True)
    user_id            = Column(Integer, ForeignKey("users.id"))
    date               = Column(Date, nullable=False, index=True)
    cards_reviewed     = Column(Integer, default=0)
    quizzes_completed  = Column(Integer, default=0)
    materials_opened   = Column(Integer, default=0)
    study_minutes      = Column(Integer, default=0)
    streak_value       = Column(Integer, default=0)

    user = relationship("User", back_populates="daily_activities")


class UserGoals(Base):
    """Daily learning targets set by user."""
    __tablename__ = "user_goals"
    id             = Column(Integer, primary_key=True)
    user_id        = Column(Integer, ForeignKey("users.id"), unique=True)
    cards_per_day  = Column(Integer, default=20)
    quizzes_per_day= Column(Integer, default=5)
    minutes_per_day= Column(Integer, default=20)
    updated_at     = Column(DateTime, default=datetime.utcnow)

    user = relationship("User", back_populates="goals")


class UserBadge(Base):
    """Achievements earned by user."""
    __tablename__ = "user_badges"
    id          = Column(Integer, primary_key=True)
    user_id     = Column(Integer, ForeignKey("users.id"))
    badge_key   = Column(String, nullable=False)   # e.g. "streak_7", "cards_100"
    title       = Column(String, nullable=False)
    description = Column(String, nullable=True)
    icon        = Column(String, default="🏆")
    achieved_at = Column(DateTime, default=datetime.utcnow)

    user = relationship("User", back_populates="badges")


# ─────────────────────────────────────────────────────────────────────────────
# SESSIONS & LOGS
# ─────────────────────────────────────────────────────────────────────────────

class ActivityLog(Base):
    __tablename__ = "activity_logs"
    id          = Column(Integer, primary_key=True)
    user_id     = Column(Integer, ForeignKey("users.id"))
    material_id = Column(Integer, ForeignKey("materials.id"), nullable=True)
    action      = Column(String, nullable=False)
    detail      = Column(String, nullable=True)
    created_at  = Column(DateTime, default=datetime.utcnow)

    user = relationship("User", back_populates="activity_logs")


class StudySession(Base):
    __tablename__ = "study_sessions"
    id               = Column(Integer, primary_key=True)
    user_id          = Column(Integer, ForeignKey("users.id"))
    material_id      = Column(Integer, ForeignKey("materials.id"))
    started_at       = Column(DateTime, default=datetime.utcnow)
    ended_at         = Column(DateTime, nullable=True)
    duration_seconds = Column(Integer, default=0)

    user     = relationship("User", back_populates="study_sessions")
    material = relationship("Material", back_populates="study_sessions")


# ─────────────────────────────────────────────────────────────────────────────
# SETTINGS
# ─────────────────────────────────────────────────────────────────────────────

class GenerationSettings(Base):
    __tablename__ = "generation_settings"
    id              = Column(Integer, primary_key=True)
    user_id         = Column(Integer, ForeignKey("users.id"), unique=True)
    flashcard_count = Column(Integer, default=8)
    quiz_count      = Column(Integer, default=5)
    difficulty      = Column(String, default="medium")
    target_language = Column(String, default="uk")
    updated_at      = Column(DateTime, default=datetime.utcnow)


class SelectedContent(Base):
    __tablename__ = "selected_content"
    id             = Column(Integer, primary_key=True)
    user_id        = Column(Integer, ForeignKey("users.id"))
    material_id    = Column(Integer, ForeignKey("materials.id"), nullable=True)
    selected_text  = Column(Text, nullable=False)
    generated_type = Column(String, nullable=False)
    generated_data = Column(Text, nullable=False)
    created_at     = Column(DateTime, default=datetime.utcnow)


async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def get_session() -> AsyncSession:
    from sqlalchemy.ext.asyncio import async_sessionmaker
    async_session = async_sessionmaker(engine, expire_on_commit=False)
    async with async_session() as session:
        yield session


# ─────────────────────────────────────────────────────────────────────────────
# GAMIFICATION
# ─────────────────────────────────────────────────────────────────────────────

class UserGamification(Base):
    """XP, level, and progression data per user."""
    __tablename__ = "user_gamification"
    id              = Column(Integer, primary_key=True)
    user_id         = Column(Integer, ForeignKey("users.id"), unique=True)
    level           = Column(Integer, default=1)
    current_xp      = Column(Integer, default=0)
    xp_to_next_level= Column(Integer, default=100)
    total_xp        = Column(Integer, default=0)
    updated_at      = Column(DateTime, default=datetime.utcnow)


class DailyMission(Base):
    """Daily and weekly missions assigned to users."""
    __tablename__ = "daily_missions"
    id          = Column(Integer, primary_key=True)
    user_id     = Column(Integer, ForeignKey("users.id"))
    date        = Column(Date, nullable=False)
    title       = Column(String, nullable=False)
    description = Column(String, nullable=True)
    mission_type= Column(String, nullable=False)   # cards/quiz/minutes/streak
    target      = Column(Integer, nullable=False)   # e.g. 20 cards
    progress    = Column(Integer, default=0)
    xp_reward   = Column(Integer, default=30)
    completed   = Column(Boolean, default=False)
    completed_at= Column(DateTime, nullable=True)


class UserAvatar(Base):
    """Avatar style and unlocked cosmetic items."""
    __tablename__ = "user_avatars"
    id              = Column(Integer, primary_key=True)
    user_id         = Column(Integer, ForeignKey("users.id"), unique=True)
    avatar_type     = Column(Integer, default=1)    # 1-5 tiers
    color_scheme    = Column(String, default="indigo")
    unlocked_items  = Column(Text, default="[]")    # JSON list of item keys
    updated_at      = Column(DateTime, default=datetime.utcnow)


class UserOnboarding(Base):
    """Tracks whether user has completed the tutorial."""
    __tablename__ = "user_onboarding"
    id                  = Column(Integer, primary_key=True)
    user_id             = Column(Integer, ForeignKey("users.id"), unique=True)
    tutorial_completed  = Column(Boolean, default=False)
    current_step        = Column(Integer, default=0)
    completed_at        = Column(DateTime, nullable=True)


class AssistantChat(Base):
    """AI assistant conversation history."""
    __tablename__ = "assistant_chats"
    id          = Column(Integer, primary_key=True)
    user_id     = Column(Integer, ForeignKey("users.id"))
    message     = Column(Text, nullable=False)
    response    = Column(Text, nullable=False)
    created_at  = Column(DateTime, default=datetime.utcnow)
