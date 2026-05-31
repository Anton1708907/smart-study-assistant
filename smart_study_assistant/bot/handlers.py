import os
import uuid
import json
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    CallbackQueryHandler, ContextTypes, filters
)
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy import select

from db.models import engine, User, Material, Flashcard, QuizQuestion, QuizResult, GenerationSettings
from core.services.ai_service import summarize_text, generate_flashcards, generate_quiz, detect_content_type, score_material, MODE_VOCAB
from core.services.utils import parse_file, sm2_update
from core.services.auth import create_token

async_session = async_sessionmaker(engine, expire_on_commit=False)


# ── Helpers ───────────────────────────────────────────────────────────────────

def get_web_url():
    return os.getenv("WEB_BASE_URL", "http://localhost:8000")


async def get_or_create_user(telegram_id: str, username: str | None):
    async with async_session() as session:
        result = await session.execute(select(User).where(User.telegram_id == telegram_id))
        user = result.scalar_one_or_none()
        if not user:
            user = User(telegram_id=telegram_id, username=username)
            session.add(user)
            await session.commit()
            await session.refresh(user)
        return user


async def get_last_material(user_id: int):
    async with async_session() as session:
        result = await session.execute(
            select(Material)
            .where(Material.user_id == user_id)
            .order_by(Material.created_at.desc())
        )
        return result.scalar_one_or_none()


# ── Command Handlers ──────────────────────────────────────────────────────────

async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    tg_user = update.effective_user
    await get_or_create_user(str(tg_user.id), tg_user.username)
    token = create_token(str(tg_user.id))
    dashboard_url = f"{get_web_url()}/dashboard?token={token}"
    text = (
        "👋 *Smart Study Assistant*\n\n"
        "Надішли мені файл (PDF, DOCX, TXT) або просто текст — "
        "я зроблю конспект, флеш-карти і тест!\n\n"
        "📚 *Команди:*\n"
        "/summary — конспект останнього матеріалу\n"
        "/my\_materials — всі мої матеріали\n"
        "/dashboard — особистий кабінет\n"
        "/progress — мій прогрес\n"
        "/link — посилання на останній матеріал"
    )
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("🌐 Відкрити мій кабінет", url=dashboard_url)
    ]])
    await update.message.reply_text(text, parse_mode="Markdown", reply_markup=kb)


async def cmd_dashboard(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await get_or_create_user(str(update.effective_user.id), update.effective_user.username)
    token = create_token(str(update.effective_user.id))
    url = f"{get_web_url()}/dashboard?token={token}"
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("🌐 Відкрити кабінет", url=url)]])
    await update.message.reply_text(
        "🔐 Твоє персональне посилання на кабінет:\n_(дійсне 30 днів)_",
        parse_mode="Markdown",
        reply_markup=kb
    )


async def cmd_my_materials(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = await get_or_create_user(str(update.effective_user.id), update.effective_user.username)
    async with async_session() as session:
        result = await session.execute(
            select(Material)
            .where(Material.user_id == user.id)
            .order_by(Material.created_at.desc())
            .limit(10)
        )
        materials = result.scalars().all()

    if not materials:
        await update.message.reply_text("📭 У тебе ще немає матеріалів. Надішли файл або текст!")
        return

    token = create_token(str(update.effective_user.id))
    text = "📚 *Твої матеріали:*\n\n"
    buttons = []
    for m in materials:
        date = m.created_at.strftime("%d.%m")
        text += f"• {m.title} _{date}_\n"
        url = f"{get_web_url()}/m/{m.uuid}?token={token}"
        buttons.append([InlineKeyboardButton(f"📖 {m.title[:35]}", url=url)])

    await update.message.reply_text(text, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(buttons))


async def cmd_summary(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = await get_or_create_user(str(update.effective_user.id), update.effective_user.username)
    material = await get_last_material(user.id)
    if not material:
        await update.message.reply_text("❌ Спочатку надішли файл або текст!")
        return
    token = create_token(str(update.effective_user.id))
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("📇 Флеш-карти", callback_data=f"fc_{material.uuid}"),
        InlineKeyboardButton("📝 Тест", callback_data=f"quiz_{material.uuid}"),
    ], [
        InlineKeyboardButton("🌐 Відкрити на сайті", url=f"{get_web_url()}/m/{material.uuid}?token={token}")
    ]])
    await update.message.reply_text(
        f"📖 *{material.title}*\n\n{material.summary}"[:4000],
        parse_mode="Markdown", reply_markup=kb
    )


async def cmd_link(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = await get_or_create_user(str(update.effective_user.id), update.effective_user.username)
    material = await get_last_material(user.id)
    if not material:
        await update.message.reply_text("❌ Спочатку надішли файл або текст!")
        return
    token = create_token(str(update.effective_user.id))
    url = f"{get_web_url()}/m/{material.uuid}?token={token}"
    await update.message.reply_text(f"🔗 Посилання на матеріал:\n{url}")


async def cmd_progress(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = await get_or_create_user(str(update.effective_user.id), update.effective_user.username)
    async with async_session() as session:
        results = (await session.execute(
            select(QuizResult).where(QuizResult.user_id == user.id)
        )).scalars().all()
    if not results:
        await update.message.reply_text("📊 Ти ще не проходив тести. Надішли матеріал і почни!")
        return
    avg = sum(r.score / r.total * 100 for r in results) / len(results)
    token = create_token(str(update.effective_user.id))
    url = f"{get_web_url()}/dashboard?token={token}"
    await update.message.reply_text(
        f"📊 *Твій прогрес*\n\n"
        f"🧪 Тестів пройдено: {len(results)}\n"
        f"⭐ Середній результат: {avg:.1f}%",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("📈 Детальна статистика", url=url)]])
    )


# ── File / Text Handler ───────────────────────────────────────────────────────

async def handle_document(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = await get_or_create_user(str(update.effective_user.id), update.effective_user.username)
    doc = update.message.document
    if doc.file_size > 10 * 1024 * 1024:
        await update.message.reply_text("❌ Файл занадто великий (макс. 10 МБ)")
        return
    msg = await update.message.reply_text("⏳ Завантажую та обробляю файл...")
    file = await ctx.bot.get_file(doc.file_id)
    file_bytes = await file.download_as_bytearray()
    try:
        text = parse_file(bytes(file_bytes), doc.file_name)
    except ValueError as e:
        await msg.edit_text(f"❌ {e}")
        return
    await _process_text(update, user, text, doc.file_name, msg)


async def handle_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    if text.startswith("/"):
        return
    if len(text) < 100:
        await update.message.reply_text("📝 Текст занадто короткий. Надішли більше змісту!")
        return
    user = await get_or_create_user(str(update.effective_user.id), update.effective_user.username)
    msg = await update.message.reply_text("⏳ Обробляю текст...")
    await _process_text(update, user, text, "Текстовий матеріал", msg)


async def _get_user_settings(user_id: int):
    """Load user generation settings, return defaults if none."""
    async with async_session() as session:
        s = (await session.execute(
            select(GenerationSettings).where(GenerationSettings.user_id == user_id)
        )).scalar_one_or_none()
    if s:
        return s.flashcard_count, s.quiz_count, s.difficulty
    return 8, 5, "medium"


async def _process_text(update, user, text: str, title: str, msg):
    material_uuid = str(uuid.uuid4())

    # Detect content type before generating
    mode       = detect_content_type(text)
    quality    = score_material(text)
    fc_count, quiz_count, difficulty = await _get_user_settings(user.id)

    mode_label = {"VOCAB_MODE": "📖 Словниковий", "SUMMARY_MODE": "📄 Теоретичний", "MIXED_MODE": "📚 Змішаний"}.get(mode, "")
    await msg.edit_text(f"🔍 Тип матеріалу: {mode_label}\n⭐ Якість: {quality}/100\n\n🤖 Генерую конспект...")

    summary    = summarize_text(text, title, mode=mode)

    await msg.edit_text("📇 Генерую флеш-карти...")
    cards_data = generate_flashcards(text, count=fc_count, difficulty=difficulty, mode=mode)

    await msg.edit_text("📝 Генерую тест...")
    quiz_data  = generate_quiz(text, count=quiz_count, difficulty=difficulty)

    async with async_session() as session:
        material = Material(
            uuid=material_uuid,
            user_id=user.id,
            title=title,
            original_text=text[:50000],
            summary=summary,
        )
        session.add(material)
        await session.flush()

        for card in cards_data:
            session.add(Flashcard(
                material_id=material.id,
                front=card.get("front", ""),
                back=card.get("back", ""),
            ))
        for q in quiz_data:
            session.add(QuizQuestion(
                material_id=material.id,
                question=q.get("question", ""),
                correct_answer=q.get("correct", ""),
                wrong_answers=json.dumps(q.get("wrong", []), ensure_ascii=False),
            ))
        await session.commit()

    token         = create_token(str(update.effective_user.id))
    web_url       = f"{get_web_url()}/m/{material_uuid}?token={token}"
    dashboard_url = f"{get_web_url()}/dashboard?token={token}"

    diff_emoji = {"easy": "🟢", "medium": "🟡", "hard": "🔴"}.get(difficulty, "🟡")

    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("📖 Конспект", callback_data=f"sum_{material_uuid}"),
        InlineKeyboardButton("📇 Флеш-карти", callback_data=f"fc_{material_uuid}"),
    ], [
        InlineKeyboardButton("📝 Пройти тест", callback_data=f"quiz_{material_uuid}"),
    ], [
        InlineKeyboardButton("🌐 Відкрити на сайті", url=web_url),
        InlineKeyboardButton("📊 Мій кабінет", url=dashboard_url),
    ]])

    await msg.edit_text(
        f"✅ *Готово!*\n\n"
        f"📚 {title}\n"
        f"🔍 Тип: {mode_label}\n"
        f"⭐ Якість матеріалу: {quality}/100\n"
        f"{diff_emoji} Складність: {difficulty}\n"
        f"📇 Флеш-карток: {len(cards_data)}\n"
        f"📝 Питань у тесті: {len(quiz_data)}\n\n"
        f"🔗 {web_url}",
        parse_mode="Markdown",
        reply_markup=kb
    )


# ── Callback Handlers ─────────────────────────────────────────────────────────

async def handle_callback(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    token = create_token(str(update.effective_user.id))

    if data.startswith("sum_"):
        mat_uuid = data[4:]
        async with async_session() as session:
            material = (await session.execute(
                select(Material).where(Material.uuid == mat_uuid)
            )).scalar_one_or_none()
        if material:
            await query.message.reply_text(
                f"📖 *{material.title}*\n\n{material.summary[:4000]}",
                parse_mode="Markdown"
            )

    elif data.startswith("fc_"):
        mat_uuid = data[3:]
        url = f"{get_web_url()}/m/{mat_uuid}?token={token}#flashcards"
        await query.message.reply_text(f"📇 Флеш-карти:\n{url}")

    elif data.startswith("quiz_"):
        mat_uuid = data[5:]
        url = f"{get_web_url()}/m/{mat_uuid}?token={token}#quiz"
        await query.message.reply_text(f"📝 Тест:\n{url}")


# ── App Builder ───────────────────────────────────────────────────────────────

def build_bot_app() -> Application:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    
    proxy_url = os.getenv("PROXY_URL")
    if proxy_url:
        from telegram.request import HTTPXRequest
        request = HTTPXRequest(proxy=proxy_url)
        app = Application.builder().token(token).request(request).build()
    else:
        app = Application.builder().token(token).build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("dashboard", cmd_dashboard))
    app.add_handler(CommandHandler("my_materials", cmd_my_materials))
    app.add_handler(CommandHandler("summary", cmd_summary))
    app.add_handler(CommandHandler("link", cmd_link))
    app.add_handler(CommandHandler("progress", cmd_progress))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(CallbackQueryHandler(handle_callback))
    return app
