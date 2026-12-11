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

    # PDF gerado tem exatamente 2 páginas sem overflow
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
