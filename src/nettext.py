# -*- coding: utf-8 -*-
"""Сеть для знаний Raven: страница → текст, YouTube → описание.

Порт fetch_url_text/html_to_text из RAVEN OS v9.5 (raven_server.py).
yt-dlp опционален — без него честная ошибка-подсказка.
"""
import html
import json
import re
import urllib.request

UA = "RavenOS/1.0 (personal assistant; local)"
MAX_BYTES = 3_000_000
MAX_CHARS = 60_000

_SCRIPT_RE = re.compile(r"<(script|style|noscript|svg|head)[\s\S]*?</\1>", re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t]+")
_NL_RE = re.compile(r"\n{3,}")


def html_to_text(page: str) -> str:
    page = _SCRIPT_RE.sub(" ", page)
    # разрывы строк для блочных тегов
    page = re.sub(r"</(p|div|li|h[1-6]|tr|section|article|blockquote)>", "\n", page, flags=re.I)
    page = re.sub(r"<(br|hr)\s*/?>", "\n", page, flags=re.I)
    page = _TAG_RE.sub(" ", page)
    page = html.unescape(page)
    page = _WS_RE.sub(" ", page)
    page = _NL_RE.sub("\n\n", page)
    return page.strip()


def fetch_url_text(url: str, limit: int = MAX_CHARS) -> dict:
    """Страница или YouTube → {title, url, text} или {error}."""
    url = (url or "").strip()
    if not re.match(r"^https?://", url):
        return {"error": "нужен http(s)-адрес"}

    if re.search(r"(youtube\.com/watch|youtu\.be/)", url):
        return youtube_meta(url)

    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read(MAX_BYTES)
            ctype = r.headers.get("Content-Type", "")
            final_url = r.geturl()
        if "html" not in ctype and not raw[:200].lower().startswith(b"<!doctype"):
            # не-html (текст/пdf-сырец) — отдаём как есть, если текст
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                return {"error": "страница не текстовая (возможно, файл)"}
        else:
            text = html_to_text(raw.decode("utf-8", "replace"))
        title = ""
        m = re.search(r"<title[^>]*>([^<]+)</title>", raw.decode("utf-8", "replace"),
                      re.I)
        if m:
            title = html.unescape(m.group(1)).strip()
        return {"title": title or final_url, "url": final_url,
                "text": text[:limit]}
    except Exception as e:
        return {"error": str(e)}


def youtube_meta(url: str) -> dict:
    """Метаданные и описание видео через yt-dlp (опционально)."""
    import shutil
    import subprocess
    ytdlp = shutil.which("yt-dlp")
    if not ytdlp:
        return {"error": "yt-dlp не установлен (pip install yt-dlp) — "
                         "описание YouTube недоступно"}
    try:
        out = subprocess.run(
            [ytdlp, "-J", "--no-warnings", url],
            capture_output=True, timeout=60, creationflags=0x08000000)
        obj = json.loads(out.stdout.decode("utf-8", "ignore"))
        desc = (obj.get("description") or "")[:limit_chars()]
        return {"title": obj.get("title") or url, "url": url, "text": desc}
    except Exception as e:
        return {"error": f"yt-dlp: {e}"}


def limit_chars():
    return MAX_CHARS
