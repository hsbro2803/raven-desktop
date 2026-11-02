# -*- coding: utf-8 -*-
"""Протокол артефактов и настроения I.R.

Порт src/lib/raven-artifacts.ts из «Raven Web (единый)»: mood-теги, mem-теги,
fenced-блоки file:/scene3d/melody. Бэкенд разбирает ответ модели, сохраняет
артефакты в data/artifacts/<cid>/ и возвращает чистый текст с маркерами
⟦art:name⟧, которые UI превращает в интерактивные карточки.
"""
import re
from dataclasses import dataclass, field
from pathlib import Path

MOOD_META = {
    "calm":        {"label": "спокоен",        "eye": "#FFB27A", "glow": "rgba(255,107,44,0.45)"},
    "focused":     {"label": "сосредоточен",   "eye": "#FF6B2C", "glow": "rgba(255,107,44,0.65)"},
    "excited":     {"label": "в огне",         "eye": "#FFD166", "glow": "rgba(255,209,102,0.6)"},
    "mischievous": {"label": "хитрый блеск",   "eye": "#C77DFF", "glow": "rgba(199,125,255,0.5)"},
    "sleepy":      {"label": "дремлет",        "eye": "#8A8A8A", "glow": "rgba(138,138,138,0.35)"},
}

LANG_MAP = {
    "js": "javascript", "mjs": "javascript", "ts": "typescript", "tsx": "tsx",
    "jsx": "jsx", "py": "python", "rb": "ruby", "go": "go", "rs": "rust",
    "sh": "bash", "bash": "bash", "json": "json", "html": "html", "css": "css",
    "md": "markdown", "yml": "yaml", "yaml": "yaml", "sql": "sql", "c": "c",
    "cpp": "cpp", "h": "cpp", "cs": "csharp", "java": "java", "kt": "kotlin",
    "php": "php", "swift": "swift", "toml": "toml", "txt": "text",
}


def guess_language(name: str) -> str:
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return LANG_MAP.get(ext, "text")


@dataclass
class Artifact:
    name: str
    kind: str  # file | scene3d | melody
    content: str
    language: str = field(default="text")


@dataclass
class ParsedReply:
    text: str
    mood: str
    memories: list
    artifacts: list


_FENCE_RE = re.compile(r"```(file:|scene3d|melody|svg:|html:|mermaid|chart)[ \t]*"
                       r"([^\n`]*)\n([\s\S]*?)```")
_MEM_RE = re.compile(r"<<mem:\s*(fact|preference|project)\s*\|\s*([^>]+?)>>")


def parse_raven_reply(raw: str) -> ParsedReply:
    text = raw or ""

    # 1) настроение
    mood = "calm"
    m = re.search(r"<<mood:\s*([a-z]+)\s*>>", text, re.IGNORECASE)
    if m and m.group(1).lower() in MOOD_META:
        mood = m.group(1).lower()
    text = re.sub(r"<<mood:[^>]*>>", "", text, flags=re.IGNORECASE)

    # 2) память (модельные теги)
    memories = [mm.group(2).strip() for mm in _MEM_RE.finditer(text) if mm.group(2).strip()]
    text = re.sub(r"<<mem:[^>]*>>", "", text, flags=re.IGNORECASE)

    # 3) артефакты
    artifacts = []
    blocks = list(_FENCE_RE.finditer(text))
    used_names = set()
    for i, f in enumerate(blocks):
        sig, tail, body = f.group(1), f.group(2).strip(), f.group(3).rstrip()
        if sig == "file:":
            kind = "file"
            name = tail or "file.txt"
            name = re.sub(r'[\\/:*?"<>|]', "-", name)
            if not re.search(r"\.[A-Za-z0-9]{1,8}$", name):
                name += ".txt"
        elif sig == "scene3d":
            kind = "scene3d"
            name = tail or "scene.js"
            if not re.search(r"\.[A-Za-z0-9]{1,8}$", name):
                name += ".js"
        elif sig == "svg:":
            kind = "svg"
            name = tail or "figure.svg"
            name = re.sub(r'[\\/:*?"<>|]', "-", name)
            if not re.search(r"\.[A-Za-z0-9]{1,8}$", name):
                name += ".svg"
        elif sig == "html:":
            kind = "html"
            name = tail or "page.html"
            name = re.sub(r'[\\/:*?"<>|]', "-", name)
            if not re.search(r"\.[A-Za-z0-9]{1,8}$", name):
                name += ".html"
        elif sig == "mermaid":
            kind = "mermaid"
            tail = tail[1:] if tail.startswith(":") else tail
            name = tail or "diagram.mmd"
            if not re.search(r"\.[A-Za-z0-9]{1,8}$", name):
                name += ".mmd"
        else:
            kind = "chart" if sig == "chart" else "melody"
            dflt = "chart.json" if sig == "chart" else "melody.json"
            tail = tail[1:] if tail.startswith(":") else tail
            name = tail or dflt
            if not re.search(r"\.[A-Za-z0-9]{1,8}$", name):
                name += ".json"
        if name in used_names:
            stem, dot, ext = name.rpartition(".")
            name = f"{stem or name}-{i + 1}{dot}{ext}" if dot else f"{name}-{i + 1}"
        used_names.add(name)
        artifacts.append(Artifact(
            name=name, kind=kind, content=body,
            language=guess_language(name) if kind == "file" else kind,
        ))

    # 4) вырезаем блоки, вставляем маркеры
    idx = 0
    def _sub(_m):
        nonlocal idx
        marker = f"⟦art:{artifacts[idx].name}⟧"
        idx += 1
        return marker
    text = _FENCE_RE.sub(_sub, text)

    # 5) косметика
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return ParsedReply(text=text, mood=mood, memories=memories, artifacts=artifacts)


def save_artifacts(artifacts, out_dir: Path):
    """Сохраняет артефакты, возвращает список с url. Валидные имена уже гарантированы."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    result = []
    for a in artifacts:
        path = out_dir / a.name
        path.write_text(a.content, "utf-8")
        result.append({
            "name": a.name, "kind": a.kind, "language": a.language,
            "size": len(a.content.encode("utf-8")),
            "url": "",  # заполняет бэкенд с известным cid
        })
    return result


def strip_for_speech(md: str) -> str:
    """Подготовка текста к озвучке: убрать маркеры и markdown (порт stripForSpeech)."""
    s = md or ""
    s = re.sub(r"⟦art:[^\]⟧]+⟧", " ", s)
    s = re.sub(r"```[\s\S]*?```", " ", s)
    s = re.sub(r"`([^`]+)`", r"\1", s)
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"^#{1,6}\s+", "", s, flags=re.MULTILINE)
    s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
    s = re.sub(r"\*([^*]+)\*", r"\1", s)
    s = re.sub(r"[*_~>|]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:950]
