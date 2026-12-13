"""Testes do parser OFX/CSV com fixtures públicas reais de bancos brasileiros."""

from __future__ import annotations

from pathlib import Path

from app.parsers.ofx_parser import parse_bank_csv, parse_ofx

BANK_FIXTURES = Path(__file__).resolve().parent / "fixtures_banks"


def test_bradesco_ofx_publico_organizze():
    txs = parse_ofx((BANK_FIXTURES / "bradesco_organizze.ofx").read_bytes(), filename="bradesco_organizze.ofx")
    assert len(txs) >= 5
    assert any(t.amount < 0 for t in txs)
    assert all(len(t.date) == 10 and t.date[4] == "-" for t in txs)


def test_banco_inter_csv_com_preambulo_real():
    txs = parse_bank_csv((BANK_FIXTURES / "inter_be_rich.csv").read_bytes())
    assert len(txs) == 8
    # Primeiro lançamento: Cashback positivo
    assert txs[0].date == "2026-01-27"
    assert txs[0].amount == 223.96
    assert "Cashback" in txs[0].description
    # Pix enviado negativo com milhar BR "-6.643,00"
    pix_out = [t for t in txs if t.amount == -6643.0]
    assert len(pix_out) == 1
    assert "Pix enviado" in pix_out[0].description
    assert "Fornecedor exemplo" in pix_out[0].description


def test_nubank_csv_real():
    txs = parse_bank_csv((BANK_FIXTURES / "nubank_be_rich.csv").read_bytes())
    assert len(txs) == 2
    assert txs[0].date == "2026-06-10"
    assert txs[0].amount == 8500.0
    assert txs[0].fitid == "nu-001"
    assert txs[1].amount == -245.90
    assert txs[1].fitid == "nu-002"


def test_c6_bank_csv_com_preambulo_e_entrada_saida_separadas():
    txs = parse_bank_csv((BANK_FIXTURES / "c6_be_rich.csv").read_bytes())
    assert len(txs) >= 6
    # Saída de R$ 10,00 -> negativo
    seguro = [t for t in txs if "SEGURO CONTA C6" in t.description.upper()]
    assert len(seguro) == 1
    assert seguro[0].amount == -10.0
    assert "02/01/2026" not in seguro[0].description
    # Entrada de R$ 3.555,00 -> positivo
    entrada = [t for t in txs if t.amount == 3555.0]
    assert len(entrada) == 1
    # IOF sem Descrição (usa Título)
    iof = [t for t in txs if "IOF CHEQUE ESPECIAL" in t.description.upper()]
    assert len(iof) == 1
    assert iof[0].amount == -0.06


def test_mercado_pago_csv_ponto_e_virgula():
    txs = parse_bank_csv((BANK_FIXTURES / "mercado_pago_be_rich.csv").read_bytes())
    assert len(txs) == 2
    assert txs[0].amount == 125.0
    assert txs[1].amount == -49.99
    assert txs[1].fitid == "mp-002"


def test_cora_pj_csv_e_bradesco_csv_cp1252_com_rodape():
    # Layout Cora PJ com BOM UTF-8 e CNPJ na coluna Identificação
    cora_csv = (
        "\ufeffData,Transação,Tipo Transação,Identificação,Valor\n"
        "12/06/2026,NUVEM TECH LTDA,PIX ENVIADO,11.444.777/0001-61,\"-3.250,40\"\n"
        "15/06/2026,CLIENTE B2B SA,BOLETO RECEBIDO,27.451.890/0001-12,\"18.000,00\"\n"
    ).encode("utf-8")
    txs_cora = parse_bank_csv(cora_csv)
    assert len(txs_cora) == 2
    assert txs_cora[0].amount == -3250.40
    assert txs_cora[0].counterparty_doc == "11444777000161"
    assert txs_cora[0].counterparty_doc_type == "cnpj"
    assert txs_cora[1].amount == 18000.0

    # Layout Bradesco CSV em cp1252 com preâmbulo, Crédito/Débito separados e rodapé Total
    bradesco_csv = (
        "Bradesco Empresas e Negócios\n"
        "Extrato de: Ag: 1234 | Conta: 56789-0\n"
        "\n"
        "Data;Lançamento;Dcto.;Crédito (R$);Débito (R$);Saldo (R$)\n"
        "10/06/2026;PAGTO BOLETO LOCAÇÃO IMÓVEL;00123;;4.500,00;15.500,00\n"
        "11/06/2026;TED RECEBIDA CLIENTE;00124;12.000,00;;27.500,00\n"
        "Total;;;12.000,00;4.500,00;27.500,00\n"
    ).encode("cp1252")
    txs_brad = parse_bank_csv(bradesco_csv)
    assert len(txs_brad) == 2
    assert txs_brad[0].date == "2026-06-10"
    assert txs_brad[0].amount == -4500.0
    assert "LOCAÇÃO IMÓVEL" in txs_brad[0].description
    assert txs_brad[1].amount == 12000.0
