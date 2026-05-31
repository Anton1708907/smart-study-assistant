"""
Smart AI Service — adaptive content generation with robust JSON parsing.
"""
from groq import Groq
import json, os, re

client = Groq(api_key=os.getenv("GROQ_API_KEY"))
MODEL  = "llama-3.3-70b-versatile"

MODE_VOCAB   = "VOCAB_MODE"
MODE_SUMMARY = "SUMMARY_MODE"
MODE_MIXED   = "MIXED_MODE"


# ── Core chat ─────────────────────────────────────────────────────────────────

def _chat(prompt: str, max_tokens: int = 2000) -> str:
    response = client.chat.completions.create(
        model=MODEL,
        max_tokens=max_tokens,
        temperature=0.3,
        messages=[{"role": "user", "content": prompt}],
    )
    return response.choices[0].message.content or ""


# ── Robust JSON parser ────────────────────────────────────────────────────────

def _parse_json(raw: str, expected_type: type = list) -> list | dict:
    """
    Multi-strategy JSON extractor.
    Handles: markdown fences, trailing text, single-quotes,
    truncated arrays, control characters.
    """
    if not raw:
        return [] if expected_type is list else {}

    text = raw.strip()

    # 1. Strip markdown code fences
    text = re.sub(r'^```(?:json)?\s*', '', text, flags=re.IGNORECASE)
    text = re.sub(r'\s*```\s*$', '', text)
    text = text.strip()

    # 2. Try direct parse
    try:
        result = json.loads(text)
        if isinstance(result, expected_type):
            return result
        # If expected list but got dict with list inside
        if expected_type is list and isinstance(result, dict):
            for v in result.values():
                if isinstance(v, list):
                    return v
    except json.JSONDecodeError:
        pass

    # 3. Extract first JSON array or object via bracket matching
    if expected_type is list:
        start = text.find('[')
    else:
        start = text.find('{')

    if start != -1:
        bracket = '[' if expected_type is list else '{'
        close   = ']' if expected_type is list else '}'
        depth, end = 0, -1
        for i, ch in enumerate(text[start:], start):
            if ch == bracket:   depth += 1
            elif ch == close:
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
        if end != -1:
            candidate = text[start:end]
            try:
                result = json.loads(candidate)
                if isinstance(result, expected_type):
                    return result
            except json.JSONDecodeError:
                pass

            # 4. Fix common issues in extracted candidate
            candidate = _fix_json(candidate)
            try:
                result = json.loads(candidate)
                if isinstance(result, expected_type):
                    return result
            except json.JSONDecodeError:
                pass

    # 5. Last resort — try to fix and parse the whole text
    fixed = _fix_json(text)
    try:
        result = json.loads(fixed)
        if isinstance(result, expected_type):
            return result
    except json.JSONDecodeError:
        pass

    return [] if expected_type is list else {}


def _fix_json(text: str) -> str:
    """Apply heuristic fixes to malformed JSON."""
    # Remove control chars except \n \t
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', text)

    # Replace smart/curly quotes
    text = text.replace('\u201c', '"').replace('\u201d', '"')
    text = text.replace('\u2018', "'").replace('\u2019', "'")

    # Replace single-quoted keys/values with double quotes (simple heuristic)
    text = re.sub(r"(?<![\\])'([^']*)'(?=\s*[,}\]:])", r'"\1"', text)

    # Remove trailing commas before ] or }
    text = re.sub(r',\s*([}\]])', r'\1', text)

    # Close unclosed arrays/objects
    opens  = text.count('[') - text.count(']')
    closes = text.count('{') - text.count('}')
    if opens > 0:
        text += ']' * opens
    if closes > 0:
        text += '}' * closes

    return text


# ── Content analysis ──────────────────────────────────────────────────────────

def detect_content_type(text: str) -> str:
    lines = [l.strip() for l in text.strip().splitlines() if l.strip()]
    if not lines:
        return MODE_SUMMARY
    short_ratio = sum(1 for l in lines if len(l.split()) <= 4) / len(lines)
    long_ratio  = sum(1 for l in lines if len(l.split()) > 15) / len(lines)
    trans_ratio = sum(1 for l in lines
                      if re.search(r'.+[-:=].+', l) and len(l.split()) <= 6) / len(lines)
    if short_ratio > 0.6 or trans_ratio > 0.4:
        return MODE_VOCAB
    if long_ratio > 0.3:
        return MODE_SUMMARY
    return MODE_MIXED


def score_material(text: str) -> int:
    score  = 0
    length = len(text)
    if length > 5000:   score += 40
    elif length > 2000: score += 30
    elif length > 500:  score += 20
    else:               score += 10
    if re.search(r'^#{1,3}\s', text, re.MULTILINE): score += 10
    if re.search(r'^[-*•]\s',  text, re.MULTILINE): score += 10
    if re.search(r'^\d+[.)]\s',text, re.MULTILINE): score += 10
    words = re.findall(r'\b\w+\b', text.lower())
    if words:
        score += int(len(set(words)) / len(words) * 30)
    return min(score, 100)


# ── Summary ───────────────────────────────────────────────────────────────────

def summarize_text(text: str, title: str = "Матеріал",
                   mode: str | None = None) -> str:
    if mode is None:
        mode = detect_content_type(text)

    if mode == MODE_VOCAB:
        return _chat(f"""Це список слів або словниковий матеріал.
Зроби структурований словник у markdown.

Матеріал: {title}
{text[:6000]}

Формат:
## 📚 Словниковий список
| Слово/Фраза | Переклад | Приклад |
|---|---|---|
(таблиця)

## 🔑 Ключові слова
- **слово** — переклад

## 💡 Поради для вивчення
(2-3 поради)""", max_tokens=2000)

    return _chat(f"""Зроби структурований конспект. Використовуй markdown.
Відповідай мовою оригінального тексту.

Матеріал: {title}
{text[:8000]}

Формат:
## 🎯 Головна ідея
(2-3 речення)

## 📌 Ключові поняття
- **Термін**: визначення
(5-10 термінів)

## 📋 Важливі факти
- факт
(3-7 фактів)

## ⚡ Швидкий підсумок
(1-2 речення)""", max_tokens=1800)


# ── Flashcards ────────────────────────────────────────────────────────────────

def generate_flashcards(text: str, count: int = 8,
                        difficulty: str = "medium",
                        mode: str | None = None) -> list[dict]:
    if mode is None:
        mode = detect_content_type(text)

    diff_hint = {
        "easy":   "Прості — визначення і базові факти.",
        "medium": "Середні — зв'язки між поняттями.",
        "hard":   "Складні — аналіз, порівняння, застосування.",
    }.get(difficulty, "Середні.")

    if mode == MODE_VOCAB:
        prompt = f"""Створи РІВНО {count} флеш-карток для вивчення слів.
Поверни ТІЛЬКИ JSON масив. Нічого більше — ні тексту, ні пояснень.

{text[:5000]}

Приклад відповіді:
[{{"front":"apple","back":"яблуко — I eat an apple every day."}}]

Твоя відповідь (тільки JSON масив з {count} об'єктів):"""
    else:
        prompt = f"""Створи РІВНО {count} флеш-карток. Складність: {diff_hint}
Поверни ТІЛЬКИ JSON масив. Нічого більше.

{text[:6000]}

Приклад відповіді:
[{{"front":"Що таке фотосинтез?","back":"Процес перетворення світла на хімічну енергію."}}]

Твоя відповідь (тільки JSON масив з {count} об'єктів):"""

    raw   = _chat(prompt, max_tokens=min(350 * count, 4000))
    cards = _parse_json(raw, list)

    # Validate and clean
    result = []
    for c in (cards if isinstance(cards, list) else []):
        if not isinstance(c, dict):
            continue
        front = str(c.get("front") or c.get("question") or c.get("term") or "").strip()
        back  = str(c.get("back")  or c.get("answer")   or c.get("definition") or "").strip()
        if front and back:
            result.append({"front": front, "back": back})

    return result


# ── Quiz ──────────────────────────────────────────────────────────────────────

def generate_quiz(text: str, count: int = 5,
                  difficulty: str = "medium",
                  question_types: list[str] | None = None) -> list[dict]:
    diff_hint = {
        "easy":   "Прості, однозначні питання.",
        "medium": "Потребують розуміння матеріалу.",
        "hard":   "Аналіз, порівняння, висновки.",
    }.get(difficulty, "Середня складність.")

    prompt = f"""Створи РІВНО {count} тестових питань з варіантами відповідей.
Складність: {diff_hint}
Поверни ТІЛЬКИ JSON масив. Нічого більше — ні тексту, ні пояснень.

Текст:
{text[:6000]}

Приклад відповіді:
[{{"question":"Що таке ДНК?","correct":"Молекула що зберігає генетичну інформацію","wrong":["Тип білка","Вид ліпіду","Форма вуглеводу"]}}]

Правила:
- "wrong" ЗАВЖДИ масив з ТРЬОМА різними неправильними відповідями
- Всі відповіді — різні рядки
- Питання закінчується знаком питання

Твоя відповідь (тільки JSON масив з {count} об'єктів):"""

    raw       = _chat(prompt, max_tokens=min(400 * count, 5000))
    questions = _parse_json(raw, list)

    result = []
    for q in (questions if isinstance(questions, list) else []):
        if not isinstance(q, dict):
            continue
        question = str(q.get("question") or q.get("q") or "").strip()
        correct  = str(q.get("correct") or q.get("answer") or q.get("correct_answer") or "").strip()
        wrong    = q.get("wrong") or q.get("wrong_answers") or q.get("incorrect") or []

        # Normalize wrong answers
        if isinstance(wrong, str):
            wrong = [w.strip() for w in re.split(r'[,;]', wrong) if w.strip()]
        wrong = [str(w).strip() for w in wrong if str(w).strip()]

        if not question or not correct:
            continue
        # Pad if fewer than 3 wrong answers
        while len(wrong) < 3:
            wrong.append(f"Жодне з перерахованих ({len(wrong)+1})")

        result.append({
            "question": question,
            "correct":  correct,
            "wrong":    wrong[:3],
        })

    return result


# ── From selection ────────────────────────────────────────────────────────────

def generate_from_selection(selected_text: str,
                             generate_type: str = "flashcard") -> dict:
    if generate_type == "flashcard":
        raw = _chat(
            f"""Створи одну флеш-картку з цього фрагменту.
Поверни ТІЛЬКИ JSON об'єкт. Нічого більше.

Фрагмент: "{selected_text[:500]}"

Приклад: {{"front":"Що таке X?","back":"X — це..."}}

Твоя відповідь:""", max_tokens=300)
        result = _parse_json(raw, dict)
        if not isinstance(result, dict):
            return {"front": selected_text[:80], "back": ""}
        return result

    if generate_type == "quiz":
        raw = _chat(
            f"""Створи одне тестове питання з 3 неправильними відповідями.
Поверни ТІЛЬКИ JSON об'єкт. Нічого більше.

Фрагмент: "{selected_text[:500]}"

Приклад: {{"question":"Питання?","correct":"Правильна","wrong":["Неп.1","Неп.2","Неп.3"]}}

Твоя відповідь:""", max_tokens=300)
        result = _parse_json(raw, dict)
        if not isinstance(result, dict):
            return {"question": "?", "correct": "", "wrong": []}
        return result

    if generate_type == "note":
        explanation = _chat(
            f"""Поясни цей фрагмент коротко і просто (2-3 речення):
"{selected_text[:500]}" """, max_tokens=200)
        return {"note": explanation.strip()}

    return {}
