# -*- coding: utf-8 -*-
"""База знаний Raven (волна 2): документы → чанки → поиск.

Два поисковых бэкенда:
  1. FTS5 (всегда доступен) — ключевые слова.
  2. Семантика на эмбеддингах — если в app/embedding-models/*.gguf лежит
     embedding-модель (например multilingual-e5-small): отдельный llama-server
     на порту 8769 с флагом --embedding.

Хранение — SQLite рядом с основной базой (WAL разрешает параллель).
Паттерн RAG — из awesome-llm-apps (rag_tutorials), хранение своё.
"""
import json
import logging
import re
import secrets
import sqlite3
import threading
import time
import urllib.request
from pathlib import Path

EMBED_PORT = 8769
CHUNK_SIZE = 800
CHUNK_OVERLAP = 120
MAX_DOCS = 500

SCHEMA = """
CREATE TABLE IF NOT EXISTS knowledge_docs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    size INTEGER NOT NULL DEFAULT 0,
    chunks INTEGER NOT NULL DEFAULT 0,
    added_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS knowledge_chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL,
    idx INTEGER NOT NULL,
    text TEXT NOT NULL,
    embedding BLOB,
    FOREIGN KEY (doc_id) REFERENCES knowledge_docs (id) ON DELETE CASCADE
);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    text, content='knowledge_chunks', content_rowid='rowid'
);
CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON knowledge_chunks BEGIN
    INSERT INTO chunks_fts(rowid, text) VALUES (new.rowid, new.text);
END;
CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON knowledge_chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES ('delete', old.rowid, old.text);
END;
CREATE TABLE IF NOT EXISTS knowledge_meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


def chunk_text(text: str, size=CHUNK_SIZE, overlap=CHUNK_OVERLAP):
    """Разбивка по абзацам с перекрытием."""
    text = re.sub(r"\r\n", "\n", text).strip()
    if len(text) <= size:
        return [text] if text else []
    chunks = []
    start = 0
    n = len(text)
    while start < n:
        end = min(start + size, n)
        if end < n:
            # рвём по последнему переносу строки в окне
            cut = text.rfind("\n", start + size - 200, end)
            if cut > start + 100:
                end = cut
        part = text[start:end].strip()
        if part:
            chunks.append(part)
        if end >= n:
            break
        start = max(end - overlap, start + 1)
    return chunks


def find_free_port(start: int, tries: int = 30) -> int:
    import socket
    for p in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    return start


class EmbeddingServer:
    """Мини-сервер эмбеддингов (llama-server --embedding) — опциональный."""

    def __init__(self, llama_dir: Path, model_path: Path, port=None):
        self.exe = (Path(llama_dir) / "vulkan" / "llama-server.exe")
        if not self.exe.exists():
            self.exe = Path(llama_dir) / "cuda" / "llama-server.exe"
        self.exe = self.exe.resolve()
        self.model = Path(model_path).resolve()
        self.port = port or find_free_port(EMBED_PORT)
        self.api_key = secrets.token_urlsafe(24)
        self.proc = None

    def _headers(self):
        return {"Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}"}

    def start(self, timeout=120):
        if not self.exe.exists() or not self.model.exists():
            return False
        try:
            import subprocess
            flags = 0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
            self.proc = subprocess.Popen(
                [str(self.exe), "-m", str(self.model), "--host", "127.0.0.1",
                 "--port", str(self.port), "--embedding", "-c", "2048",
                 "-ngl", "99", "--threads", "2", "--no-webui",
                 "--api-key", self.api_key],
                stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
                creationflags=flags, cwd=str(self.exe.parent),
            )
        except Exception:
            return False
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                return False
            try:
                with urllib.request.urlopen(
                        f"http://127.0.0.1:{self.port}/health", timeout=2) as r:
                    if r.status == 200:
                        return True
            except Exception:
                time.sleep(0.5)
        self.stop()
        return False

    def stop(self):
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
            except Exception:
                pass
        self.proc = None


class Knowledge:
    def __init__(self, db_path: Path, llama_dir: Path, embed_dir: Path, e5_prefixes=None):
        self.db_path = Path(db_path)
        self._conn = self._open()
        self._conn.commit()
        self._lock = threading.Lock()
        self.embed_server = None
        # кэш семантического индекса: (key, ids, texts, docs, matrix|None);
        # без него каждый запрос перечитывал все чанки и распаковывал векторы
        self._sem_cache = None
        self.e5_query = (e5_prefixes or [False])[0]
        self.e5_passage = (e5_prefixes or [False, False])[1]
        self._try_start_embeddings(llama_dir, embed_dir)
        self._check_embedder_version()

    def _invalidate_sem_cache(self):
        self._sem_cache = None

    def _open(self):
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.executescript(SCHEMA)
        return conn

    # ---------- версия эмбеддера ----------
    def _check_embedder_version(self):
        """Смена embedding-модели -> сброс векторов и фоновая переиндексация."""
        try:
            if not self.semantic:
                return
            cur = self.embed_server.model.name + ":" + str(self.embed_server.model.stat().st_size)
            row = self._conn.execute(
                "SELECT value FROM knowledge_meta WHERE key='embedder'").fetchone()
            stored = row[0] if row else None
            if stored == cur:
                return
            n = self._conn.execute("SELECT COUNT(*) FROM knowledge_chunks").fetchone()[0]
            self._conn.execute("UPDATE knowledge_chunks SET embedding=NULL")
            self._conn.execute(
                "INSERT INTO knowledge_meta (key, value) VALUES ('embedder', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (cur,))
            self._conn.commit()
            self._invalidate_sem_cache()
            if n:
                logging.getLogger("raven.knowledge").info(
                    "эмбеддер сменился (%s -> %s), переиндексирую %d чанков…",
                    stored, cur, n)
                threading.Thread(target=self._reindex_all, daemon=True).start()
        except Exception as e:
            logging.getLogger("raven.knowledge").warning(
                "не удалось сверить версию эмбеддера: %s", e)

    def _reindex_all(self):
        try:
            rows = self._conn.execute(
                "SELECT id, text FROM knowledge_chunks WHERE embedding IS NULL"
            ).fetchall()
            for i in range(0, len(rows), 32):
                batch = rows[i:i + 32]
                vecs = self._embed([r[1] for r in batch], is_query=False)
                for (cid, _t), v in zip(batch, vecs):
                    self._conn.execute(
                        "UPDATE knowledge_chunks SET embedding=? WHERE id=?",
                        (self._pack(v), cid))
                self._conn.commit()
            self._invalidate_sem_cache()
            logging.getLogger("raven.knowledge").info(
                "переиндексация готова: %d чанков", len(rows))
        except Exception as e:
            logging.getLogger("raven.knowledge").warning(
                "переиндексация не удалась: %s", e)

    # ---------- эмбеддинги ----------
    def _try_start_embeddings(self, llama_dir, embed_dir):
        try:
            ggufs = sorted(Path(embed_dir).glob("*.gguf")) if Path(embed_dir).exists() else []
            if not ggufs:
                return
            name = ggufs[0].name.lower()
            self.e5_query = "e5" in name
            self.e5_passage = self.e5_query
            self.embed_server = EmbeddingServer(llama_dir, ggufs[0])
            if not self.embed_server.start():
                self.embed_server = None
        except Exception:
            self.embed_server = None

    @property
    def semantic(self) -> bool:
        return self.embed_server is not None

    def _embed(self, texts, is_query=False):
        prefix = "query: " if (is_query and self.e5_query) else \
                 ("passage: " if self.e5_passage else "")
        payload = json.dumps({"input": [prefix + t for t in texts]}).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.embed_server.port}/v1/embeddings",
            data=payload, headers=self.embed_server._headers(), method="POST")
        with urllib.request.urlopen(req, timeout=120) as r:
            obj = json.loads(r.read())
        return [d["embedding"] for d in obj["data"]]

    @staticmethod
    def _pack(vec):
        import struct
        return struct.pack(f"{len(vec)}f", *vec)

    @staticmethod
    def _unpack(blob):
        import struct
        n = len(blob) // 4
        return list(struct.unpack(f"{n}f", blob))

    # ---------- документы ----------
    def add_document(self, name: str, text: str) -> dict:
        chunks = chunk_text(text)
        if not chunks:
            return {"id": 0, "name": name, "chunks": 0}
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO knowledge_docs (name, size, chunks, added_at) VALUES (?,?,?,?)",
                (name, len(text), len(chunks), time.time()),
            )
            doc_id = cur.lastrowid
            vectors = None
            if self.semantic:
                try:
                    vectors = self._embed(chunks, is_query=False)
                except Exception:
                    vectors = None
            for i, ch in enumerate(chunks):
                emb = self._pack(vectors[i]) if vectors else None
                self._conn.execute(
                    "INSERT INTO knowledge_chunks (doc_id, idx, text, embedding) VALUES (?,?,?,?)",
                    (doc_id, i, ch, emb),
                )
            self._conn.commit()
            self._invalidate_sem_cache()
        return {"id": doc_id, "name": name, "chunks": len(chunks)}

    def doc_text(self, doc_id: int) -> str:
        """Полный текст документа (для SRS-вопросов)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT text FROM knowledge_chunks WHERE doc_id=? "
                "ORDER BY idx", (doc_id,)).fetchall()
        return chr(10).join(r[0] for r in rows)

    def find_document(self, name):
        """id документа по точному имени (дедупликация ingest_folder) или None."""
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM knowledge_docs WHERE name=?", (name,)).fetchone()
        return row[0] if row else None

    def list_documents(self):
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, name, size, chunks, added_at FROM knowledge_docs "
                "ORDER BY added_at DESC"
            ).fetchall()
        return [{"id": r[0], "name": r[1], "size": r[2], "chunks": r[3],
                 "added_at": r[4]} for r in rows]

    def delete_document(self, doc_id):
        with self._lock:
            self._conn.execute("DELETE FROM knowledge_chunks WHERE doc_id=?", (doc_id,))
            self._conn.execute("DELETE FROM knowledge_docs WHERE id=?", (doc_id,))
            self._conn.commit()
            self._invalidate_sem_cache()

    def doc_count(self):
        with self._lock:
            r = self._conn.execute("SELECT COUNT(*), COALESCE(SUM(chunks),0) FROM knowledge_docs").fetchone()
        return {"docs": r[0], "chunks": r[1]}

    # ---------- поиск ----------
    def _fts(self, query, top_k):
        # FTS5: берём слова, экранируем кавычки
        terms = [t for t in re.findall(r"\w{3,}", query)][:12]
        if not terms:
            return []
        match = " OR ".join(f'"{t}"' for t in terms)
        try:
            rows = self._conn.execute(
                "SELECT c.id, c.text, d.name, bm25(chunks_fts) FROM chunks_fts f "
                "JOIN knowledge_chunks c ON c.rowid = f.rowid "
                "JOIN knowledge_docs d ON d.id = c.doc_id "
                "WHERE chunks_fts MATCH ? ORDER BY bm25(chunks_fts) LIMIT ?",
                (match, top_k),
            ).fetchall()
        except Exception:
            return []
        scores = [max(0.0, 1.0 + (r[3] / 10.0)) for r in rows]  # bm25 отрицательный
        return [{"id": r[0], "text": r[1], "doc": r[2], "score": round(s, 2)}
                for r, s in zip(rows, scores)]

    def _semantic_index(self):
        """
        Строки для семантического поиска + матрица нормализованных векторов
        (numpy, если есть). Кэш по (количеству чанков, последнему id):
        раньше каждый запрос перечитывал таблицу и распаковывал каждый вектор
        структурой в чистом Python.
        Возврат (key, ids, texts, docs, matrix) — matrix None, если numpy нет.
        """
        rows = self._conn.execute(
            "SELECT c.id, c.text, d.name, c.embedding FROM knowledge_chunks c "
            "JOIN knowledge_docs d ON d.id = c.doc_id "
            "WHERE c.embedding IS NOT NULL ORDER BY c.rowid"
        ).fetchall()
        key = (len(rows), rows[-1][0] if rows else 0)
        if self._sem_cache is not None and self._sem_cache[0] == key:
            return self._sem_cache
        ids = [r[0] for r in rows]
        texts = [r[1] for r in rows]
        docs = [r[2] for r in rows]
        mat = None
        if rows:
            try:
                import numpy as np
                blob = b"".join(r[3] for r in rows)
                mat = np.frombuffer(blob, dtype=np.float32) \
                        .reshape(len(rows), -1).copy()
                norms = np.linalg.norm(mat, axis=1)
                norms[norms == 0] = 1.0
                mat /= norms[:, None]
            except Exception:
                mat = None
        self._sem_cache = (key, ids, texts, docs, mat)
        return self._sem_cache

    def _semantic(self, query, top_k):
        try:
            qv = self._embed([query], is_query=True)[0]
        except Exception:
            return []
        _key, ids, texts, docs, mat = self._semantic_index()
        if not ids:
            return []
        if mat is None:
            return self._semantic_slow(qv, ids, texts, docs, top_k)
        import numpy as np
        q = np.asarray(qv, dtype=np.float32)
        qn = float(np.linalg.norm(q)) or 1.0
        scores = mat @ (q / qn)
        k = min(top_k, len(scores))
        if k < len(scores):
            part = np.argpartition(-scores, k - 1)[:k]
        else:
            part = np.arange(len(scores))
        part = part[np.argsort(-scores[part])]
        return [{"id": ids[i], "text": texts[i], "doc": docs[i],
                 "score": round(float(scores[i]), 3)}
                for i in part if scores[i] > 0.2]

    def _semantic_slow(self, qv, ids, texts, docs, top_k):
        """Чистый Python — путь без numpy (маленькие базы)."""
        scored = []
        qn = sum(x * x for x in qv) ** 0.5 or 1.0
        rows = self._conn.execute(
            "SELECT c.id, c.text, d.name, c.embedding FROM knowledge_chunks c "
            "JOIN knowledge_docs d ON d.id = c.doc_id "
            "WHERE c.embedding IS NOT NULL"
        ).fetchall()
        for r in rows:
            v = self._unpack(r[3])
            vn = sum(x * x for x in v) ** 0.5 or 1.0
            dot = sum(a * b for a, b in zip(qv, v))
            scored.append((dot / (qn * vn), r))
        scored.sort(key=lambda x: -x[0])
        return [{"id": r[0], "text": r[1], "doc": r[2],
                 "score": round(s, 3)} for s, r in scored[:top_k] if s > 0.2]

    def search(self, query, top_k=5):
        if self.semantic:
            hits = self._semantic(query, top_k)
            if hits:
                return hits
        return self._fts(query, top_k)

    def rank_memories(self, query, memories, top_k=10):
        """Сортировка фактов памяти по смыслу (если есть эмбеддинги)."""
        if not self.semantic or not memories:
            return memories
        try:
            texts = [m["content"] for m in memories]
            qv = self._embed([query], is_query=True)[0]
            mv = self._embed(texts, is_query=False)
            qn = sum(x * x for x in qv) ** 0.5 or 1.0
            scored = []
            for m, v in zip(memories, mv):
                vn = sum(x * x for x in v) ** 0.5 or 1.0
                dot = sum(a * b for a, b in zip(qv, v))
                scored.append((dot / (qn * vn), m))
            scored.sort(key=lambda x: -x[0])
            return [m for _, m in scored[:top_k]]
        except Exception:
            return memories

    def stop(self):
        if self.embed_server:
            self.embed_server.stop()


def fts_available() -> bool:
    try:
        c = sqlite3.connect(":memory:")
        c.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        c.close()
        return True
    except Exception:
        return False
