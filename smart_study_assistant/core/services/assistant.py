"""
AI Learning Assistant — context-aware chat using user's own materials.
"""
import os
from groq import Groq
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc
from db.models import User, Material, AssistantChat, Flashcard, QuizQuestion

client = Groq(api_key=os.getenv("GROQ_API_KEY"))
MODEL  = "llama-3.3-70b-versatile"

SYSTEM_PROMPT = """You are a personal AI learning assistant inside a study platform.
Your role:
- Answer questions about the user's study materials
- Explain difficult concepts simply
- Generate examples to clarify understanding
- Help the user understand quiz mistakes
- Recommend what to study next
- Be encouraging and motivating

Rules:
- Keep answers concise (3-5 sentences max unless explanation requires more)
- Use bullet points for lists
- Always respond in the same language the user writes in
- Reference user's materials when relevant
- If asked to explain something from their content, do it clearly
"""


async def chat(db: AsyncSession, user_id: int,
               message: str, material_context: str | None = None) -> str:
    """
    Generate AI response. Optionally uses material context for RAG-like answers.
    Saves conversation to DB.
    """
    # Build context from recent messages (last 6 turns)
    history = (await db.execute(
        select(AssistantChat)
        .where(AssistantChat.user_id == user_id)
        .order_by(desc(AssistantChat.created_at))
        .limit(6)
    )).scalars().all()
    history.reverse()

    messages = [{"role": "system", "content": SYSTEM_PROMPT}]

    # Add material context if provided
    if material_context:
        messages.append({
            "role": "system",
            "content": f"User's current material context:\n{material_context[:3000]}"
        })

    # Add history
    for h in history:
        messages.append({"role": "user",      "content": h.message})
        messages.append({"role": "assistant", "content": h.response})

    messages.append({"role": "user", "content": message})

    response = client.chat.completions.create(
        model=MODEL,
        max_tokens=600,
        messages=messages,
        temperature=0.7,
    )
    answer = response.choices[0].message.content.strip()

    # Save to DB
    db.add(AssistantChat(user_id=user_id, message=message, response=answer))
    await db.commit()
    return answer


async def get_recommendation(db: AsyncSession, user_id: int) -> str:
    """Suggest what to study next based on weak quiz performance."""
    weak = (await db.execute(
        select(QuizQuestion)
        .join(Material, QuizQuestion.material_id == Material.id)
        .where(Material.user_id == user_id,
               QuizQuestion.times_wrong > QuizQuestion.times_correct)
        .order_by(desc(QuizQuestion.times_wrong))
        .limit(3)
    )).scalars().all()

    if not weak:
        return "Немає слабких тем — продовжуй вивчати нові матеріали!"

    topics = "\n".join(f"- {q.question[:60]}" for q in weak)
    response = client.chat.completions.create(
        model=MODEL, max_tokens=200,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user",
             "content": f"Based on these weak quiz topics, give a 2-sentence study recommendation:\n{topics}"}
        ]
    )
    return response.choices[0].message.content.strip()


async def get_chat_history(db: AsyncSession, user_id: int, limit: int = 20) -> list[dict]:
    rows = (await db.execute(
        select(AssistantChat)
        .where(AssistantChat.user_id == user_id)
        .order_by(desc(AssistantChat.created_at))
        .limit(limit)
    )).scalars().all()
    return [{"message": r.message, "response": r.response,
             "time": r.created_at.strftime("%H:%M")} for r in reversed(rows)]
