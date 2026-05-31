"""
Telegram bot handlers.
Uses MarkdownV2 for ALL messages with proper escaping — never plain Markdown.
"""
import os
import re
import uuid
import json

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    CallbackQueryHandler, ContextTypes, filters,
)
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy import select

from db.models import (engine, User, Material, Flashcard,
                       QuizQuestion, QuizResult, GenerationSettings)
from core.services.ai_service import (summarize_text, generate_flashcards,
                                       generate_quiz, detect_content_type,
                                       score_material, MODE_VOCAB)
from core.services.utils  import parse_file, sm2_update
from core.services.auth   import create_token

async_session = async_sessionmaker(engine, expire_on_commit=False)

# Characters that must be escaped in MarkdownV2
_MDV2_SPECIAL = r'\_*[]()~`>#+-=|{}.!'


def esc(text: str) -> str:
    """Escape all MarkdownV2 special characters in plain text."""
    if not text:
        return ""
    return re.sub(r'([\\' + re.escape(_MDV2_SPECIAL) + r'])', r'\\\1', str(text))


def bold(text: str) -> str:
    return f"*{esc(text)}*"


def italic(text: str) -> str:
    return f"_{esc(text)}_"


def code(text: str) -> str:
    return f"`{esc(text)}`"


# ── Helpers ───────────────────────────────────────────────────────────────────

def get_web_url() -> str:
    return os.getenv("WEB_BASE_URL", "http://localhost:8000")


async def get_or_create_user(telegram_id: str, username: str | None) -> User:
    async with async_session() as session:
        user = (await session.execute(
            select(User).where(User.telegram_id == telegram_id)
        )).scalar_one_or_none()
        if not user:
            user = User(telegram_id=telegram_id, username=username)
            session.add(user)
            await session.commit()
            await session.refresh(user)
        return user


async def get_last_material(user_id: int) -> Material | None:
    async with async_session() as session:
        return (await session.execute(
            select(Material)
            .where(Material.user_id == user_id)
            .order_by(Material.created_at.desc())
        )).scalar_one_or_none()


async def safe_edit(msg, text: str, parse_mode="MarkdownV2", **kwargs):
    """Edit message; fall back to plain text if parsing fails."""
    try:
        await msg.edit_text(text, parse_mode=parse_mode, **kwargs)
    except Exception:
        try:
            # Strip all markdown and send as plain text
            plain = re.sub(r'[*_`\[\]()~>#+=|{}.!\\]', '', text)
            await msg.edit_text(plain, **kwargs)
        except Exception:
            pass


async def safe_reply(update: Update, text: str, parse_mode="MarkdownV2", **kwargs):
    """Reply; fall back to plain text if parsing fails."""
    try:
        await update.message.reply_text(text, parse_mode=parse_mode, **kwargs)
    except Exception:
        try:
            plain = re.sub(r'[*_`\[\]()~>#+=|{}.!\\]', '', text)
            await update.message.reply_text(plain, **kwargs)
        except Exception:
            pass


# ── Commands ──────────────────────────────────────────────────────────────────

async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    tg_user = update.effective_user
    await get_or_create_user(str(tg_user.id), tg_user.username)
    token = create_token(str(tg_user.id))
    dashboard_url = f"{get_web_url()}/dashboard?token={token}"

    text = (
        f"{bold('Smart Study Assistant')} 🎓\n\n"
        f"Надішли файл {esc('(PDF, DOCX, TXT)')} або просто текст — "
        f"я зроблю конспект, флеш\\-карти і тест\\!\n\n"
        f"{bold('Команди:')}\n"
        f"/summary — конспект останнього матеріалу\n"
        f"/my\\_materials — всі мої матеріали\n"
        f"/dashboard — особистий кабінет\n"
        f"/progress — мій прогрес\n"
        f"/link — посилання на останній матеріал"
    )
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("🌐 Відкрити мій кабінет", url=dashboard_url)
    ]])
    await safe_reply(update, text, reply_markup=kb)


async def cmd_dashboard(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await get_or_create_user(str(update.effective_user.id), update.effective_user.username)
    token = create_token(str(update.effective_user.id))
    url   = f"{get_web_url()}/dashboard?token={token}"
    kb    = InlineKeyboardMarkup([[InlineKeyboardButton("🌐 Відкрити кабінет", url=url)]])
    await safe_reply(
        update,
        f"🔐 Твоє персональне посилання на кабінет:\n{italic('дійсне 30 днів')}",
        reply_markup=kb,
    )


async def cmd_my_materials(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = await get_or_create_user(str(update.effective_user.id), update.effective_user.username)
    async with async_session() as session:
        materials = (await session.execute(
            select(Material)
            .where(Material.user_id == user.id)
            .order_by(Material.created_at.desc())
            .limit(10)
        )).scalars().all()

    if not materials:
        await update.message.reply_text("📭 У тебе ще немає матеріалів\\. Надішли файл або текст\\!",
                                        parse_mode="MarkdownV2")
        return

    token   = create_token(str(update.effective_user.id))
    lines   = [bold("Твої матеріали:") + "\n"]
    buttons = []
    for m in materials:
        date = m.created_at.strftime("%d.%m")
        lines.append(f"• {esc(m.title)} {italic(date)}")
        url = f"{get_web_url()}/m/{m.uuid}?token={token}"
        buttons.append([InlineKeyboardButton(f"📖 {m.title[:35]}", url=url)])

    await safe_reply(update, "\n".join(lines), reply_markup=InlineKeyboardMarkup(buttons))


async def cmd_summary(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user     = await get_or_create_user(str(update.effective_user.id), update.effective_user.username)
    material = await get_last_material(user.id)
    if not material:
        await update.message.reply_text("❌ Спочатку надішли файл або текст\\!", parse_mode="MarkdownV2")
        return
    token = create_token(str(update.effective_user.id))
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("📇 Флеш-карти", callback_data=f"fc_{material.uuid}"),
        InlineKeyboardButton("📝 Тест",        callback_data=f"quiz_{material.uuid}"),
    ], [
        InlineKeyboardButton("🌐 Відкрити на сайті",
                             url=f"{get_web_url()}/m/{material.uuid}?token={token}")
    ]])
    # Send summary as plain text (it may contain any characters)
    summary_text = f"📖 {material.title}\n\n{material.summary or '—'}"
    try:
        await update.message.reply_text(summary_text[:4000], reply_markup=kb)
    except Exception:
        await update.message.reply_text(summary_text[:4000])


async def cmd_link(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user     = await get_or_create_user(str(update.effective_user.id), update.effective_user.username)
    material = await get_last_material(user.id)
    if not material:
        await update.message.reply_text("❌ Спочатку надішли файл або текст\\!", parse_mode="MarkdownV2")
        return
    token = create_token(str(update.effective_user.id))
    url   = f"{get_web_url()}/m/{material.uuid}?token={token}"
    await update.message.reply_text(f"🔗 Посилання на матеріал:\n{url}")


async def cmd_progress(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = await get_or_create_user(str(update.effective_user.id), update.effective_user.username)
    async with async_session() as session:
        results = (await session.execute(
            select(QuizResult).where(QuizResult.user_id == user.id)
        )).scalars().all()

    if not results:
        await update.message.reply_text(
            "📊 Ти ще не проходив тести\\. Надішли матеріал і почни\\!",
            parse_mode="MarkdownV2",
        )
        return

    avg   = sum(r.score / r.total * 100 for r in results if r.total) / len(results)
    token = create_token(str(update.effective_user.id))
    url   = f"{get_web_url()}/dashboard?token={token}"
    text  = (
        f"{bold('Твій прогрес')} 📊\n\n"
        f"🧪 Тестів пройдено: {bold(str(len(results)))}\n"
        f"⭐ Середній результат: {bold(f'{avg:.1f}%')}"
    )
    await safe_reply(
        update, text,
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("📈 Детальна статистика", url=url)
        ]]),
    )


# ── File / Text processing ────────────────────────────────────────────────────

async def handle_document(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = await get_or_create_user(str(update.effective_user.id), update.effective_user.username)
    doc  = update.message.document
    if doc.file_size > 10 * 1024 * 1024:
        await update.message.reply_text("❌ Файл занадто великий \\(макс\\. 10 МБ\\)",
                                        parse_mode="MarkdownV2")
        return
    msg = await update.message.reply_text("⏳ Завантажую та обробляю файл…")
    file       = await ctx.bot.get_file(doc.file_id)
    file_bytes = await file.download_as_bytearray()
    try:
        text = parse_file(bytes(file_bytes), doc.file_name)
    except ValueError as e:
        await msg.edit_text(f"❌ {e}")
        return
    await _process_text(update, user, text, doc.file_name, msg)


async def handle_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    text = (update.message.text or "").strip()
    if not text or text.startswith("/"):
        return
    if len(text) < 30:
        await update.message.reply_text(
            "📝 Надішли більше тексту \\(мінімум 30 символів\\) або файл\\.",
            parse_mode="MarkdownV2",
        )
        return
    user = await get_or_create_user(str(update.effective_user.id), update.effective_user.username)
    msg  = await update.message.reply_text("⏳ Обробляю текст…")
    await _process_text(update, user, text, "Текстовий матеріал", msg)


async def _process_text(update: Update, user: User,
                         text: str, filename: str, msg):
    """Core processing: summarize → flashcards → quiz → save → notify."""
    try:
        # --- Settings ---
        async with async_session() as session:
            s = (await session.execute(
                select(GenerationSettings).where(GenerationSettings.user_id == user.id)
            )).scalar_one_or_none()
        fc_count   = s.flashcard_count if s else 8
        qz_count   = s.quiz_count      if s else 5
        difficulty = s.difficulty      if s else "medium"

        # --- Detect & title ---
        mode  = detect_content_type(text)
        title = os.path.splitext(filename)[0][:80] if filename else text[:60]

        await msg.edit_text("🧠 Генерую конспект…")
        summary = summarize_text(text, title, mode=mode)

        await msg.edit_text("📇 Створюю флеш-карти…")
        cards_data = generate_flashcards(text, count=fc_count,
                                          difficulty=difficulty, mode=mode)

        await msg.edit_text("📝 Генерую тест…")
        quiz_data = generate_quiz(text, count=qz_count, difficulty=difficulty)

        quality = score_material(text)

        # --- Save to DB ---
        mat_uuid = str(uuid.uuid4())
        async with async_session() as session:
            material = Material(
                uuid=mat_uuid, user_id=user.id,
                title=title, original_text=text, summary=summary,
            )
            session.add(material)
            await session.flush()

            for c in cards_data:
                session.add(Flashcard(
                    material_id=material.id,
                    front=c.get("front", ""),
                    back=c.get("back", ""),
                ))
            for q in quiz_data:
                session.add(QuizQuestion(
                    material_id=material.id,
                    question=q.get("question", ""),
                    correct_answer=q.get("correct", ""),
                    wrong_answers=json.dumps(q.get("wrong", []), ensure_ascii=False),
                ))
            await session.commit()

        # --- Build result message ---
        token      = create_token(str(update.effective_user.id))
        web_url    = f"{get_web_url()}/m/{mat_uuid}?token={token}"
        dash_url   = f"{get_web_url()}/dashboard?token={token}"

        mode_labels = {
            "VOCAB_MODE":   "📖 Словниковий",
            "SUMMARY_MODE": "📄 Теоретичний",
            "MIXED_MODE":   "📚 Змішаний",
        }
        mode_label  = mode_labels.get(mode, "📚 Змішаний")
        diff_stars  = {"easy": "🟢", "medium": "🟡", "hard": "🔴"}.get(difficulty, "🟡")
        quality_bar = "█" * (quality // 20) + "░" * (5 - quality // 20)

        # Plain text message (no markdown) — safest approach for titles
        result_text = (
            f"✅ Готово!\n\n"
            f"📚 {title}\n"
            f"{'─' * 30}\n"
            f"🔍 Тип: {mode_label}\n"
            f"⭐ Якість: [{quality_bar}] {quality}/100\n"
            f"{diff_stars} Складність: {difficulty}\n"
            f"📇 Флеш-карток: {len(cards_data)}\n"
            f"📝 Питань у тесті: {len(quiz_data)}\n"
            f"{'─' * 30}\n"
            f"🔗 {web_url}"
        )

        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton("📖 Конспект",    callback_data=f"sum_{mat_uuid}"),
            InlineKeyboardButton("📇 Флеш-карти",  callback_data=f"fc_{mat_uuid}"),
        ], [
            InlineKeyboardButton("📝 Пройти тест", callback_data=f"quiz_{mat_uuid}"),
        ], [
            InlineKeyboardButton("🌐 Відкрити на сайті", url=web_url),
            InlineKeyboardButton("📊 Мій кабінет",       url=dash_url),
        ]])

        # Always send as plain text — safest, no parsing issues
        await msg.edit_text(result_text, reply_markup=kb)

    except Exception as e:
        try:
            await msg.edit_text(f"❌ Помилка обробки: {str(e)[:200]}")
        except Exception:
            pass


# ── Callback Handlers ─────────────────────────────────────────────────────────

async def handle_callback(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data  = query.data
    token = create_token(str(update.effective_user.id))

    if data.startswith("sum_"):
        mat_uuid = data[4:]
        async with async_session() as session:
            material = (await session.execute(
                select(Material).where(Material.uuid == mat_uuid)
            )).scalar_one_or_none()
        if not material:
            await query.answer("Матеріал не знайдено", show_alert=True)
            return
        # Send summary as plain text to avoid markdown issues
        text = f"📖 {material.title}\n\n{material.summary or '—'}"
        try:
            await query.message.reply_text(text[:4000])
        except Exception:
            await query.message.reply_text(text[:4000])

    elif data.startswith("fc_"):
        mat_uuid = data[3:]
        async with async_session() as session:
            cards = (await session.execute(
                select(Flashcard)
                .join(Material, Flashcard.material_id == Material.id)
                .where(Material.uuid == mat_uuid)
            )).scalars().all()
        if not cards:
            await query.answer("Флеш-карти не знайдено", show_alert=True)
            return
        lines = [f"📇 Флеш-карти ({len(cards)} шт.)\n"]
        for i, c in enumerate(cards[:10], 1):
            lines.append(f"{i}. {c.front}\n   → {c.back}\n")
        if len(cards) > 10:
            lines.append(f"… і ще {len(cards)-10} карток на сайті")
        await query.message.reply_text("\n".join(lines)[:4000])

    elif data.startswith("quiz_"):
        mat_uuid = data[5:]
        async with async_session() as session:
            material = (await session.execute(
                select(Material).where(Material.uuid == mat_uuid)
            )).scalar_one_or_none()
        if not material:
            await query.answer("Матеріал не знайдено", show_alert=True)
            return
        url = f"{get_web_url()}/m/{material.uuid}?token={token}#quiz"
        kb  = InlineKeyboardMarkup([[
            InlineKeyboardButton("▶️ Почати тест на сайті", url=url)
        ]])
        await query.message.reply_text(
            f"📝 Тест для \"{material.title[:50]}\"\nПроходь на сайті:",
            reply_markup=kb,
        )


# ── Registration ──────────────────────────────────────────────────────────────

def register_handlers(app: Application):
    app.add_handler(CommandHandler("start",         cmd_start))
    app.add_handler(CommandHandler("dashboard",     cmd_dashboard))
    app.add_handler(CommandHandler("my_materials",  cmd_my_materials))
    app.add_handler(CommandHandler("summary",       cmd_summary))
    app.add_handler(CommandHandler("link",          cmd_link))
    app.add_handler(CommandHandler("progress",      cmd_progress))
    app.add_handler(MessageHandler(filters.Document.ALL,        handle_document))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(CallbackQueryHandler(handle_callback))


def build_bot_app():
    """Build and return the configured Telegram Application."""
    from telegram.ext import Application as TGApp
    token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    app   = TGApp.builder().token(token).build()
    register_handlers(app)
    return app
