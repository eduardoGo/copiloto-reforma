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
    monkeypatch.delenv("BETA_TOKEN_SECRET", raising=False)
    monkeypatch.delenv("BETA_ACCESS_CODES", raising=False)
    monkeypatch.delenv("BETA_AUTH_REQUIRED", raising=False)
    with TestClient(app) as tc:
        yield tc


def test_health_e_static_ui(client: TestClient):
    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["ai_mode"] == "local_deterministic"

    r_ui = client.get("/")
    assert r_ui.status_code == 200
    assert "Relatório da Reforma Tributária" in r_ui.text
    assert "Chat com a IA do Relatório" in r_ui.text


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

    # 7. Prompts naturais de chat (sem jargão)
    r7 = client.post(f"/api/dossiers/{did2}/chat", json={"message": "Por que essas despesas entraram no cálculo?"})
    assert r7.status_code == 200
    assert "consultar_auditoria_ofx" in r7.json()["tools_used"]
    assert "motor" not in r7.json()["reply"]["content"].lower()

    r8 = client.post(f"/api/dossiers/{did2}/chat", json={"message": "E se o aluguel for de pessoa física?"})
    assert r8.status_code == 200
    assert "simular_e_se" in r8.json()["tools_used"]
    assert r8.json()["state_updated"] is False
    assert "motor" not in r8.json()["reply"]["content"].lower()

    # 8. Pergunta sobre confiabilidade/cobertura contendo "está" não dispara falso positivo de "st"
    r_pub = client.post("/api/dossiers/from-public-samples").json()["state"]
    r9 = client.post(f"/api/dossiers/{r_pub['id']}/chat", json={"message": "Pq a confiabilidade está tão baixa?"})
    assert r9.status_code == 200
    reply_rel = r9.json()["reply"]["content"]
    assert "Cobertura Automática dos Arquivos" in reply_rel
    assert "Confiabilidade dos Dados" in reply_rel
    assert "não é erro do sistema" in reply_rel.lower()
    assert "ICMS-ST" in reply_rel
    assert "pendentes" in reply_rel
    assert not reply_rel.startswith("**Notas com ICMS-ST")

    r10 = client.post(
        f"/api/dossiers/{r_pub['id']}/chat",
        json={"message": "Como posso aumentar a cobertura automática dos arquivos deste relatório?"},
    )
    assert r10.status_code == 200
    reply_cov = r10.json()["reply"]["content"]
    assert "não é erro do sistema" in reply_cov.lower()
    assert "Classificar Extrato" in reply_cov


def test_ativar_descartado_via_api_e_bloquear_conciliado_xml(client: TestClient):
    did1 = client.post("/api/dossiers/demo/caso1").json()["id"]
    r_inc = client.patch(f"/api/dossiers/{did1}/ofx/c1_desc_pessoal", json={"active": True})
    assert r_inc.status_code == 200
    assert r_inc.json()["calculated"]["ofx_summary"]["eligible_total_annual"] == 282_000.0

    # Upload com item conciliado_xml não pode ser reativado via API
    fixture_dir = FIXTURES / "caso1_norte_digital"
    files = [("files", (p.name, p.read_bytes(), "application/octet-stream")) for p in sorted(fixture_dir.iterdir())]
    meta = {
        "client_name": "Norte Lock Ltda.",
        "cnpj": "27.451.890/0001-12",
        "sector": "servicos",
        "uf": "SP",
        "current_regime": "simples_padrao",
        "annual_revenue": 1_800_000.0,
        "annual_payroll": 576_000.0,
        "lair_annual": 446_000.0,
        "annualize_ofx_factor": 12.0,
    }
    up_data = client.post("/api/dossiers/upload", data={"metadata_json": json.dumps(meta)}, files=files).json()
    conc_item = next(it for it in up_data["inputs"]["ofx_items"] if it["status"] == "conciliado_xml")
    r_block = client.patch(f"/api/dossiers/{up_data['id']}/ofx/{conc_item['id']}", json={"active": True})
    assert r_block.status_code == 400


def test_ofx_decisoes_confirmar_descartar_e_editorial_customizado(client: TestClient):
    run = client.post("/api/dossiers/from-public-samples").json()
    state = run["state"]
    did = state["id"]
    rev_items = [it for it in state["inputs"]["ofx_items"] if it["status"] == "revisao" and not it["active"]]
    assert len(rev_items) >= 2

    # Enquanto não editado manualmente, confirmar item OFX recalcula, atualiza subtítulo e texto padrão
    r1 = client.patch(f"/api/dossiers/{did}/ofx/{rev_items[0]['id']}", json={"decision": "confirmar"})
    assert r1.status_code == 200
    assert r1.json()["editorial_customized"] is False
    it1 = next(it for it in r1.json()["inputs"]["ofx_items"] if it["id"] == rev_items[0]["id"])
    assert "aguardando confirmação" not in it1["legal_reason"].lower()
    assert it1["group_label"].startswith("Confirmada: ")

    # Ao editar texto manualmente, editorial_customized passa para True e decisões OFX preservam o texto
    r_ed = client.patch(f"/api/dossiers/{did}/editorial", json={"verdict_title": "Título Customizado pelo Escritório"})
    assert r_ed.status_code == 200
    assert r_ed.json()["editorial_customized"] is True

    r2 = client.patch(f"/api/dossiers/{did}/ofx/{rev_items[1]['id']}", json={"decision": "descartar"})
    assert r2.status_code == 200
    assert r2.json()["editorial"]["verdict_title"] == "Título Customizado pelo Escritório"
    it2 = next(it for it in r2.json()["inputs"]["ofx_items"] if it["id"] == rev_items[1]["id"])
    assert "aguardando confirmação" not in it2["legal_reason"].lower()
    assert it2["group_label"].startswith("Descartada: ")


def test_ofx_suggest_assistant_nao_muta_e_aplica_justificativa(client: TestClient):
    run = client.post("/api/dossiers/from-public-samples").json()
    state = run["state"]
    did = state["id"]
    rev_items = [it for it in state["inputs"]["ofx_items"] if it["status"] == "revisao" and not it["active"]]
    assert len(rev_items) >= 2
    target_a, target_b = rev_items[0], rev_items[1]
    base_elig = state["calculated"]["ofx_summary"]["eligible_total_annual"]
    base_pend = state["calculated"]["ofx_summary"]["pending_item_count"]

    # 1. Aluguel para Pessoa Física -> sugere descartar (vedação antes de aluguel!) e NÃO muta o banco
    r_pf = client.post(
        f"/api/dossiers/{did}/ofx/{target_a['id']}/suggest",
        json={"accountant_description": "Aluguel de galpão pago para Pessoa Física"},
    )
    assert r_pf.status_code == 200
    sug_pf = r_pf.json()
    assert sug_pf["suggested_decision"] == "descartar"
    assert sug_pf["estimated_credit_2027_delta"] == 0.0

    # 2. Manutenção de frota c/ NFS-e -> sugere confirmar e NÃO muta o banco
    r_ops = client.post(
        f"/api/dossiers/{did}/ofx/{target_b['id']}/suggest",
        json={"accountant_description": "Conserto do caminhão de entregas com NFS-e"},
    )
    assert r_ops.status_code == 200
    sug_ops = r_ops.json()
    assert sug_ops["suggested_decision"] == "confirmar"
    assert sug_ops["estimated_credit_2027_delta"] > 0

    # 3. Descrição vaga -> pendente
    r_vag = client.post(
        f"/api/dossiers/{did}/ofx/{target_a['id']}/suggest",
        json={"accountant_description": "pagamento diverso"},
    )
    assert r_vag.status_code == 200
    assert r_vag.json()["suggested_decision"] == "pendente"

    # Garante que nenhuma sugestão alterou o dossiê salvo
    after_suggest = client.get(f"/api/dossiers/{did}").json()
    assert after_suggest["calculated"]["ofx_summary"]["eligible_total_annual"] == base_elig
    assert after_suggest["calculated"]["ofx_summary"]["pending_item_count"] == base_pend

    # 4. Aplicar sugestão operacional via PATCH grava grupo, motivo e observação no Excel
    obs = "Conserto do caminhão de entregas com NFS-e"
    r_apply = client.patch(
        f"/api/dossiers/{did}/ofx/{target_b['id']}",
        json={
            "decision": sug_ops["suggested_decision"],
            "group_label": sug_ops["suggested_group_label"],
            "legal_reason": sug_ops["legal_reason"],
            "accountant_note": obs,
        },
    )
    assert r_apply.status_code == 200
    applied_item = next(it for it in r_apply.json()["inputs"]["ofx_items"] if it["id"] == target_b["id"])
    assert applied_item["group_label"] == sug_ops["suggested_group_label"]
    assert applied_item["accountant_note"] == obs
    assert "aguardando confirmação" not in applied_item["legal_reason"].lower()

    r_xlsx = client.get(f"/api/dossiers/{did}/export.xlsx")
    assert r_xlsx.status_code == 200
    wb = load_workbook(io.BytesIO(r_xlsx.content))
    ws_ofx = wb["Auditoria_OFX"]
    reasons = [str(ws_ofx.cell(r, 11).value or "") for r in range(2, ws_ofx.max_row + 1)]
    assert any(obs in txt for txt in reasons)

    # 5. Bloqueio para item já conciliado com XML (se existir)
    conc_items = [it for it in state["inputs"]["ofx_items"] if it["status"] == "conciliado_xml"]
    if conc_items:
        r_blk = client.post(
            f"/api/dossiers/{did}/ofx/{conc_items[0]['id']}/suggest",
            json={"accountant_description": "Tentativa"},
        )
        assert r_blk.status_code == 400


def test_ui_sem_iframe_e_sem_jargao():
    web_dir = Path(__file__).resolve().parent.parent / "web"
    html_src = (web_dir / "index.html").read_text(encoding="utf-8")
    js_src = (web_dir / "app.js").read_text(encoding="utf-8")
    combined = (html_src + "\n" + js_src).lower()
    assert "<iframe" not in combined
    assert "motor determinístico" not in combined
    assert "motor python" not in combined
    assert "previewshadowhost" in combined
    assert "pendingalertbanner" in combined
    assert "confirmar c/ nf" in combined
    assert "descartar (r$ 0)" in combined
    assert "screen-1" in combined
    assert "screen-2" in combined
    assert "screen-3" in combined
    assert "pedir sugestão da ia" in combined
    assert "aplicar sugestão" in combined
    assert "btncoveragetoggle" in combined
    assert "coveragedrawer" in combined
    assert "classificar pendentes na etapa 2" in combined


