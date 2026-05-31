# Core package — re-exports for clean imports
from .services.ai_service import (
    summarize_text,
    generate_flashcards,
    generate_quiz,
    generate_from_selection,
    detect_content_type,
    score_material,
)
from .services.analytics import (
    get_heatmap_data,
    get_weak_topics,
    get_today_progress,
    record_card_review,
    record_quiz_complete,
    record_material_open,
    update_streak,
    award_badge,
)
from .services.auth import create_token, verify_token
from .services.utils import parse_file, sm2_update

from .services.gamification import (
    grant_xp,
    get_gamification,
    get_today_missions,
    update_mission_progress,
    ensure_daily_missions,
    get_motivation_message,
)
from .services.assistant import chat as assistant_chat, get_recommendation, get_chat_history
