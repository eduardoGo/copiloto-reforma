"""Reconciliação determinística OFX × XML e classificação auditável de créditos."""

from __future__ import annotations

from datetime import datetime
from typing import Iterable

from app.models.dossie_state import OfxAuditItem
from app.parsers.ofx_parser import BankTransaction
from app.parsers.xml_nfe import ParsedNfeDoc

DISCARD_RULES: list[tuple[tuple[str, ...], str, str, str, str]] = [
    (
        ("folha", "salario", "salário", "pro-labore", "prolabore", "fgts", "inss", "rescisao"),
        "FOLHA / PRO-LABORE",
        "folha",
        "Folha CLT/Pró-labore",
        "Folha salarial e encargos trabalhistas não geram crédito de CBS/IBS na LC 214/2025.",
    ),
    (
        ("distribuicao", "distribuição", "lucro", "socio", "sócio", "dividendo"),
        "LUCROS SOCIOS",
        "lucros",
        "Distribuição de lucros aos sócios",
        "Remuneração de capital e distribuição de lucros aos sócios não constitui insumo tributável.",
    ),
    (
        ("das ", "simples nacional", "darf", "gnre", "iptu", "ipva", "taxa", "tarifa", "iof", "juros"),
        "TRIBUTOS / TARIFAS",
        "tributos_tarifas",
        "Guias tributárias e tarifas bancárias",
        "Tributos diretos e tarifas bancárias não originam crédito de IVA dual.",
    ),
    (
        ("restaurante", "ifood", "lanchonete", "lanche", "lanches", "pessoal", "churrasc", "supermerc", "bar "),
        "USO PESSOAL",
        "uso_pessoal",
        "Gastos pessoais/restaurantes",
        "Despesa de uso e consumo pessoal vedada ao creditamento pelo art. 57 da LC 214/2025.",
    ),
    (
        ("mesma titularidade", "transf conta propria", "aplicacao", "resgate", "saque", "rend pago", "aplic aut"),
        "TRANSF / SAQUE",
        "transferencia",
        "Saques, aplicações e transferências próprias",
        "Saque em espécie ou movimentação financeira interna sem documento de despesa creditável.",
    ),
]

ELIGIBLE_RULES: list[tuple[tuple[str, ...], str, str, str, str]] = [
    (
        ("aluguel", "imobiliaria", "imobiliária", "condominio", "condomínio", "patio", "pátio", "deposito", "depósito", "locacao", "locação"),
        "TED/PIX LOCACAO",
        "aluguel_pj",
        "Aluguel comercial, pátio e condomínio",
        "Locação de imóvel comercial PJ (exigir NF-e/recibo fiscal vinculado para tomar crédito na LC 214/2025).",
    ),
    (
        ("saas", "software", "cloud", "aws", "google workspace", "adobe", "microsoft", "erp", "sistema"),
        "CARTAO/PIX SAAS",
        "saas_cloud",
        "Softwares, Cloud e Ferramentas",
        "Serviço de tecnologia essencial à operação (exigir NFS-e nacional do fornecedor).",
    ),
    (
        ("anuncio", "anúncio", "ads", "meta ", "facebook", "google ads", "marketing", "agencia", "agência", "trafego", "tráfego"),
        "ANUNCIOS / AGENCIA",
        "marketing",
        "Tráfego pago e Marketing",
        "Investimento comercial B2B elegível a crédito integral mediante NFS-e emitida contra o CNPJ.",
    ),
    (
        ("frete", "transporte", "transportadora", "logistica", "logística", "carreto", "rodovi"),
        "PIX TRANSPORTES",
        "fretes",
        "Fretes terceirizados sem CT-e vinculado",
        "Serviço de transporte operacional elegível a crédito pleno exigindo emissão de CT-e.",
    ),
    (
        ("oficina", "pecas", "peças", "manutencao", "manutenção", "frota", "empilhadeira", "pneu"),
        "OFICINA / PECAS",
        "manutencao_frota",
        "Manutenção de frota e equipamentos",
        "Manutenção e peças de ativo operacional geram crédito pleno com NF-e.",
    ),
    (
        ("equip", "dell", "lenovo", "informatica", "ti ", "notebook", "servidor", "papel", "papelaria", "suprimento", "suprimentos"),
        "COMPRA EQUIP / SUPRIM",
        "equipamentos_ti",
        "Equipamentos de TI, Suprimentos e Papelaria",
        "Aquisição de equipamentos e insumos operacionais elegível a crédito na entrada com NF-e.",
    ),
    (
        ("prestador", "consultoria", "terceiro", "contabil", "juridic", "servico", "serviço"),
        "PIX PRESTADORES",
        "servicos_terceiros",
        "Manutenção e Serviços Terceiros",
        "Serviço prestado por PJ ligado à atividade-fim gera crédito com NFS-e.",
    ),
]


def _parse_date_safe(date_str: str) -> datetime:
    try:
        return datetime.strptime(date_str[:10], "%Y-%m-%d")
    except ValueError:
        return datetime(2026, 6, 15)


def reconcile_ofx_with_xmls(
    transactions: Iterable[BankTransaction],
    xml_docs: Iterable[ParsedNfeDoc],
    annualize_factor: float = 1.0,
) -> list[OfxAuditItem]:
    """Cruza débitos do extrato com XMLs de entrada (evita dupla contagem) e classifica créditos."""
    entrada_xmls = [doc for doc in xml_docs if doc.direction == "entrada"]
    used_xml_keys: set[str] = set()
    audit_items: list[OfxAuditItem] = []

    for idx, tx in enumerate(transactions, start=1):
        if tx.amount >= 0:
            # Entradas financeiras (recebimentos) não são despesas creditáveis
            continue

        abs_val = round(abs(tx.amount) * annualize_factor, 2)
        raw_abs = abs(tx.amount)
        tx_dt = _parse_date_safe(tx.date)

        # 1. Tenta casar com XML de entrada (tolerância +-R$ 1,50 e +-7 dias)
        matched_doc: ParsedNfeDoc | None = None
        for doc in entrada_xmls:
            if doc.xml_key in used_xml_keys:
                continue
            val_diff = abs(doc.total_value - raw_abs)
            day_diff = abs((_parse_date_safe(doc.issue_date) - tx_dt).days)
            if val_diff <= 1.50 and day_diff <= 7:
                matched_doc = doc
                used_xml_keys.add(doc.xml_key)
                break

        if matched_doc is not None:
            audit_items.append(
                OfxAuditItem(
                    id=f"ofx_{idx:03d}",
                    date=tx.date,
                    raw_description=tx.description,
                    pattern_tag="XML CONCILIADO",
                    category="xml_conciliado",
                    group_label=f"Conciliado com NF ({matched_doc.issuer_name[:28]})",
                    annual_amount=abs_val,
                    status="conciliado_xml",
                    legal_reason=f"Pagamento já conciliado à chave {matched_doc.xml_key[:18]}... — excluído do ganho extra OFX para evitar dupla contagem.",
                    active=False,
                    matched_xml_key=matched_doc.xml_key,
                )
            )
            continue

        desc_lower = tx.description.lower()

        # 2. Verifica lista explícita de descartes legais
        matched_discard = None
        for kws, tag, cat, grp, reason in DISCARD_RULES:
            if any(kw in desc_lower for kw in kws):
                matched_discard = (tag, cat, grp, reason)
                break

        if matched_discard is not None:
            tag, cat, grp, reason = matched_discard
            audit_items.append(
                OfxAuditItem(
                    id=f"ofx_{idx:03d}",
                    date=tx.date,
                    raw_description=tx.description,
                    pattern_tag=tag,
                    category=cat,
                    group_label=grp,
                    annual_amount=abs_val,
                    status="descartado",
                    legal_reason=reason,
                    active=False,
                )
            )
            continue

        # 3. Verifica despesas operacionais elegíveis sem nota fiscal vinculada
        matched_elig = None
        for kws, tag, cat, grp, reason in ELIGIBLE_RULES:
            if any(kw in desc_lower for kw in kws):
                matched_elig = (tag, cat, grp, reason)
                break

        if matched_elig is not None:
            tag, cat, grp, reason = matched_elig
            audit_items.append(
                OfxAuditItem(
                    id=f"ofx_{idx:03d}",
                    date=tx.date,
                    raw_description=tx.description,
                    pattern_tag=tag,
                    category=cat,
                    group_label=grp,
                    annual_amount=abs_val,
                    status="elegivel",
                    legal_reason=reason,
                    active=True,
                )
            )
            continue

        # 4. Qualquer débito restante sem padrão claro vai para revisão manual do contador
        audit_items.append(
            OfxAuditItem(
                id=f"ofx_{idx:03d}",
                date=tx.date,
                raw_description=tx.description,
                pattern_tag="REVISAR ORIGEM",
                category="revisao_manual",
                group_label="Pagamentos sem nota a confirmar",
                annual_amount=abs_val,
                status="revisao",
                legal_reason="Lançamento sem XML e sem padrão claro no histórico; aguardando confirmação do contador.",
                active=False,
            )
        )

    return audit_items
