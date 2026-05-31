# Core services package
from .ai_service import summarize_text, generate_flashcards, generate_quiz, generate_from_selection, detect_content_type, score_material
from .analytics import get_heatmap_data, get_weak_topics, get_today_progress, record_card_review, record_quiz_complete, record_material_open, update_streak, award_badge, check_badges
