"""Testes de acesso beta 48h, isolamento entre escritórios, exclusão imediata e migração SQLite."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

from fastapi.testclient import TestClient
import pytest

from app.core.beta_auth import COOKIE_NAME, generate_signed_beta_code
from app.main import app
from app.storage import Storage

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def clean_beta_env(tmp_path, monkeypatch):
    db_file = tmp_path / "beta_test.db"
    monkeypatch.setenv("COPILOTO_DB_PATH", str(db_file))
    for var in ("BETA_TOKEN_SECRET", "BETA_ACCESS_CODES", "BETA_SESSION_SECRET", "BETA_AUTH_REQUIRED", "BETA_REVOKED_CODES"):
        monkeypatch.delenv(var, raising=False)
    yield db_file


def test_modo_local_sem_env_vars_e_ui_limpa():
    with TestClient(app) as tc:
        r_sess = tc.get("/api/auth/session")
        assert r_sess.status_code == 200
        data = r_sess.json()
        assert data["auth_required"] is False
        assert data["authenticated"] is True

        r_demo = tc.post("/api/dossiers/demo/caso1")
        assert r_demo.status_code == 200

        r_html = tc.get("/")
        assert r_html.status_code == 200
        assert "betaGateOverlay" in r_html.text
        assert "Apagar meus dados" in r_html.text
        assert "linkedin.com" not in r_html.text.lower()


def test_token_assinado_48h_expiracao_e_revogacao(monkeypatch):
    secret = "segredo-super-teste-cloud-run"
    monkeypatch.setenv("BETA_TOKEN_SECRET", secret)

    valid_code, _ = generate_signed_beta_code("Marina", secret=secret, ttl_hours=48.0)
    expired_code, _ = generate_signed_beta_code(
        "Expirado",
        secret=secret,
        ttl_hours=48.0,
        now_ts=time.time() - (49 * 3600),
    )

    with TestClient(app) as tc:
        # Bloqueado sem autenticação
        assert tc.get("/api/dossiers").status_code == 401
        assert tc.post("/api/dossiers/demo/caso1").status_code == 401
        assert tc.get("/api/public-samples").status_code == 401
        assert tc.get("/api/health").status_code == 200

        r_sess0 = tc.get("/api/auth/session")
        assert r_sess0.status_code == 200
        assert r_sess0.json()["auth_required"] is True
        assert r_sess0.json()["authenticated"] is False

        # Código inválido
        r_bad = tc.post("/api/auth/login", json={"code": "MARINA-ZZZZ-00000000"})
        assert r_bad.status_code == 401

        # Código expirado (> 48h)
        r_exp = tc.post("/api/auth/login", json={"code": expired_code})
        assert r_exp.status_code == 401
        assert "expirou" in r_exp.json()["detail"].lower()

        # Login válido
        r_ok = tc.post("/api/auth/login", json={"code": valid_code})
        assert r_ok.status_code == 200
        sess_data = r_ok.json()
        assert sess_data["authenticated"] is True
        assert sess_data["label"] == "MARINA"
        assert 47.0 <= sess_data["remaining_hours"] <= 48.1
        assert COOKIE_NAME in tc.cookies

        # Rotas protegidas funcionam com cookie
        assert tc.post("/api/dossiers/demo/caso1").status_code == 200
        assert tc.get("/api/public-samples").status_code == 200

        # Revogação imediata derruba inclusive sessão com cookie ativo
        monkeypatch.setenv("BETA_REVOKED_CODES", valid_code)
        r_rev = tc.get("/api/dossiers")
        assert r_rev.status_code == 401
        assert "revogado" in r_rev.json()["detail"].lower()

        r_sess_rev = tc.get("/api/auth/session")
        assert r_sess_rev.status_code == 200
        assert r_sess_rev.json()["authenticated"] is False
        assert "revogado" in r_sess_rev.json()["detail"].lower()

        # Logout limpa cookie
        r_out = tc.post("/api/auth/logout")
        assert r_out.status_code == 200
        assert not tc.cookies.get(COOKIE_NAME)


def test_codigo_estatico_inicia_48h_no_primeiro_acesso(monkeypatch, clean_beta_env):
    monkeypatch.setenv("BETA_ACCESS_CODES", "ECAC-BETA,EXPIRADO@2020-01-01T00:00Z")

    with TestClient(app) as tc:
        r_old = tc.post("/api/auth/login", json={"code": "EXPIRADO"})
        assert r_old.status_code == 401
        assert "expirou" in r_old.json()["detail"].lower()

        r_ok = tc.post("/api/auth/login", json={"code": "ecac-beta"})
        assert r_ok.status_code == 200
        assert 47.5 <= r_ok.json()["remaining_hours"] <= 48.1

        # Simula que o primeiro acesso ocorreu há 49 horas no SQLite
        with sqlite3.connect(str(clean_beta_env)) as conn:
            conn.execute("UPDATE beta_activations SET expires_at = ?", (time.time() - 3600,))

        tc.post("/api/auth/logout")
        r_after = tc.post("/api/auth/login", json={"code": "ECAC-BETA"})
        assert r_after.status_code == 401
        assert "expirou" in r_after.json()["detail"].lower()


def test_isolamento_estrito_entre_escritorios_e_exclusao_imediata(monkeypatch):
    secret = "segredo-isolamento"
    monkeypatch.setenv("BETA_TOKEN_SECRET", secret)
    code_a, _ = generate_signed_beta_code("EscritorioA", secret=secret, ttl_hours=48.0)
    code_b, _ = generate_signed_beta_code("EscritorioB", secret=secret, ttl_hours=48.0)

    with TestClient(app) as tc_a, TestClient(app) as tc_b:
        assert tc_a.post("/api/auth/login", json={"code": code_a}).status_code == 200
        assert tc_b.post("/api/auth/login", json={"code": code_b}).status_code == 200

        # A faz upload de um cliente e personaliza marca no demo caso1
        meta_a = {
            "client_name": "Cliente Sigiloso Alfa Ltda",
            "cnpj": "11.222.333/0001-44",
            "sector": "servicos",
            "uf": "SP",
            "current_regime": "simples_padrao",
            "annual_revenue": 1_800_000.0,
            "annual_payroll": 576_000.0,
            "lair_annual": 446_000.0,
            "annualize_ofx_factor": 12.0,
        }
        fixture_dir = FIXTURES / "caso1_norte_digital"
        files = [("files", (p.name, p.read_bytes(), "application/octet-stream")) for p in sorted(fixture_dir.iterdir())]
        r_up_a = tc_a.post("/api/dossiers/upload", data={"metadata_json": json.dumps(meta_a)}, files=files)
        assert r_up_a.status_code == 200
        id_a = r_up_a.json()["id"]

        assert tc_a.post("/api/dossiers/demo/caso1").status_code == 200
        r_brand_a = tc_a.patch(
            "/api/dossiers/demo_caso1_simples/branding",
            json={
                "office_name": "Alfa Contadores Associados",
                "logo_initials": "AC",
                "primary_color": "#0F2942",
                "accent_color": "#0D9488",
                "save_as_default": True,
            },
        )
        assert r_brand_a.status_code == 200

        # Escritório B não vê nada de A e tem seu próprio demo_caso1_simples independente
        list_b = tc_b.get("/api/dossiers").json()
        assert all(item["id"] != id_a for item in list_b)
        assert tc_b.get(f"/api/dossiers/{id_a}").status_code == 404

        demo_b = tc_b.post("/api/dossiers/demo/caso1?use_saved_branding=true")
        assert demo_b.status_code == 200
        assert demo_b.json()["branding"]["office_name"] != "Alfa Contadores Associados"

        r_brand_b = tc_b.patch(
            "/api/dossiers/demo_caso1_simples/branding",
            json={
                "office_name": "Beta Contabilidade BPO",
                "logo_initials": "BC",
                "primary_color": "#1E293B",
                "accent_color": "#059669",
                "save_as_default": True,
            },
        )
        assert r_brand_b.status_code == 200

        # Demo de A continua com marca de A (não foi sobrescrita por B)
        check_a = tc_a.get("/api/dossiers/demo_caso1_simples").json()
        assert check_a["branding"]["office_name"] == "Alfa Contadores Associados"

        # A apaga todos os próprios dados na hora -> não afeta B
        r_purge = tc_a.delete("/api/session/data")
        assert r_purge.status_code == 200
        assert r_purge.json()["deleted_dossiers"] >= 2
        assert tc_a.get("/api/dossiers").json() == []

        demo_a_reset = tc_a.post("/api/dossiers/demo/caso1?use_saved_branding=true").json()
        assert demo_a_reset["branding"]["office_name"] != "Alfa Contadores Associados"

        # B permanece intacto
        check_b = tc_b.get("/api/dossiers/demo_caso1_simples").json()
        assert check_b["branding"]["office_name"] == "Beta Contabilidade BPO"

        # Delete individual também funciona e isola por owner
        assert tc_b.delete(f"/api/dossiers/{id_a}").status_code == 404
        assert tc_b.delete("/api/dossiers/demo_caso1_simples").status_code == 200
        assert tc_b.get("/api/dossiers/demo_caso1_simples").status_code == 404


def test_migracao_sqlite_legado_preserva_dossies(tmp_path):
    legacy_db = tmp_path / "legacy.db"
    with sqlite3.connect(str(legacy_db)) as conn:
        conn.execute(
            """
            CREATE TABLE dossiers (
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
            CREATE TABLE default_branding (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                branding_json TEXT NOT NULL
            )
            """
        )
        # Reusa build_demo_caso1 serializado
        from app.engine.demos import build_demo_caso1

        st = build_demo_caso1()
        conn.execute(
            "INSERT INTO dossiers (id, case_template, client_name, updated_at, state_json) VALUES (?, ?, ?, ?, ?)",
            (st.id, st.case_template, st.inputs.client_name, st.updated_at, st.model_dump_json()),
        )
        conn.execute(
            "INSERT INTO default_branding (id, branding_json) VALUES (1, ?)",
            (st.branding.model_dump_json(),),
        )

    migrated = Storage(db_path=legacy_db)
    assert migrated.get_dossier("demo_caso1_simples") is not None
    assert migrated.get_default_branding() is not None
    assert migrated.list_dossiers(owner_id="beta:outro") == []


def test_cli_gerar_codigo_beta():
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "gerar_codigo_beta.py"),
            "Marina",
            "--secret",
            "segredo-cli",
            "--url",
            "https://copiloto.run.app",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "MARINA-" in proc.stdout
    assert "48h" in proc.stdout
    assert "https://copiloto.run.app" in proc.stdout
