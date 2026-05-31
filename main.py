import asyncio
import os
import threading
import time
from dotenv import load_dotenv

load_dotenv()

import uvicorn
from bot.handlers import build_bot_app
from web.app import app as fastapi_app
from db.models import init_db


def run_web():
    """Run FastAPI in a separate thread."""
    uvicorn.run(fastapi_app, host="0.0.0.0", port=8000, log_level="warning")


def start_ngrok() -> str:
    """Start ngrok tunnel and return public URL."""
    try:
        from pyngrok import ngrok as pyngrok
        tunnel = pyngrok.connect(8000)
        public_url = tunnel.public_url
        # Always use https
        if public_url.startswith("http://"):
            public_url = public_url.replace("http://", "https://")
        return public_url
    except Exception as e:
        print(f"⚠️  ngrok не запустився: {e}")
        print("⚠️  Використовую localhost — посилання в боті не будуть відкриватись ззовні")
        return "http://localhost:8000"


async def main():
    # Init DB
    await init_db()
    print("✅ База даних ініціалізована")

    # Start web server in background thread
    web_thread = threading.Thread(target=run_web, daemon=True)
    web_thread.start()
    time.sleep(1)  # wait for server to start
    print("🌐 Веб-сервер запущено на http://localhost:8000")

    # Start ngrok
    print("🔗 Запускаю ngrok тунель...")
    public_url = start_ngrok()
    os.environ["WEB_BASE_URL"] = public_url
    print(f"🌍 Публічний URL: {public_url}")

    # Start Telegram bot
    print("🤖 Telegram бот запускається...")
    bot_app = build_bot_app()
    await bot_app.initialize()
    await bot_app.start()
    print("✅ Бот запущено! Надішли /start у Telegram.")
    print(f"📎 Посилання на сайт будуть: {public_url}/m/...")
    await bot_app.updater.start_polling(drop_pending_updates=True)

    # Keep running until interrupted
    try:
        await asyncio.Event().wait()
    except (KeyboardInterrupt, SystemExit):
        print("\n🛑 Зупинка...")
    finally:
        await bot_app.updater.stop()
        await bot_app.stop()
        await bot_app.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
