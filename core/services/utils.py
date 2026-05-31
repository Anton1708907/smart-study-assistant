from datetime import datetime, timedelta
from typing import Optional
import io


# ── SM-2 Spaced Repetition Algorithm ─────────────────────────────────────────

def sm2_update(easiness: float, interval: int, repetitions: int, quality: int):
    """
    SM-2 algorithm. quality: 0-5 (0=total blackout, 5=perfect).
    Returns (new_easiness, new_interval, new_repetitions, next_review_date).
    """
    if quality < 3:
        repetitions = 0
        interval = 1
    else:
        if repetitions == 0:
            interval = 1
        elif repetitions == 1:
            interval = 6
        else:
            interval = round(interval * easiness)
        repetitions += 1

    easiness = max(1.3, easiness + 0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02))
    next_review = datetime.utcnow() + timedelta(days=interval)
    return easiness, interval, repetitions, next_review


# ── File Parsers ──────────────────────────────────────────────────────────────

def parse_pdf(file_bytes: bytes) -> str:
    """Extract text from PDF using PyMuPDF."""
    import fitz
    doc = fitz.open(stream=file_bytes, filetype="pdf")
    text = ""
    for page in doc:
        text += page.get_text()
    doc.close()
    return text.strip()


def parse_docx(file_bytes: bytes) -> str:
    """Extract text from DOCX using python-docx."""
    from docx import Document
    doc = Document(io.BytesIO(file_bytes))
    return "\n".join(p.text for p in doc.paragraphs if p.text.strip())


def parse_file(file_bytes: bytes, filename: str) -> str:
    """Auto-detect file type and extract text."""
    fname = filename.lower()
    if fname.endswith(".pdf"):
        return parse_pdf(file_bytes)
    elif fname.endswith(".docx"):
        return parse_docx(file_bytes)
    elif fname.endswith(".txt"):
        return file_bytes.decode("utf-8", errors="ignore")
    else:
        raise ValueError(f"Непідтримуваний формат файлу: {filename}")
