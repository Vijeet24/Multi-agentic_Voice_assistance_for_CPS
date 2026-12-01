"""Read an agent's folder and keep the passages that match the question."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path

from multi_agent.paths import agent_data_dir

TOKEN = re.compile(r"[a-z0-9]+")
STOPWORDS = {
    "the", "and", "for", "are", "how", "what", "which", "does", "with", "from", "this",
    "that", "can", "you", "lab", "into", "use", "used", "via", "its", "all", "any", "about",
    "there", "where", "when", "who", "why", "tell", "show", "give", "explain", "please",
}
# Numbered headings such as "11. Running Tests" or "3.6 RFID Sensors (S10, S13):".
# Headings put a space after the number; numbered procedure steps use a tab, so they stay inside
# their section.
HEADING = re.compile(r"^ ?\d+(?:\. ?\d+)*\.? (?=[A-Z])", re.MULTILINE)


def _stem(word: str) -> str:
    for suffix in ("ing", "es", "ed", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    return word


def _words(text: str) -> list[str]:
    return [_stem(t) for t in TOKEN.findall(text.lower()) if len(t) > 2 and t not in STOPWORDS]


def _tokens(text: str) -> set[str]:
    return set(_words(text))


def _sections(document: str) -> list[str]:
    starts = [match.start() for match in HEADING.finditer(document)]
    if len(starts) < 3:
        return [part.strip() for part in re.split(r"\n\s*\n", document) if part.strip()]
    bounds = [0, *starts, len(document)]
    parts = [document[a:b].strip() for a, b in zip(bounds, bounds[1:])]
    return [part for part in parts if part]


def _score(question_tokens: set[str], section: str) -> float:
    words = TOKEN.findall(section.lower())
    heading = set(TOKEN.findall(section.split("\n", 1)[0].lower()))
    hits = sum(1 for word in words if word in question_tokens)
    distinct = len(question_tokens & set(words))
    return distinct * 3 + min(hits, 12) + 4 * len(question_tokens & heading)


def read_text(agent_id: str, filename: str) -> str:
    path = agent_data_dir(agent_id) / filename
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8")


def relevant_paragraphs(question: str, document: str, limit: int = 3) -> list[str]:
    question_tokens = _tokens(question)
    sections = _sections(document)
    if not sections:
        return []
    ranked = sorted(sections, key=lambda section: _score(question_tokens, section), reverse=True)
    chosen = [section for section in ranked if question_tokens & _tokens(section)]
    picked = (chosen or ranked)[:limit]
    # Keep document order so procedures read naturally.
    return sorted(picked, key=sections.index)


def read_json(agent_id: str, filename: str) -> dict:
    path = agent_data_dir(agent_id) / filename
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def read_csv_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def matching_history(question: str, limit: int = 12) -> list[dict[str, str]]:
    rows = read_csv_rows(agent_data_dir("historical") / "historical_data.csv")
    tokens = _tokens(question)
    if not tokens:
        return rows[-limit:]

    def score(row: dict[str, str]) -> int:
        blob = " ".join(row.values()).lower()
        return sum(1 for token in tokens if token in blob)

    ranked = [row for row in rows if score(row) > 0]
    chosen = ranked or rows
    return chosen[-limit:]
