"""Testes de integração da API FastAPI e de todos os fluxos de Tool Calling do Copiloto."""

from __future__ import annotations

import io
import json
from pathlib import Path
from fastapi.testclient import TestClient
from openpyxl import load_workbook
import pytest

from app.exporters.pdf_exporter import count_pdf_pages
from app.main import app

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = tmp_path / "test_copiloto.db"
    monkeypatch.setenv("COPILOTO_DB_PATH", str(db_file))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with TestClient(app) as tc:
        yield tc


def test_health_e_static_ui(client: TestClient):
    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["ai_mode"] == "local_deterministic"

    r_ui = client.get("/")
    assert r_ui.status_code == 200
    assert "Copiloto Contábil" in r_ui.text


def test_demo_branding_editorial_ofx_e_exports(client: TestClient):
    r_demo = client.post("/api/dossiers/demo/caso1")
    assert r_demo.status_code == 200
    did = r_demo.json()["id"]
    assert did == "demo_caso1_simples"

    # Branding válido com save_as_default=True + cor inválida rejeitada
    r_bad_color = client.patch(
        f"/api/dossiers/{did}/branding",
        json={"office_name": "X", "logo_initials": "X", "primary_color": "red"},
    )
    assert r_bad_color.status_code == 422

    r_brand = client.patch(
        f"/api/dossiers/{did}/branding",
        json={
            "office_name": "Nexus Contabilidade Digital",
            "logo_initials": "NX",
            "primary_color": "#1E293B",
            "accent_color": "#059669",
            "save_as_default": True,
        },
    )
    assert r_brand.status_code == 200
    assert r_brand.json()["branding"]["office_name"] == "Nexus Contabilidade Digital"

    # Nova instância demo com use_saved_branding=True herda marca salva
    r_demo2 = client.post("/api/dossiers/demo/caso2?use_saved_branding=true")
    assert r_demo2.status_code == 200
    assert r_demo2.json()["branding"]["office_name"] == "Nexus Contabilidade Digital"

    # Editorial respeita max_length (rejeita > 110 chars)
    r_too_long = client.patch(f"/api/dossiers/{did}/editorial", json={"verdict_title": "A" * 120})
    assert r_too_long.status_code == 422

    r_ed = client.patch(
        f"/api/dossiers/{did}/editorial",
        json={
            "verdict_title": "Recomendação Atualizada: Manter Simples Padrão em 2027",
            "blocks": {"show_b2b_pricing": False},
        },
    )
    assert r_ed.status_code == 200
    assert r_ed.json()["editorial"]["blocks"]["show_b2b_pricing"] is False

    # Toggle OFX recalcula no motor determinístico
    r_ofx = client.patch(f"/api/dossiers/{did}/ofx/c1_ofx_aluguel", json={"active": False})
    assert r_ofx.status_code == 200
    assert r_ofx.json()["calculated"]["ofx_summary"]["eligible_total_annual"] == 156_000.0
    assert r_ofx.json()["calculated"]["ofx_summary"]["credit_2027_annual"] == 16_380.0

    # Preview HTML, PDF e Excel pela API
    r_prev = client.get(f"/api/dossiers/{did}/preview.html")
    assert r_prev.status_code == 200
    assert "Nexus Contabilidade Digital" in r_prev.text

    r_pdf = client.get(f"/api/dossiers/{did}/export.pdf")
    assert r_pdf.status_code == 200
    assert r_pdf.headers["content-type"] == "application/pdf"
    assert count_pdf_pages(r_pdf.content) == 2

    r_xlsx = client.get(f"/api/dossiers/{did}/export.xlsx")
    assert r_xlsx.status_code == 200
    wb = load_workbook(io.BytesIO(r_xlsx.content))
    assert "Auditor" in wb.sheetnames[2] or wb.sheetnames[2] == "Auditoria_OFX"


def test_upload_fixtures_reais(client: TestClient):
    meta = {
        "client_name": "Norte Digital Upload Ltda.",
        "cnpj": "27.451.890/0001-12",
        "sector": "servicos",
        "uf": "SP",
        "current_regime": "simples_padrao",
        "annual_revenue": 1_800_000.0,
        "annual_payroll": 576_000.0,
        "lair_annual": 446_000.0,
        "annualize_ofx_factor": 12.0,
        "anonymization_active": True,
    }
    fixture_dir = FIXTURES / "caso1_norte_digital"
    files = []
    for p in sorted(fixture_dir.iterdir()):
        files.append(("files", (p.name, p.read_bytes(), "application/octet-stream")))

    r_up = client.post("/api/dossiers/upload", data={"metadata_json": json.dumps(meta)}, files=files)
    assert r_up.status_code == 200
    data = r_up.json()
    assert data["calculated"]["ofx_summary"]["eligible_total_annual"] == 240_000.0
    assert data["calculated"]["recommended_regime_key"] == "simples_padrao"


def test_copilot_todos_fluxos_tool_calling(client: TestClient):
    did2 = client.post("/api/dossiers/demo/caso2").json()["id"]

    # 1. Auditar OFX
    r1 = client.post(f"/api/dossiers/{did2}/chat", json={"message": "Auditar itens do OFX"})
    assert r1.status_code == 200
    assert "consultar_auditoria_ofx" in r1.json()["tools_used"]
    assert r1.json()["state_updated"] is False

    # 2. Consultar exceções ICMS-ST
    r2 = client.post(f"/api/dossiers/{did2}/chat", json={"message": "Quais notas têm ICMS-ST?"})
    assert r2.status_code == 200
    assert "consultar_excecoes_st" in r2.json()["tools_used"]
    assert "85369090" in r2.json()["reply"]["content"]

    # 3. Simular sem aluguel/locação (não muta)
    r3 = client.post(f"/api/dossiers/{did2}/chat", json={"message": "Simular sem aluguel PF"})
    assert r3.status_code == 200
    assert "simular_e_se" in r3.json()["tools_used"]
    assert r3.json()["state_updated"] is False
    assert r3.json()["state"]["calculated"]["ofx_summary"]["eligible_total_annual"] == 480_000.0

    # 4. Aplicar exclusão da locação e recalcular no motor
    r4 = client.post(f"/api/dossiers/{did2}/chat", json={"message": "Aplicar: tirar aluguel PF e recalcular"})
    assert r4.status_code == 200
    assert "alterar_item_ofx_e_recalcular" in r4.json()["tools_used"]
    assert r4.json()["state_updated"] is True
    assert r4.json()["state"]["calculated"]["ofx_summary"]["eligible_total_annual"] == 384_000.0

    # 5. Atualizar editorial para conservador
    r5 = client.post(f"/api/dossiers/{did2}/chat", json={"message": "Deixar o veredito mais conservador"})
    assert r5.status_code == 200
    assert "atualizar_editorial" in r5.json()["tools_used"]
    assert r5.json()["state_updated"] is True
    assert "Conservadora" in r5.json()["state"]["editorial"]["verdict_title"]

    # 6. Gerar resumo WhatsApp
    r6 = client.post(f"/api/dossiers/{did2}/chat", json={"message": "Gerar resumo para WhatsApp"})
    assert r6.status_code == 200
    assert "gerar_resumo_whatsapp" in r6.json()["tools_used"]
    assert "Distribuidora Horizonte" in r6.json()["reply"]["content"]
