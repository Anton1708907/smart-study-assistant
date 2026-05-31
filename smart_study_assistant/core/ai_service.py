"""
Smart AI Service — adaptive content generation.
Detects content type before generating, adjusts mode accordingly.
"""
from groq import Groq
import json
import os
import re

client = Groq(api_key=os.getenv("GROQ_API_KEY"))
MODEL = "llama-3.3-70b-versatile"

# ── Generation modes ──────────────────────────────────────────────────────────
MODE_VOCAB   = "VOCAB_MODE"    # vocabulary / word lists
MODE_SUMMARY = "SUMMARY_MODE"  # lectures, articles, textbooks
MODE_MIXED   = "MIXED_MODE"    # theory + terms


def _chat(prompt: str, max_tokens: int = 2000) -> str:
    response = client.chat.completions.create(
        model=MODEL,
        max_tokens=max_tokens,
        messages=[{"role": "user", "content": prompt}]
    )
    return response.choices[0].message.content


def _parse_json(raw: str) -> list | dict:
    """Safely parse JSON, stripping markdown fences if present."""
    raw = raw.strip()
    if raw.startswith("```"):
        parts = raw.split("```")
        raw = parts[1] if len(parts) > 1 else raw
        if raw.startswith("json"):
            raw = raw[4:]
    return json.loads(raw.strip())


# ── Content analysis ──────────────────────────────────────────────────────────

def detect_content_type(text: str) -> str:
    """
    Analyze text and return detected mode.
    Heuristics:
      - Short lines, lots of single words / word pairs → VOCAB_MODE
      - Long paragraphs, headings → SUMMARY_MODE
      - Mixed → MIXED_MODE
    """
    lines = [l.strip() for l in text.strip().splitlines() if l.strip()]
    if not lines:
        return MODE_SUMMARY

    # Count short lines (likely vocab entries)
    short_lines = sum(1 for l in lines if len(l.split()) <= 4)
    short_ratio = short_lines / len(lines)

    # Count long lines (paragraphs)
    long_lines = sum(1 for l in lines if len(l.split()) > 15)
    long_ratio = long_lines / len(lines)

    # Translation patterns: "word - translation" or "word: translation"
    translation_pattern = sum(1 for l in lines if re.search(r'.+[-:=].+', l) and len(l.split()) <= 6)
    translation_ratio = translation_pattern / len(lines)

    if short_ratio > 0.6 or translation_ratio > 0.4:
        return MODE_VOCAB
    if long_ratio > 0.3:
        return MODE_SUMMARY
    return MODE_MIXED


def score_material(text: str) -> int:
    """
    Return a quality score 0-100 based on:
    - Length (longer = better up to a point)
    - Structure (headings, bullets)
    - Information density
    """
    score = 0
    length = len(text)

    # Length scoring (max 40pts)
    if length > 5000:   score += 40
    elif length > 2000: score += 30
    elif length > 500:  score += 20
    else:               score += 10

    # Structure scoring (max 30pts)
    has_headings = bool(re.search(r'^#{1,3}\s', text, re.MULTILINE))
    has_bullets  = bool(re.search(r'^[-*•]\s', text, re.MULTILINE))
    has_numbers  = bool(re.search(r'^\d+[.)]\s', text, re.MULTILINE))
    score += 10 if has_headings else 0
    score += 10 if has_bullets  else 0
    score += 10 if has_numbers  else 0

    # Vocabulary density (unique words / total words, max 30pts)
    words = re.findall(r'\b\w+\b', text.lower())
    if words:
        unique_ratio = len(set(words)) / len(words)
        score += int(unique_ratio * 30)

    return min(score, 100)


# ── Smart summary ─────────────────────────────────────────────────────────────

def summarize_text(text: str, title: str = "Матеріал",
                   mode: str | None = None) -> str:
    """
    Generate structured summary. Adapts to content type.
    Returns markdown-formatted string.
    """
    if mode is None:
        mode = detect_content_type(text)

    if mode == MODE_VOCAB:
        return _chat(f"""Це список слів або словниковий матеріал.
Замість конспекту — зроби структурований словник.

Матеріал: {title}
{text[:6000]}

Формат відповіді (markdown):

## 📚 Словниковий список

| Слово/Фраза | Переклад | Приклад вживання |
|---|---|---|
(заповни таблицю)

## 🔑 Ключові слова для запам'ятовування
- **слово** — переклад, контекст

## 💡 Підказки для вивчення
(2-3 практичні поради)""", max_tokens=2000)

    # SUMMARY_MODE or MIXED_MODE
    return _chat(f"""Зроби СТРУКТУРОВАНИЙ конспект цього матеріалу.
Використовуй markdown-форматування.
Відповідай ТІЛЬКИ на мові оригінального тексту (якщо текст українською — відповідай українською, якщо англійською — англійською).

Матеріал: {title}

Текст:
{text[:8000]}

Суворий формат відповіді:

## 🎯 Головна ідея
(2-3 речення — суть матеріалу)

## 📌 Ключові поняття
- **Термін 1**: чітке визначення
- **Термін 2**: чітке визначення
(5-10 термінів)

## 📋 Важливі факти
- факт 1
- факт 2
(3-7 фактів)

## ⚡ Швидкий підсумок
(1-2 речення — найголовніше)""", max_tokens=1800)


# ── Flashcards ────────────────────────────────────────────────────────────────

def generate_flashcards(text: str, count: int = 8,
                        difficulty: str = "medium",
                        mode: str | None = None) -> list[dict]:
    """
    Generate flashcards adapted to content type and difficulty.
    Returns list of {front, back, example (optional)}.
    """
    if mode is None:
        mode = detect_content_type(text)

    difficulty_hint = {
        "easy":   "Прості питання — визначення і базові факти.",
        "medium": "Середня складність — зв'язки між поняттями.",
        "hard":   "Складні питання — застосування знань, порівняння, аналіз."
    }.get(difficulty, "Середня складність.")

    if mode == MODE_VOCAB:
        prompt = f"""Це словниковий матеріал. Створи {count} флеш-карток для вивчення слів.
Відповідай ТІЛЬКИ JSON масивом. Без ```json, без тексту до або після.

{text[:5000]}

Кожна картка:
- front: слово або фраза
- back: переклад + приклад речення

JSON формат:
[{{"front": "apple", "back": "яблуко\\nПриклад: I eat an apple every day."}}]"""
    else:
        prompt = f"""Створи {count} флеш-карток на основі цього матеріалу.
Складність: {difficulty_hint}
Відповідай ТІЛЬКИ JSON масивом. Без ```json, без тексту до або після.

{text[:6000]}

Кожна картка:
- front: питання або поняття
- back: відповідь (1-3 речення, чітко і ясно)

JSON формат:
[{{"front": "Що таке фотосинтез?", "back": "Процес перетворення світлової енергії на хімічну в рослинах."}}]"""

    raw = _chat(prompt, max_tokens=min(300 * count, 3000))
    return _parse_json(raw)


# ── Quiz ──────────────────────────────────────────────────────────────────────

def generate_quiz(text: str, count: int = 5,
                  difficulty: str = "medium",
                  question_types: list[str] | None = None) -> list[dict]:
    """
    Generate quiz questions. Supports multiple_choice and true_false types.
    Returns list of {question, correct, wrong, type}.
    """
    if question_types is None:
        question_types = ["multiple_choice"]

    difficulty_hint = {
        "easy":   "Прості, однозначні питання.",
        "medium": "Питання потребують розуміння матеріалу.",
        "hard":   "Складні питання — аналіз, порівняння, висновки."
    }.get(difficulty, "Середня складність.")

    types_hint = "multiple_choice (4 варіанти відповіді)"
    if "true_false" in question_types:
        types_hint += " та true_false (правда/неправда)"

    raw = _chat(f"""Створи РІВНО {count} тестових питань на основі цього тексту.
Складність: {difficulty_hint}
ВАЖЛИВО: кожне питання ПОВИННО мати поле "wrong" — масив з ТРЬОМА різними неправильними відповідями.
Відповідай ТІЛЬКИ валідним JSON масивом. Без ```json, без тексту до або після.

Текст:
{text[:6000]}

Формат кожного об'єкта:
{{"question":"Питання?","correct":"Правильна відповідь","wrong":["Неправильна 1","Неправильна 2","Неправильна 3"]}}

Відповідь (тільки JSON масив):""", max_tokens=min(300 * count, 4000))

    questions = _parse_json(raw)

    # Validate and normalize each question
    fixed = []
    for q in (questions if isinstance(questions, list) else []):
        if not isinstance(q, dict):
            continue
        question = q.get("question") or q.get("q") or ""
        correct  = q.get("correct") or q.get("answer") or q.get("correct_answer") or ""
        wrong    = q.get("wrong") or q.get("wrong_answers") or q.get("incorrect") or []
        if isinstance(wrong, str):
            wrong = [w.strip() for w in wrong.split(",") if w.strip()]
        if not question or not correct or not wrong:
            continue
        while len(wrong) < 3:
            wrong.append(f"Варіант {len(wrong)+1}")
        fixed.append({"question": question, "correct": correct, "wrong": wrong[:3]})

    return fixed


# ── From text selection ───────────────────────────────────────────────────────

def generate_from_selection(selected_text: str,
                             generate_type: str = "flashcard") -> dict:
    """
    Generate a flashcard or quiz question from user-selected text snippet.
    generate_type: 'flashcard' | 'quiz' | 'note'
    """
    if generate_type == "flashcard":
        raw = _chat(f"""На основі цього фрагменту тексту створи одну флеш-картку.
Відповідай ТІЛЬКИ JSON об'єктом. Без ```json, без тексту.

Фрагмент: "{selected_text}"

Формат: {{"front": "чітке питання", "back": "коротка відповідь"}}""", max_tokens=300)
        return _parse_json(raw)

    if generate_type == "quiz":
        raw = _chat(f"""На основі цього фрагменту тексту створи одне тестове питання з 4 варіантами.
Відповідай ТІЛЬКИ JSON об'єктом. Без ```json, без тексту.

Фрагмент: "{selected_text}"

Формат: {{"question": "...?", "correct": "...", "wrong": ["...","...","..."]}}""", max_tokens=300)
        return _parse_json(raw)

    if generate_type == "note":
        explanation = _chat(f"""Поясни цей фрагмент коротко і просто (2-3 речення):

"{selected_text}" """, max_tokens=200)
        return {"note": explanation.strip()}

    return {}
