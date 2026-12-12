"""Testes sobre os 11 arquivos públicos reais baixados em public_samples/."""

from __future__ import annotations

import io
import json
from pathlib import Path
import zipfile

from fastapi.testclient import TestClient
from openpyxl import load_workbook
import pytest

from app.exporters.pdf_exporter import count_pdf_pages, export_dossier_pdf
from app.main import app
from app.models.dossie_state import DossieState
from app.parsers.ofx_parser import parse_ofx
from app.parsers.xml_nfe import NonFiscalXmlError, parse_nfe_xml

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "public_samples"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("COPILOTO_DB_PATH", str(tmp_path / "public_samples_test.db"))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("BETA_TOKEN_SECRET", raising=False)
    monkeypatch.delenv("BETA_ACCESS_CODES", raising=False)
    monkeypatch.delenv("BETA_AUTH_REQUIRED", raising=False)
    with TestClient(app) as tc:
        yield tc


def test_public_samples_dir_e_zip_completos():
    xmls = sorted((SAMPLES_DIR / "xml").glob("*.xml"))
    ofxs = sorted((SAMPLES_DIR / "ofx").glob("*.ofx"))
    assert len(xmls) == 7
    assert len(ofxs) == 4

    zip_path = SAMPLES_DIR / "pacote_arquivos_publicos_br.zip"
    assert zip_path.exists()
    with zipfile.ZipFile(zip_path) as zf:
        names = set(zf.namelist())
        for p in xmls + ofxs:
            assert str(p.relative_to(SAMPLES_DIR)) in names


def test_parse_ofx_publicos_preserva_acentos_cp1252():
    bb_t2ti = parse_ofx((SAMPLES_DIR / "ofx" / "bb_t2tierp_extrato.ofx").read_bytes())
    descs = " | ".join(t.description for t in bb_t2ti)
    assert "Cartão" in descs
    assert "Transferência" in descs
    assert "Título" in descs
    assert "Carto" not in descs
    assert "Ttulo" not in descs

    bb_sharp = parse_ofx((SAMPLES_DIR / "ofx" / "bb_ofxsharp.ofx").read_bytes())
    assert any("Transferência Agendada" in t.description for t in bb_sharp)


def test_parse_xmls_publicos_cte_st_e_evento_cce():
    cte = parse_nfe_xml((SAMPLES_DIR / "xml" / "nfephp_cte_frete.xml").read_bytes(), filename="nfephp_cte_frete.xml")
    assert cte.doc_type == "CTE"
    assert cte.total_value == 1118.35

    veic = parse_nfe_xml(
        (SAMPLES_DIR / "xml" / "spedda_mod55_veiculo_icms_st.xml").read_bytes(),
        company_cnpj="99999999000191",
        filename="spedda_mod55_veiculo_icms_st.xml",
    )
    assert any(it.is_icms_st for it in veic.items)

    micro = parse_nfe_xml(
        (SAMPLES_DIR / "xml" / "nfephp_microline_csosn500_st.xml").read_bytes(),
        company_cnpj="99999999000191",
        filename="nfephp_microline_csosn500_st.xml",
    )
    assert micro.issuer_crt == "1"
    assert any(it.is_icms_st for it in micro.items)

    with pytest.raises(NonFiscalXmlError):
        parse_nfe_xml((SAMPLES_DIR / "xml" / "spedda_evento_cce.xml").read_bytes(), filename="spedda_evento_cce.xml")


def test_api_public_samples_1clique_upload_manual_pdf_e_excel(client: TestClient):
    r_list = client.get("/api/public-samples")
    assert r_list.status_code == 200
    assert len(r_list.json()) == 11

    r_zip = client.get("/api/public-samples/download.zip")
    assert r_zip.status_code == 200
    assert r_zip.headers["content-type"] == "application/zip"
    assert len(r_zip.content) > 10_000

    # Fluxo 1 clique
    r_run = client.post("/api/dossiers/from-public-samples")
    assert r_run.status_code == 200
    payload = r_run.json()
    assert len(payload["processed_xmls"]) == 6
    assert len(payload["processed_ofx"]) == 4
    assert len(payload["skipped_files"]) == 1
    assert "spedda_evento_cce.xml" in payload["skipped_files"][0]

    state = DossieState.model_validate(payload["state"])
    assert state.inputs.icms_st_sales_share > 0.2
    assert len(state.inputs.icms_st_exceptions) == 2
    assert len(state.inputs.simples_suppliers) >= 1
    assert len(state.inputs.ofx_items) >= 10

    # Transparência quando maior parte do OFX está pendente e economia vem do IRPJ/CSLL
    assert state.calculated.ofx_summary.pending_item_count >= 5
    assert state.calculated.ofx_summary.pending_total_annual > 0
    assert state.calculated.ofx_summary.pending_credit_2027_annual > 0
    assert "Real + OFX" not in state.calculated.kpis[0].label
    assert "IRPJ/CSLL" in state.calculated.kpis[0].subtext
    assert len(state.calculated.reliability_factors) == 2
    assert {f.code for f in state.calculated.reliability_factors} == {"ofx_pending", "icms_st"}

    html_out = client.get(f"/api/dossiers/{state.id}/preview.html").text
    assert "0,0 mil" not in html_out
    assert "0,0k" not in html_out
    assert "Fora do cálculo por precaução" in html_out
    assert "Cobertura Automática dos Arquivos" in html_out
    assert "Os cálculos deste relatório estão exatos para os dados confirmados." in html_out
    assert "Classificar Extrato" in html_out
    assert "Excecoes_ST" in html_out

    # Confirmar 1 item pendente e descartar outro via API
    rev_items = [it for it in state.inputs.ofx_items if it.status == "revisao" and not it.active]
    assert len(rev_items) >= 2
    first_rev, second_rev = rev_items[0], rev_items[1]
    base_eligible = state.calculated.ofx_summary.eligible_total_annual
    base_pending = state.calculated.ofx_summary.pending_item_count

    r_conf = client.patch(f"/api/dossiers/{state.id}/ofx/{first_rev.id}", json={"decision": "confirmar"})
    assert r_conf.status_code == 200
    conf_state = r_conf.json()
    assert conf_state["calculated"]["ofx_summary"]["pending_item_count"] == base_pending - 1
    assert conf_state["calculated"]["ofx_summary"]["eligible_total_annual"] == pytest.approx(base_eligible + first_rev.annual_amount)
    updated_first = next(it for it in conf_state["inputs"]["ofx_items"] if it["id"] == first_rev.id)
    assert updated_first["decision_source"] == "contador"
    assert updated_first["active"] is True

    r_disc = client.patch(f"/api/dossiers/{state.id}/ofx/{second_rev.id}", json={"decision": "descartar"})
    assert r_disc.status_code == 200
    disc_state = r_disc.json()
    assert disc_state["calculated"]["ofx_summary"]["pending_item_count"] == base_pending - 2
    assert disc_state["calculated"]["ofx_summary"]["eligible_total_annual"] == pytest.approx(base_eligible + first_rev.annual_amount)
    updated_second = next(it for it in disc_state["inputs"]["ofx_items"] if it["id"] == second_rev.id)
    assert updated_second["status"] == "descartado"
    assert updated_second["active"] is False

    # PDF gerado tem exatamente 2 páginas sem overflow mesmo com a caixa de pendências
    pdf_res = export_dossier_pdf(state)
    assert pdf_res.pdf_pages == 2
    assert all(d.scroll_h == d.client_h and d.scroll_w == d.client_w for d in pdf_res.diagnostics)

    # Excel pela API tem 5 abas populadas
    r_xlsx = client.get(f"/api/dossiers/{state.id}/export.xlsx")
    assert r_xlsx.status_code == 200
    wb = load_workbook(io.BytesIO(r_xlsx.content))
    assert wb["Auditoria_OFX"].max_row >= 12
    assert wb["Excecoes_ST"].max_row == 3

    # Upload manual dos mesmos 11 arquivos (incluindo CC-e) também funciona sem quebrar
    files = []
    for p in sorted(list((SAMPLES_DIR / "xml").glob("*.xml")) + list((SAMPLES_DIR / "ofx").glob("*.ofx"))):
        files.append(("files", (p.name, p.read_bytes(), "application/octet-stream")))
    meta = {
        "client_name": "Upload Manual Público Ltda.",
        "cnpj": "99.999.999/0001-91",
        "sector": "comercio",
        "uf": "SP",
        "current_regime": "lucro_presumido",
        "annual_revenue": 6_400_000.0,
        "annual_payroll": 780_000.0,
        "lair_annual": 384_000.0,
        "annualize_ofx_factor": 12.0,
    }
    r_up = client.post("/api/dossiers/upload", data={"metadata_json": json.dumps(meta)}, files=files)
    assert r_up.status_code == 200
    assert "1 ev. ignorado" in r_up.json()["inputs"]["data_base_label"]
    r_pdf = client.get(f"/api/dossiers/{r_up.json()['id']}/export.pdf")
    assert r_pdf.status_code == 200
    assert count_pdf_pages(r_pdf.content) == 2

    # 3º exemplo pronto (caso3) usa os mesmos arquivos com ID estável
    r_c3 = client.post("/api/dossiers/demo/caso3")
    assert r_c3.status_code == 200
    c3 = r_c3.json()
    assert c3["id"] == "demo_caso3_publico"
    assert c3["calculated"]["ofx_summary"]["pending_item_count"] >= 5
    assert len(c3["inputs"]["icms_st_exceptions"]) == 2

