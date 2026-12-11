"""Testes dos parsers NF-e/NFS-e/OFX, reconciliador anti-dupla-contagem e privacidade LGPD."""

from __future__ import annotations

from pathlib import Path

from app.core.privacy import LgpdAnonymizer
from app.engine.demos import build_demo_caso2
from app.engine.ofx_reconciler import reconcile_ofx_with_xmls
from app.parsers.ofx_parser import parse_bank_csv, parse_ofx
from app.parsers.xml_nfe import parse_nfe_xml, summarize_parsed_nfe_docs

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def test_parse_caso1_fixtures_e_deduplicacao_ofx_xml():
    company_cnpj = "27451890000112"
    docs = [parse_nfe_xml(p.read_bytes(), company_cnpj, p.name) for p in sorted((FIXTURES / "caso1_norte_digital").glob("*.xml"))]
    assert len(docs) == 2
    by_type = {d.doc_type: d for d in docs}
    assert by_type["NFE"].direction == "entrada"
    assert by_type["NFE"].total_value == 24_000.0
    assert by_type["NFSE"].direction == "saida"
    assert by_type["NFSE"].total_value == 150_000.0

    txs = parse_ofx((FIXTURES / "caso1_norte_digital" / "extrato_mensal.ofx").read_bytes())
    assert len(txs) == 10

    audit = reconcile_ofx_with_xmls(txs, docs, annualize_factor=12.0)
    # 1 crédito de entrada ignorado; 9 débitos auditados
    assert len(audit) == 9
    conciliados = [a for a in audit if a.status == "conciliado_xml"]
    assert len(conciliados) == 1
    assert conciliados[0].active is False
    assert conciliados[0].annual_amount == 24_000.0 * 12

    elegiveis = [a for a in audit if a.status == "elegivel"]
    assert len(elegiveis) == 5
    assert sum(a.annual_amount for a in elegiveis) == 240_000.0

    descartados = [a for a in audit if a.status == "descartado"]
    assert len(descartados) == 3
    assert all(not d.active for d in descartados)


def test_parse_caso2_fixtures_simples_e_icms_st():
    company_cnpj = "18920340000155"
    docs = [parse_nfe_xml(p.read_bytes(), company_cnpj, p.name) for p in sorted((FIXTURES / "caso2_distribuidora").glob("*.xml"))]
    assert len(docs) == 4

    summary = summarize_parsed_nfe_docs(docs)
    # 78.000 CRT=1 / (78.000 + 442.000) = 0.15 (15%)
    assert summary["cmv_simples_share"] == 0.15
    assert len(summary["simples_suppliers"]) == 1
    assert summary["simples_suppliers"][0]["supplier_name"] == "Conduflex Cabos Ltda EPP"

    # 88.000 ST / (88.000 + 712.000) = 0.11 (11%)
    assert summary["icms_st_sales_share"] == 0.11
    assert len(summary["icms_st_exceptions"]) == 1
    assert summary["icms_st_exceptions"][0].ncm == "85369090"


def test_parse_bank_csv():
    csv_bytes = b"data;descricao;valor\n10/06/2026;ALUGUEL IMOBILIARIA;-5000,00\n15/06/2026;RECEBIMENTO CLIENTE;20000,00\n"
    txs = parse_bank_csv(csv_bytes)
    assert len(txs) == 2
    assert txs[0].date == "2026-06-10"
    assert txs[0].amount == -5000.0
    assert txs[1].amount == 20000.0


def test_lgpd_anonymizer_mascara_e_reverte():
    state = build_demo_caso2()
    anon = LgpdAnonymizer(state.inputs)
    safe = anon.export_llm_safe_summary(state)

    assert "Distribuidora Horizonte" not in str(safe)
    assert "18.920.340/0001-55" not in str(safe)
    assert "Conduflex Cabos" not in str(safe)
    assert "[CLIENTE_ANON]" in str(safe)
    assert "[CNPJ_CLIENTE]" in str(safe)

    restored = anon.deanonymize_text("Resumo para [CLIENTE_ANON] ([CNPJ_CLIENTE]) e [FORNECEDOR_01].")
    assert "Distribuidora Horizonte Ltda." in restored
    assert "18.920.340/0001-55" in restored
    assert "Conduflex Cabos Ltda. EPP" in restored
