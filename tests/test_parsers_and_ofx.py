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


def test_extracao_cpf_cnpj_no_ofx_e_csv():
    from app.parsers.ofx_parser import extract_document_from_text, is_valid_cnpj, is_valid_cpf

    # Válidos (dígitos verificadores reais)
    assert is_valid_cnpj("11.222.333/0001-81")
    assert is_valid_cpf("52998224725")
    # Inválidos (números de boleto / protocolo / dígito errado)
    assert not is_valid_cnpj("11.222.333/0001-99")
    assert not is_valid_cpf("11111111111")
    assert extract_document_from_text("DOC 12345678901234 PROTOCOLO 98765432199") == (None, None)

    ofx_bytes = b"""OFXHEADER:100
<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><BANKTRANLIST>
<STMTTRN>
<TRNTYPE>DEBIT
<DTPOSTED>20260625
<TRNAMT>-5000.00
<FITID>1
<MEMO>PIX ENVIADO 11.222.333/0001-81 FORNECEDOR ALFA
</STMTTRN>
<STMTTRN>
<TRNTYPE>DEBIT
<DTPOSTED>20260626
<TRNAMT>-3500.00
<FITID>2
<MEMO>TED ALUGUEL PROPRIETARIO CPF 529.982.247-25
</STMTTRN>
</BANKTRANLIST></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>
"""
    txs = parse_ofx(ofx_bytes)
    assert len(txs) == 2
    assert txs[0].counterparty_doc == "11222333000181"
    assert txs[0].counterparty_doc_type == "cnpj"
    assert txs[1].counterparty_doc == "52998224725"
    assert txs[1].counterparty_doc_type == "cpf"

    csv_bytes = b"data;descricao;valor;cnpj\n10/06/2026;PIX FORNECEDOR;-1200,00;11.222.333/0001-81\n"
    txs_csv = parse_bank_csv(csv_bytes)
    assert txs_csv[0].counterparty_doc == "11222333000181"
    assert txs_csv[0].counterparty_doc_type == "cnpj"


def test_reconciliacao_por_cnpj_30_dias_sem_falso_match_e_descarte_cpf():
    from app.parsers.ofx_parser import BankTransaction
    from app.parsers.xml_nfe import ParsedNfeDoc

    xml_forn_a = ParsedNfeDoc(
        xml_key="35260611222333000181550010000001011000000101",
        doc_type="NFE",
        direction="entrada",
        issue_date="2026-06-01",
        issuer_cnpj="11222333000181",
        issuer_name="Fornecedor Alfa Ltda",
        issuer_crt="3",
        dest_cnpj="27451890000112",
        dest_name="Cliente Teste",
        total_value=5000.0,
        icms_total=0.0,
        icms_st_total=0.0,
    )

    txs = [
        # Mesmo valor e data próxima, mas CNPJ DIFERENTE -> NÃO pode dar falso match com xml_forn_a!
        BankTransaction(
            date="2026-06-02",
            amount=-5000.0,
            description="PIX ENVIADO 06.990.590/0001-23 OUTRO FORNECEDOR",
            fitid="1",
            counterparty_doc="06990590000123",
            counterparty_doc_type="cnpj",
        ),
        # Pagamento 20 dias depois para o MESMO CNPJ do XML -> DEVE conciliar por CNPJ + valor!
        BankTransaction(
            date="2026-06-21",
            amount=-5000.0,
            description="BOLETO PAGO 11.222.333/0001-81",
            fitid="2",
            counterparty_doc="11222333000181",
            counterparty_doc_type="cnpj",
        ),
        # Aluguel pago para Pessoa Física (CPF) -> DEVE ir para descartado mesmo tendo "ALUGUEL" na descrição!
        BankTransaction(
            date="2026-06-10",
            amount=-4000.0,
            description="TED ALUGUEL SALA CPF 529.982.247-25",
            fitid="3",
            counterparty_doc="52998224725",
            counterparty_doc_type="cpf",
        ),
    ]

    items = reconcile_ofx_with_xmls(txs, [xml_forn_a], annualize_factor=1.0)
    assert len(items) == 3

    # Item 1 (CNPJ diferente): não conciliou com xml_forn_a
    assert items[0].status == "revisao"
    assert items[0].matched_xml_key is None

    # Item 2 (mesmo CNPJ, 20 dias depois): conciliado por CNPJ + valor
    assert items[1].status == "conciliado_xml"
    assert items[1].matched_xml_key == xml_forn_a.xml_key
    assert "por CNPJ + valor" in items[1].legal_reason

    # Item 3 (CPF): descartado automaticamente como Pessoa Física
    assert items[2].status == "descartado"
    assert items[2].active is False
    assert items[2].category == "pessoa_fisica"


def test_enriquecimento_cnpj_brasilapi_com_cache_e_classificacao(tmp_path, monkeypatch):
    from app.parsers.ofx_parser import BankTransaction
    from app.services import cnpj_lookup
    from app.storage import Storage

    storage = Storage(db_path=tmp_path / "cnpj_cache_test.db")
    monkeypatch.delenv("COPILOTO_DISABLE_CNPJ_LOOKUP", raising=False)

    fake_db = {
        "11222333000181": {
            "razao_social": "JOAO SILVA SERVICOS MEI",
            "nome_fantasia": "JOAO MEI",
            "cnae_fiscal": "4321500",
            "cnae_fiscal_descricao": "Instalação e manutenção elétrica",
            "opcao_pelo_simples": True,
            "opcao_pelo_mei": True,
        },
        "06990590000123": {
            "razao_social": "CHURRASCARIA FOGO NOBRE LTDA",
            "nome_fantasia": "FOGO NOBRE",
            "cnae_fiscal": "5611201",
            "cnae_fiscal_descricao": "Restaurantes e similares",
            "opcao_pelo_simples": False,
            "opcao_pelo_mei": False,
        },
        "11444777000161": {
            "razao_social": "NUVEM TECH SISTEMAS LTDA",
            "nome_fantasia": "NUVEM TECH",
            "cnae_fiscal": "6202300",
            "cnae_fiscal_descricao": "Desenvolvimento e licenciamento de programas de computador",
            "opcao_pelo_simples": False,
            "opcao_pelo_mei": False,
        },
        "19131243000197": {
            "razao_social": "EXPRESSO LOGISTICA SIMPLES LTDA",
            "nome_fantasia": "EXPRESSO SIMPLES",
            "cnae_fiscal": "4930202",
            "cnae_fiscal_descricao": "Transporte rodoviário de carga",
            "opcao_pelo_simples": True,
            "opcao_pelo_mei": False,
        },
    }
    calls: list[str] = []

    class FakeResp:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    def fake_get(url: str, **kwargs):
        cnpj = url.rstrip("/").split("/")[-1]
        calls.append(cnpj)
        if cnpj in fake_db:
            return FakeResp(200, fake_db[cnpj])
        return FakeResp(404, {})

    monkeypatch.setattr(cnpj_lookup.httpx, "get", fake_get)

    resolver = cnpj_lookup.build_cached_cnpj_resolver(
        storage=storage,
        exclude_cnpj="27.451.890/0001-12",
        max_lookups=10,
    )

    txs = [
        BankTransaction("2026-06-05", -900.0, "PIX 11.222.333/0001-81", "1", counterparty_doc="11222333000181", counterparty_doc_type="cnpj"),
        BankTransaction("2026-06-06", -450.0, "PIX 06.990.590/0001-23", "2", counterparty_doc="06990590000123", counterparty_doc_type="cnpj"),
        BankTransaction("2026-06-07", -3000.0, "PIX 11.444.777/0001-61", "3", counterparty_doc="11444777000161", counterparty_doc_type="cnpj"),
        BankTransaction("2026-06-08", -2200.0, "PIX 19.131.243/0001-97", "4", counterparty_doc="19131243000197", counterparty_doc_type="cnpj"),
        # Próprio CNPJ da empresa cliente nunca deve ser consultado
        BankTransaction("2026-06-09", -1000.0, "TRANSF 27.451.890/0001-12", "5", counterparty_doc="27451890000112", counterparty_doc_type="cnpj"),
    ]

    items = reconcile_ofx_with_xmls(txs, [], annualize_factor=1.0, company_cnpj="27.451.890/0001-12", cnpj_resolver=resolver)
    assert len(items) == 5

    # 1. MEI -> descartado
    assert items[0].status == "descartado"
    assert items[0].pattern_tag == "FORNECEDOR MEI"
    assert items[0].active is False

    # 2. CNAE Restaurante -> descartado uso pessoal
    assert items[1].status == "descartado"
    assert items[1].pattern_tag == "CNAE USO PESSOAL"
    assert items[1].active is False

    # 3. PJ Software -> revisão enriquecida com nome + CNAE (conservador active=False)
    assert items[2].status == "revisao"
    assert items[2].pattern_tag == "CNPJ OPERACIONAL"
    assert "NUVEM TECH" in items[2].group_label
    assert items[2].active is False

    # 4. Simples Nacional -> revisão com alerta de crédito reduzido
    assert items[3].status == "revisao"
    assert items[3].pattern_tag == "CNPJ SIMPLES"
    assert "Simples" in items[3].legal_reason
    assert items[3].active is False

    # 5. Próprio CNPJ do cliente não foi consultado na BrasilAPI
    assert "27451890000112" not in calls
    assert len(calls) == 4

    # Nova instância de resolver usando o mesmo SQLite deve ler 100% do cache (0 novas chamadas HTTP)
    resolver2 = cnpj_lookup.build_cached_cnpj_resolver(storage=storage, exclude_cnpj="27.451.890/0001-12")
    prof_cached = resolver2("11.444.777/0001-61")
    assert prof_cached is not None
    assert prof_cached.nome_fantasia == "NUVEM TECH"
    assert len(calls) == 4

