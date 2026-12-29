from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3

from src.schemas import CrossRefSnippet, IndexedFileInfo, QuickBotConfig
from src.security import APP_DATA_DIR, CUSTOM_BOTS_DIR, DB_PATH, PathGuard

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")
_BOT_ID_RE = re.compile(r"[^a-z0-9_-]+")


def sanitize_fts_query(query: str) -> str:
    tokens = [t.lower() for t in _TOKEN_RE.findall(query or "") if len(t) >= 2]
    unique = list(dict.fromkeys(tokens))[:10]
    if not unique:
        return ""
    return " OR ".join(f'"{t}"*' for t in unique)


def _slugify_bot_id(value: str) -> str:
    slug = _BOT_ID_RE.sub("_", value.strip().lower()).strip("_")
    return slug or "custom_bot"


class ModAgentDB:
    def __init__(
        self,
        db_path: Path = DB_PATH,
        custom_bots_dir: Path = CUSTOM_BOTS_DIR,
        app_data_dir: Path = APP_DATA_DIR,
    ) -> None:
        self.guard = PathGuard(app_data_dir=app_data_dir)
        self.db_path = self.guard.assert_app_data(db_path)
        self.custom_bots_dir = self.guard.assert_app_data(custom_bots_dir)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.custom_bots_dir.mkdir(parents=True, exist_ok=True)
        self._init_schema()
        self._sync_custom_bots_from_disk()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS indexed_files (
                    mod_path TEXT NOT NULL,
                    rel_path TEXT NOT NULL,
                    file_hash TEXT NOT NULL,
                    category TEXT NOT NULL,
                    week_num INTEGER,
                    language TEXT,
                    title TEXT NOT NULL,
                    char_count INTEGER NOT NULL,
                    ext TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (mod_path, rel_path)
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS file_chunks_fts USING fts5(
                    mod_path UNINDEXED,
                    rel_path,
                    category,
                    chunk_idx UNINDEXED,
                    content
                );

                CREATE TABLE IF NOT EXISTS run_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mod_path TEXT NOT NULL,
                    run_name TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    bots_run TEXT NOT NULL,
                    estimated_tokens INTEGER NOT NULL,
                    outputs TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS custom_bots (
                    bot_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    config_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )

    def get_indexed_map(self, mod_path: str) -> dict[str, str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT rel_path, file_hash FROM indexed_files WHERE mod_path = ?",
                (mod_path,),
            ).fetchall()
        return {row["rel_path"]: row["file_hash"] for row in rows}

    def upsert_file_and_chunks(
        self,
        mod_path: str,
        info: IndexedFileInfo,
        file_hash: str,
        chunks: list[str],
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO indexed_files (
                    mod_path, rel_path, file_hash, category, week_num,
                    language, title, char_count, ext, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(mod_path, rel_path) DO UPDATE SET
                    file_hash = excluded.file_hash,
                    category = excluded.category,
                    week_num = excluded.week_num,
                    language = excluded.language,
                    title = excluded.title,
                    char_count = excluded.char_count,
                    ext = excluded.ext,
                    updated_at = excluded.updated_at
                """,
                (
                    mod_path,
                    info.rel_path,
                    file_hash,
                    info.category,
                    info.week_num,
                    info.language,
                    info.title,
                    info.char_count,
                    info.ext,
                    now,
                ),
            )
            conn.execute(
                "DELETE FROM file_chunks_fts WHERE mod_path = ? AND rel_path = ?",
                (mod_path, info.rel_path),
            )
            if chunks:
                conn.executemany(
                    """
                    INSERT INTO file_chunks_fts (mod_path, rel_path, category, chunk_idx, content)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    [(mod_path, info.rel_path, info.category, idx, text) for idx, text in enumerate(chunks)],
                )

    def prune_deleted_files(self, mod_path: str, active_rel_paths: set[str]) -> int:
        existing = set(self.get_indexed_map(mod_path).keys())
        stale = existing - active_rel_paths
        if not stale:
            return 0
        with self._connect() as conn:
            for rel_path in stale:
                conn.execute(
                    "DELETE FROM indexed_files WHERE mod_path = ? AND rel_path = ?",
                    (mod_path, rel_path),
                )
                conn.execute(
                    "DELETE FROM file_chunks_fts WHERE mod_path = ? AND rel_path = ?",
                    (mod_path, rel_path),
                )
        return len(stale)

    def list_indexed_files(self, mod_path: str) -> list[IndexedFileInfo]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT rel_path, category, week_num, language, title, char_count, ext
                FROM indexed_files
                WHERE mod_path = ?
                ORDER BY COALESCE(week_num, 999), rel_path
                """,
                (mod_path,),
            ).fetchall()
        return [IndexedFileInfo(**dict(row)) for row in rows]

    def get_chunks_for_files(self, mod_path: str, rel_paths: list[str]) -> dict[str, list[str]]:
        if not rel_paths:
            return {}
        placeholders = ",".join("?" for _ in rel_paths)
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT rel_path, chunk_idx, content
                FROM file_chunks_fts
                WHERE mod_path = ? AND rel_path IN ({placeholders})
                ORDER BY rel_path, chunk_idx
                """,
                [mod_path, *rel_paths],
            ).fetchall()
        grouped: dict[str, list[str]] = {}
        for row in rows:
            grouped.setdefault(row["rel_path"], []).append(row["content"])
        return grouped

    def search_fts(
        self,
        mod_path: str,
        query: str,
        exclude_paths: set[str] | None = None,
        categories: set[str] | None = None,
        limit: int = 8,
    ) -> list[CrossRefSnippet]:
        fts_query = sanitize_fts_query(query)
        if not fts_query:
            return []
        excluded = exclude_paths or set()
        fetch_limit = max(limit * 4, 24)
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT rel_path, category,
                           snippet(file_chunks_fts, 4, '', '', ' ... ', 48) AS snip,
                           content
                    FROM file_chunks_fts
                    WHERE file_chunks_fts MATCH ? AND mod_path = ?
                    ORDER BY bm25(file_chunks_fts)
                    LIMIT ?
                    """,
                    (fts_query, mod_path, fetch_limit),
                ).fetchall()
        except sqlite3.OperationalError:
            return []

        results: list[CrossRefSnippet] = []
        seen: set[tuple[str, str]] = set()
        for row in rows:
            rel_path = row["rel_path"]
            cat = row["category"]
            if rel_path in excluded:
                continue
            if categories and cat not in categories:
                continue
            text = (row["snip"] or row["content"][:400]).strip()
            key = (rel_path, text[:80])
            if key in seen:
                continue
            seen.add(key)
            results.append(CrossRefSnippet(rel_path=rel_path, category=cat, query=query, snippet=text))
            if len(results) >= limit:
                break
        return results

    def get_known_run_names(self, mod_path: str) -> set[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT run_name FROM run_history WHERE mod_path = ?",
                (mod_path,),
            ).fetchall()
        return {row["run_name"] for row in rows if row["run_name"]}

    def save_run_history(
        self,
        mod_path: str,
        run_name: str,
        prompt: str,
        bots_run: list[str],
        estimated_tokens: int,
        outputs: list[str],
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO run_history (mod_path, run_name, prompt, bots_run, estimated_tokens, outputs, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (mod_path, run_name, prompt, json.dumps(bots_run), estimated_tokens, json.dumps(outputs), now),
            )

    def list_run_history(self, mod_path: str | None = None, limit: int = 20) -> list[dict]:
        with self._connect() as conn:
            if mod_path:
                rows = conn.execute(
                    "SELECT * FROM run_history WHERE mod_path = ? ORDER BY id DESC LIMIT ?",
                    (mod_path, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM run_history ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            item["bots_run"] = json.loads(item["bots_run"])
            item["outputs"] = json.loads(item["outputs"])
            items.append(item)
        return items

    def _bot_json_path(self, bot_id: str) -> Path:
        safe_id = _slugify_bot_id(bot_id)
        return self.guard.assert_app_data(self.custom_bots_dir / f"{safe_id}.json")

    def _sync_custom_bots_from_disk(self) -> None:
        for json_file in sorted(self.custom_bots_dir.glob("*.json")):
            safe_file = self.guard.assert_app_data(json_file)
            raw = safe_file.read_text(encoding="utf-8")
            bot = QuickBotConfig.model_validate_json(raw)
            now = datetime.now(timezone.utc).isoformat()
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO custom_bots (bot_id, name, description, scope, config_json, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(bot_id) DO UPDATE SET
                        name = excluded.name,
                        description = excluded.description,
                        scope = excluded.scope,
                        config_json = excluded.config_json,
                        updated_at = excluded.updated_at
                    """,
                    (bot.bot_id, bot.name, bot.description, bot.scope, bot.model_dump_json(), now),
                )

    def upsert_custom_bot(self, bot: QuickBotConfig) -> QuickBotConfig:
        clean_id = _slugify_bot_id(bot.bot_id)
        clean_bot = bot.model_copy(update={"bot_id": clean_id})
        payload = clean_bot.model_dump_json(indent=2)
        self.guard.write_text(self._bot_json_path(clean_id), payload)
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO custom_bots (bot_id, name, description, scope, config_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(bot_id) DO UPDATE SET
                    name = excluded.name,
                    description = excluded.description,
                    scope = excluded.scope,
                    config_json = excluded.config_json,
                    updated_at = excluded.updated_at
                """,
                (clean_bot.bot_id, clean_bot.name, clean_bot.description, clean_bot.scope, payload, now),
            )
        return clean_bot

    def list_custom_bots(self, mod_path: str | None = None) -> list[QuickBotConfig]:
        with self._connect() as conn:
            if mod_path:
                rows = conn.execute(
                    "SELECT config_json FROM custom_bots WHERE scope = 'global' OR scope = ? ORDER BY name",
                    (mod_path,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT config_json FROM custom_bots ORDER BY name").fetchall()
        return [QuickBotConfig.model_validate_json(row["config_json"]) for row in rows]

    def get_custom_bot(self, bot_id: str) -> QuickBotConfig | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT config_json FROM custom_bots WHERE bot_id = ?",
                (_slugify_bot_id(bot_id),),
            ).fetchone()
        if row is None:
            return None
        return QuickBotConfig.model_validate_json(row["config_json"])

    def delete_custom_bot(self, bot_id: str) -> bool:
        clean_id = _slugify_bot_id(bot_id)
        json_path = self._bot_json_path(clean_id)
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM custom_bots WHERE bot_id = ?", (clean_id,))
        deleted = cur.rowcount > 0
        if json_path.exists():
            json_path.unlink()
            deleted = True
        return deleted
