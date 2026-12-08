"""The authored body of knowledge: ship manual and casualty procedures (fictional)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

DIR = Path(__file__).parent
_HEADER = re.compile(r"^#\s*([A-Z]+-\d+):\s*(.+)$")


@dataclass(frozen=True)
class Procedure:
    id: str
    title: str
    keywords: tuple[str, ...]
    text: str


def _load() -> dict[str, Procedure]:
    procedures: dict[str, Procedure] = {}
    for path in sorted(DIR.glob("*.md")):
        if path.name == "ship.md":
            continue
        current: list[str] = []
        for line in path.read_text(encoding="utf-8").splitlines() + ["# END-0: end"]:
            if _HEADER.match(line) and current:
                head = _HEADER.match(current[0])
                body = current[1:]
                keywords: tuple[str, ...] = ()
                if body and body[0].lower().startswith("keywords:"):
                    keywords = tuple(
                        k.strip().lower() for k in body[0].split(":", 1)[1].split(",") if k.strip()
                    )
                    body = body[1:]
                proc = Procedure(head.group(1), head.group(2).strip(), keywords, "\n".join(body).strip())
                procedures[proc.id] = proc
                current = []
            current.append(line)
    return procedures


PROCEDURES = _load()


def find_procedure(query: str) -> Procedure | None:
    """Find a procedure by id ('FIRE-01') or by free text ('smoke in the galley')."""
    q = (query or "").strip().lower()
    if not q:
        return None
    for proc in PROCEDURES.values():
        if q == proc.id.lower():
            return proc
    words = set(re.findall(r"[a-z0-9]+", q))
    best, best_score = None, 0
    for proc in PROCEDURES.values():
        score = 0
        for keyword in proc.keywords:
            if " " in keyword:
                score += 2 if keyword in q else 0
            elif keyword in words:
                score += 2
        score += sum(1 for w in re.findall(r"[a-z0-9]+", proc.title.lower()) if w in words and len(w) > 3)
        if score > best_score:
            best, best_score = proc, score
    return best


def procedure_index() -> str:
    return "\n".join(f"- {p.id}: {p.title}" for p in PROCEDURES.values())


def system_prompt() -> str:
    manual = (DIR / "ship.md").read_text(encoding="utf-8")
    return manual.replace("{procedure_index}", procedure_index())
