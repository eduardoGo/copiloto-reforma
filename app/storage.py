"""Persistência leve em SQLite para dossiês (dossie_state.json), branding e ativações beta isoladas por owner_id."""

from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import time
from typing import Optional

from app.models.dossie_state import DossieState, OfficeBranding

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "copiloto.db"


class Storage:
    def __init__(self, db_path: Optional[Path] = None) -> None:
        env_path = os.getenv("COPILOTO_DB_PATH")
        self.db_path = Path(db_path or env_path or DEFAULT_DB_PATH)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _table_exists(self, conn: sqlite3.Connection, name: str) -> bool:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?",
            (name,),
        ).fetchone()
        return row is not None

    def _column_names(self, conn: sqlite3.Connection, table_name: str) -> set[str]:
        rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
        return {str(r["name"]) for r in rows}

    def _init_db(self) -> None:
        with self._connect() as conn:
            if not self._table_exists(conn, "dossiers"):
                conn.execute(
                    """
                    CREATE TABLE dossiers (
                        owner_id TEXT NOT NULL DEFAULT 'local',
                        id TEXT NOT NULL,
                        case_template TEXT NOT NULL,
                        client_name TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        state_json TEXT NOT NULL,
                        PRIMARY KEY (owner_id, id)
                    )
                    """
                )
            elif "owner_id" not in self._column_names(conn, "dossiers"):
                conn.execute("ALTER TABLE dossiers RENAME TO dossiers_legacy")
                conn.execute(
                    """
                    CREATE TABLE dossiers (
                        owner_id TEXT NOT NULL DEFAULT 'local',
                        id TEXT NOT NULL,
                        case_template TEXT NOT NULL,
                        client_name TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        state_json TEXT NOT NULL,
                        PRIMARY KEY (owner_id, id)
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT INTO dossiers (owner_id, id, case_template, client_name, updated_at, state_json)
                    SELECT 'local', id, case_template, client_name, updated_at, state_json FROM dossiers_legacy
                    """
                )
                conn.execute("DROP TABLE dossiers_legacy")

            if not self._table_exists(conn, "default_branding"):
                conn.execute(
                    """
                    CREATE TABLE default_branding (
                        owner_id TEXT PRIMARY KEY,
                        branding_json TEXT NOT NULL
                    )
                    """
                )
            elif "owner_id" not in self._column_names(conn, "default_branding"):
                conn.execute("ALTER TABLE default_branding RENAME TO default_branding_legacy")
                conn.execute(
                    """
                    CREATE TABLE default_branding (
                        owner_id TEXT PRIMARY KEY,
                        branding_json TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT INTO default_branding (owner_id, branding_json)
                    SELECT 'local', branding_json FROM default_branding_legacy
                    """
                )
                conn.execute("DROP TABLE default_branding_legacy")

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS beta_activations (
                    code_hash TEXT PRIMARY KEY,
                    first_used_at REAL NOT NULL,
                    expires_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS cnpj_cache (
                    cnpj TEXT PRIMARY KEY,
                    profile_json TEXT NOT NULL,
                    fetched_at REAL NOT NULL
                )
                """
            )

    def save_dossier(self, state: DossieState, owner_id: str = "local") -> DossieState:
        payload = state.model_dump_json()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO dossiers (owner_id, id, case_template, client_name, updated_at, state_json)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(owner_id, id) DO UPDATE SET
                    case_template = excluded.case_template,
                    client_name = excluded.client_name,
                    updated_at = excluded.updated_at,
                    state_json = excluded.state_json
                """,
                (owner_id, state.id, state.case_template, state.inputs.client_name, state.updated_at, payload),
            )
        return state

    def get_dossier(self, dossier_id: str, owner_id: str = "local") -> Optional[DossieState]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT state_json FROM dossiers WHERE owner_id = ? AND id = ?",
                (owner_id, dossier_id),
            ).fetchone()
        if not row:
            return None
        return DossieState.model_validate_json(row["state_json"])

    def list_dossiers(self, owner_id: str = "local") -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, case_template, client_name, updated_at, state_json FROM dossiers WHERE owner_id = ? ORDER BY updated_at DESC",
                (owner_id,),
            ).fetchall()
        out = []
        for r in rows:
            st = DossieState.model_validate_json(r["state_json"])
            out.append(
                {
                    "id": st.id,
                    "case_template": st.case_template,
                    "client_name": st.inputs.client_name,
                    "office_name": st.branding.office_name,
                    "recommended_regime": st.calculated.recommended_regime_label,
                    "updated_at": st.updated_at,
                }
            )
        return out

    def delete_dossier(self, dossier_id: str, owner_id: str = "local") -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM dossiers WHERE owner_id = ? AND id = ?",
                (owner_id, dossier_id),
            )
        return cur.rowcount > 0

    def purge_owner_data(self, owner_id: str = "local") -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM dossiers WHERE owner_id = ?", (owner_id,))
            conn.execute("DELETE FROM default_branding WHERE owner_id = ?", (owner_id,))
        return int(cur.rowcount or 0)

    def save_default_branding(self, branding: OfficeBranding, owner_id: str = "local") -> OfficeBranding:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO default_branding (owner_id, branding_json)
                VALUES (?, ?)
                ON CONFLICT(owner_id) DO UPDATE SET branding_json = excluded.branding_json
                """,
                (owner_id, branding.model_dump_json()),
            )
        return branding

    def get_default_branding(self, owner_id: str = "local") -> Optional[OfficeBranding]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT branding_json FROM default_branding WHERE owner_id = ?",
                (owner_id,),
            ).fetchone()
        if not row:
            return None
        return OfficeBranding.model_validate_json(row["branding_json"])

    def get_or_create_code_expiry(
        self,
        code_hash: str,
        default_ttl_hours: float = 48.0,
        now_ts: Optional[float] = None,
    ) -> float:
        now = float(now_ts if now_ts is not None else time.time())
        with self._connect() as conn:
            row = conn.execute(
                "SELECT expires_at FROM beta_activations WHERE code_hash = ?",
                (code_hash,),
            ).fetchone()
            if row is not None:
                return float(row["expires_at"])
            exp = now + float(default_ttl_hours) * 3600.0
            conn.execute(
                "INSERT INTO beta_activations (code_hash, first_used_at, expires_at) VALUES (?, ?, ?)",
                (code_hash, now, exp),
            )
        return float(exp)

    def get_cached_cnpj(
        self,
        cnpj: str,
        max_age_seconds: float = 30 * 24 * 3600.0,
        now_ts: Optional[float] = None,
    ) -> Optional[str]:
        now = float(now_ts if now_ts is not None else time.time())
        with self._connect() as conn:
            row = conn.execute(
                "SELECT profile_json, fetched_at FROM cnpj_cache WHERE cnpj = ?",
                (cnpj,),
            ).fetchone()
        if not row:
            return None
        if (now - float(row["fetched_at"])) > max_age_seconds:
            return None
        return str(row["profile_json"])

    def save_cached_cnpj(
        self,
        cnpj: str,
        profile_json: str,
        now_ts: Optional[float] = None,
    ) -> None:
        now = float(now_ts if now_ts is not None else time.time())
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO cnpj_cache (cnpj, profile_json, fetched_at)
                VALUES (?, ?, ?)
                ON CONFLICT(cnpj) DO UPDATE SET
                    profile_json = excluded.profile_json,
                    fetched_at = excluded.fetched_at
                """,
                (cnpj, profile_json, now),
            )

