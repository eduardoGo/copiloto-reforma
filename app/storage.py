"""Persistência leve em SQLite para dossiês (dossie_state.json) e branding padrão."""

from __future__ import annotations

import os
from pathlib import Path
import sqlite3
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

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS dossiers (
                    id TEXT PRIMARY KEY,
                    case_template TEXT NOT NULL,
                    client_name TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    state_json TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS default_branding (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    branding_json TEXT NOT NULL
                )
                """
            )

    def save_dossier(self, state: DossieState) -> DossieState:
        payload = state.model_dump_json()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO dossiers (id, case_template, client_name, updated_at, state_json)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    case_template = excluded.case_template,
                    client_name = excluded.client_name,
                    updated_at = excluded.updated_at,
                    state_json = excluded.state_json
                """,
                (state.id, state.case_template, state.inputs.client_name, state.updated_at, payload),
            )
        return state

    def get_dossier(self, dossier_id: str) -> Optional[DossieState]:
        with self._connect() as conn:
            row = conn.execute("SELECT state_json FROM dossiers WHERE id = ?", (dossier_id,)).fetchone()
        if not row:
            return None
        return DossieState.model_validate_json(row["state_json"])

    def list_dossiers(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, case_template, client_name, updated_at, state_json FROM dossiers ORDER BY updated_at DESC"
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

    def save_default_branding(self, branding: OfficeBranding) -> OfficeBranding:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO default_branding (id, branding_json)
                VALUES (1, ?)
                ON CONFLICT(id) DO UPDATE SET branding_json = excluded.branding_json
                """,
                (branding.model_dump_json(),),
            )
        return branding

    def get_default_branding(self) -> Optional[OfficeBranding]:
        with self._connect() as conn:
            row = conn.execute("SELECT branding_json FROM default_branding WHERE id = 1").fetchone()
        if not row:
            return None
        return OfficeBranding.model_validate_json(row["branding_json"])
