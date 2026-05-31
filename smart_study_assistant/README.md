# 🎓 Smart Study Assistant

AI-навчальна платформа: Telegram-бот + веб-сайт.

## Стек
- **Бот**: python-telegram-bot 21
- **AI**: Groq API (LLaMA 3.3 70B)
- **Сервер**: FastAPI + Jinja2
- **БД**: SQLite + SQLAlchemy (async)
- **Аналітика**: Chart.js, heatmap
- **Тунель**: pyngrok

---

## Структура проєкту

```
smart_study_assistant/
│
├── main.py                    # Точка входу — запускає бот + сервер
├── requirements.txt
├── .env.example
│
├── bot/                       # Telegram бот
│   └── handlers.py            # Всі команди і хендлери
│
├── core/                      # Бізнес-логіка
│   ├── __init__.py            # Re-exports для зручного імпорту
│   └── services/
│       ├── ai_service.py      # Groq API: конспект, картки, тести, переклад
│       ├── analytics.py       # Стрік, бейджі, активність, слабкі теми
│       ├── auth.py            # JWT-подібні токени для веб-авторизації
│       └── utils.py           # SM-2 алгоритм, парсери PDF/DOCX/TXT
│
├── db/
│   ├── __init__.py
│   └── models.py              # Всі SQLAlchemy моделі (1 файл)
│
└── web/                       # Веб-застосунок
    ├── app.py                 # FastAPI factory — реєструє всі роутери
    │
    ├── routes/                # Роутери по функціональності
    │   ├── deps.py            # Спільні залежності (get_db, require_user)
    │   ├── dashboard.py       # GET /dashboard
    │   ├── materials.py       # GET /m/{uuid}, quiz/flashcard API
    │   ├── generation.py      # POST /api/generate/*, settings
    │   └── user.py            # Особиста бібліотека, колекції
    │
    ├── routes_groups.py       # Групи матеріалів
    ├── routes_analytics.py    # Аналітика, цілі, бейджі
    │
    └── templates/
        ├── pages/             # Повні HTML-сторінки
        │   ├── dashboard.html
        │   ├── material.html
        │   ├── groups.html
        │   ├── group_detail.html
        │   ├── my_flashcards.html
        │   └── analytics.html
        └── components/        # (для майбутніх компонентів)
```

---

## Запуск

```bash
# 1. Створи venv
python -m venv venv
source venv/bin/activate  # або venv\Scripts\activate

# 2. Встанови залежності
pip install -r requirements.txt

# 3. Налаштуй .env
cp .env.example .env
# Встав TELEGRAM_BOT_TOKEN, GROQ_API_KEY, NGROK_AUTHTOKEN

# 4. Запуск
python main.py
```

---

## Функціонал

| Розділ | Можливості |
|---|---|
| **Бот** | /start, /summary, /my_materials, /dashboard, /progress |
| **Матеріали** | Конспект, флеш-карти (SM-2), тест, нотатки, контекстне меню |
| **Групи** | Організація матеріалів, тест групи, картки групи |
| **Бібліотека** | Особисті картки, колекції, режим вивчення |
| **Аналітика** | GitHub-heatmap, стрік, бейджі, слабкі теми, цілі |
| **AI** | Авто-визначення типу матеріалу, адаптивна генерація |
