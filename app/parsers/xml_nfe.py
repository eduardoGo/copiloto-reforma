"""Parser XML para NF-e / NFC-e / CT-e / NFS-e simplificado usando stdlib ElementTree."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional
import xml.etree.ElementTree as ET

from app.models.dossie_state import IcmsStExceptionItem

ST_CSTS = {"10", "30", "60", "70"}
ST_CSOSNS = {"201", "202", "203", "500"}


@dataclass
class ParsedNfeItem:
    prod_code: str
    description: str
    ncm: str
    cfop: str
    cst: str
    value: float
    icms_value: float
    icms_st_value: float
    is_icms_st: bool


@dataclass
class ParsedNfeDoc:
    xml_key: str
    doc_type: str  # "NFE" | "NFSE" | "CTE"
    direction: str  # "entrada" | "saida" | "desconhecido"
    issue_date: str
    issuer_cnpj: str
    issuer_name: str
    issuer_crt: str  # "1"=Simples, "2"=Simples excesso, "3"=Regime Normal
    dest_cnpj: str
    dest_name: str
    total_value: float
    icms_total: float
    icms_st_total: float
    items: list[ParsedNfeItem] = field(default_factory=list)


def _strip_ns(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _find_child(elem: Optional[ET.Element], name: str) -> Optional[ET.Element]:
    if elem is None:
        return None
    for child in elem:
        if _strip_ns(child.tag) == name:
            return child
    return None


def _find_all(elem: Optional[ET.Element], name: str) -> list[ET.Element]:
    if elem is None:
        return []
    return [el for el in elem.iter() if _strip_ns(el.tag) == name]


def _text(elem: Optional[ET.Element], name: str, default: str = "") -> str:
    child = _find_child(elem, name)
    if child is not None and child.text:
        return child.text.strip()
    return default


def _float(elem: Optional[ET.Element], name: str, default: float = 0.0) -> float:
    raw = _text(elem, name, "")
    if not raw:
        return default
    try:
        return float(raw.replace(",", "."))
    except ValueError:
        return default


def _digits(value: str) -> str:
    return "".join(ch for ch in value if ch.isdigit())


def _mask_cnpj(cnpj: str) -> str:
    d = _digits(cnpj)
    if len(d) != 14:
        return cnpj
    return f"{d[:2]}.***.***/{d[8:12]}-{d[12:]}"


class NonFiscalXmlError(ValueError):
    """XML válido de evento/protocolo (CC-e, cancelamento, MDF-e) sem itens fiscais de receita ou compra."""


def parse_nfe_xml(xml_bytes: bytes, company_cnpj: str = "", filename: str = "") -> ParsedNfeDoc:
    """Extrai dados fiscais de XML NF-e, CT-e ou NFS-e (padrão ABRASF)."""
    root = ET.fromstring(xml_bytes)
    root_name = _strip_ns(root.tag)

    # Eventos fiscais (Carta de Correção CC-e, Manifestação, Cancelamento, MDF-e)
    if (
        "Evento" in root_name
        or "Mdfe" in root_name
        or "MDFe" in root_name
        or _find_all(root, "infEvento")
        or _find_all(root, "infMDFe")
    ):
        raise NonFiscalXmlError(f"XML de evento/manifesto sem apuração direta ({filename})")

    # Suporte real a CT-e (<infCte> precisa vir ANTES de <infNFe>, pois CT-e referencia notas transportadas!)
    cte_list = _find_all(root, "infCte")
    if cte_list:
        inf_cte = cte_list[0]
        xml_key = inf_cte.attrib.get("Id", "").replace("CTe", "") or filename or "CTE-SEM-CHAVE"
        ide = _find_child(inf_cte, "ide")
        dh_emi = (_text(ide, "dhEmi") or _text(ide, "dEmi") or "2026-06-15")[:10]
        cfop = _text(ide, "CFOP", "5353")
        nat_op = _text(ide, "natOp", "Prestação de Serviço de Transporte")

        emit = _find_child(inf_cte, "emit")
        emit_cnpj = _text(emit, "CNPJ") or _text(emit, "CPF")
        emit_name = _text(emit, "xNome", "Transportadora Emitente")
        emit_crt = _text(emit, "CRT", "3")

        dest = _find_child(inf_cte, "dest")
        rem = _find_child(inf_cte, "rem")
        dest_cnpj = _text(dest, "CNPJ") or _text(rem, "CNPJ") or _text(dest, "CPF")
        dest_name = _text(dest, "xNome") or _text(rem, "xNome", "Tomador")

        comp_digits = _digits(company_cnpj)
        direction = "entrada"
        if comp_digits and _digits(emit_cnpj) == comp_digits:
            direction = "saida"
        elif comp_digits and (_digits(_text(dest, "CNPJ")) == comp_digits or _digits(_text(rem, "CNPJ")) == comp_digits):
            direction = "entrada"

        v_prest = _find_child(inf_cte, "vPrest")
        v_tot = _float(v_prest, "vTPrest") or _float(v_prest, "vRec")

        imp = _find_child(inf_cte, "imp")
        icms_block = _find_child(imp, "ICMS")
        cst_val = "00"
        v_icms_val = 0.0
        if icms_block is not None and len(list(icms_block)) > 0:
            inner_icms = list(icms_block)[0]
            cst_val = _text(inner_icms, "CST") or _text(inner_icms, "CSOSN") or "00"
            v_icms_val = _float(inner_icms, "vICMS")

        return ParsedNfeDoc(
            xml_key=xml_key,
            doc_type="CTE",
            direction=direction,
            issue_date=dh_emi,
            issuer_cnpj=emit_cnpj,
            issuer_name=emit_name,
            issuer_crt=emit_crt,
            dest_cnpj=dest_cnpj,
            dest_name=dest_name,
            total_value=round(v_tot, 2),
            icms_total=round(v_icms_val, 2),
            icms_st_total=0.0,
            items=[
                ParsedNfeItem(
                    prod_code="CTE-FRETE",
                    description=nat_op,
                    ncm="00000000",
                    cfop=cfop,
                    cst=cst_val,
                    value=round(v_tot, 2),
                    icms_value=round(v_icms_val, 2),
                    icms_st_value=0.0,
                    is_icms_st=False,
                )
            ],
        )

    # Suporte básico para NFS-e (CompNfse / InfNfse)
    if "Nfse" in root_name or _find_all(root, "InfNfse"):
        inf = _find_all(root, "InfNfse")[0]
        numero = _text(inf, "Numero", filename or "NFSE-001")
        data_raw = _text(inf, "DataEmissao", "2026-06-15")[:10]
        prestador = _find_child(inf, "PrestadorServico")
        id_prest = _find_child(prestador, "IdentificacaoPrestador") if prestador is not None else None
        emit_cnpj = _text(id_prest, "Cnpj") or _text(_find_child(inf, "CpfCnpj"), "Cnpj")
        emit_name = _text(prestador, "RazaoSocial", "Prestador NFS-e")
        tomador = _find_child(inf, "TomadorServico")
        id_tom = _find_child(tomador, "IdentificacaoTomador") if tomador is not None else None
        cpf_cnpj_tom = _find_child(id_tom, "CpfCnpj") if id_tom is not None else None
        dest_cnpj = _text(cpf_cnpj_tom, "Cnpj")
        dest_name = _text(tomador, "RazaoSocial", "Tomador")
        servico = _find_child(inf, "Servico")
        valores = _find_child(servico, "Valores") if servico is not None else None
        vnf = _float(valores, "ValorServicos")
        comp_digits = _digits(company_cnpj)
        direction = "entrada"
        if comp_digits and _digits(emit_cnpj) == comp_digits:
            direction = "saida"
        elif comp_digits and _digits(dest_cnpj) == comp_digits:
            direction = "entrada"
        return ParsedNfeDoc(
            xml_key=f"NFSE-{numero}",
            doc_type="NFSE",
            direction=direction,
            issue_date=data_raw,
            issuer_cnpj=emit_cnpj,
            issuer_name=emit_name,
            issuer_crt="1" if _text(inf, "OptanteSimplesNacional") == "1" else "3",
            dest_cnpj=dest_cnpj,
            dest_name=dest_name,
            total_value=vnf,
            icms_total=0.0,
            icms_st_total=0.0,
            items=[
                ParsedNfeItem(
                    prod_code="SERV",
                    description=_text(servico, "Discriminacao", "Serviço prestado"),
                    ncm="00000000",
                    cfop="0000",
                    cst="00",
                    value=vnf,
                    icms_value=0.0,
                    icms_st_value=0.0,
                    is_icms_st=False,
                )
            ],
        )

    # NF-e / nfeProc padrão SEFAZ
    inf_list = _find_all(root, "infNFe")
    if not inf_list:
        raise NonFiscalXmlError(f"XML não reconhecido como NF-e, CT-e ou NFS-e ({filename})")
    inf = inf_list[0]
    xml_key = inf.attrib.get("Id", "").replace("NFe", "") or filename or "SEM-CHAVE"

    ide = _find_child(inf, "ide")
    tp_nf = _text(ide, "tpNF", "1")  # 0=entrada, 1=saida na visão do emitente
    dh_emi = (_text(ide, "dhEmi") or _text(ide, "dEmi") or "2026-06-15")[:10]

    emit = _find_child(inf, "emit")
    emit_cnpj = _text(emit, "CNPJ") or _text(emit, "CPF")
    emit_name = _text(emit, "xNome", "Emitente Desconhecido")
    emit_crt = _text(emit, "CRT", "3")

    dest = _find_child(inf, "dest")
    dest_cnpj = _text(dest, "CNPJ") or _text(dest, "CPF")
    dest_name = _text(dest, "xNome", "Destinatário")

    comp_digits = _digits(company_cnpj)
    if comp_digits:
        if _digits(emit_cnpj) == comp_digits:
            direction = "saida" if tp_nf == "1" else "entrada"
        elif _digits(dest_cnpj) == comp_digits:
            direction = "entrada"
        else:
            direction = "entrada" if tp_nf == "0" else "saida"
    else:
        direction = "entrada" if tp_nf == "0" else "saida"

    total = _find_child(inf, "total")
    icms_tot = _find_child(total, "ICMSTot")
    v_nf = _float(icms_tot, "vNF")
    v_icms_tot = _float(icms_tot, "vICMS")
    v_st_tot = _float(icms_tot, "vST")

    items: list[ParsedNfeItem] = []
    for det in _find_all(inf, "det"):
        prod = _find_child(det, "prod")
        imposto = _find_child(det, "imposto")
        icms_block = _find_child(imposto, "ICMS")
        cst_val = ""
        v_icms_item = 0.0
        v_st_item = 0.0
        if icms_block is not None and len(list(icms_block)) > 0:
            inner_icms = list(icms_block)[0]
            cst_val = _text(inner_icms, "CST") or _text(inner_icms, "CSOSN")
            v_icms_item = _float(inner_icms, "vICMS")
            v_st_item = _float(inner_icms, "vICMSST") + _float(inner_icms, "vICMSSTRet")

        v_prod = _float(prod, "vProd")
        cfop = _text(prod, "CFOP")
        is_st = (cst_val in ST_CSTS) or (cst_val in ST_CSOSNS) or (v_st_item > 0) or cfop in {"5401", "5403", "5405", "6401", "6403", "6404"}
        items.append(
            ParsedNfeItem(
                prod_code=_text(prod, "cProd"),
                description=_text(prod, "xProd", "Item NF-e"),
                ncm=_text(prod, "NCM", "00000000"),
                cfop=cfop,
                cst=cst_val or "00",
                value=v_prod,
                icms_value=v_icms_item,
                icms_st_value=v_st_item,
                is_icms_st=is_st,
            )
        )

    if v_nf == 0.0 and items:
        v_nf = sum(it.value for it in items)

    return ParsedNfeDoc(
        xml_key=xml_key,
        doc_type="NFE",
        direction=direction,
        issue_date=dh_emi,
        issuer_cnpj=emit_cnpj,
        issuer_name=emit_name,
        issuer_crt=emit_crt,
        dest_cnpj=dest_cnpj,
        dest_name=dest_name,
        total_value=round(v_nf, 2),
        icms_total=round(v_icms_tot, 2),
        icms_st_total=round(v_st_tot, 2),
        items=items,
    )


def summarize_parsed_nfe_docs(docs: list[ParsedNfeDoc]) -> dict:
    """Agrega receitas de saída, compras com NF, fornecedores do Simples e exceções ICMS-ST."""
    sales_total = 0.0
    sales_st_value = 0.0
    purchases_total = 0.0
    purchases_simples_total = 0.0
    icms_st_exceptions: list[IcmsStExceptionItem] = []
    suppliers_map: dict[str, dict] = {}

    for doc in docs:
        if doc.direction == "saida":
            sales_total += doc.total_value
            doc_has_st = any(it.is_icms_st for it in doc.items) or doc.icms_st_total > 0
            if doc_has_st:
                sales_st_value += doc.total_value
        else:
            purchases_total += doc.total_value
            if doc.issuer_crt == "1":
                purchases_simples_total += doc.total_value
                key = _digits(doc.issuer_cnpj) or doc.issuer_name
                if key not in suppliers_map:
                    suppliers_map[key] = {
                        "cnpj_masked": _mask_cnpj(doc.issuer_cnpj) if _digits(doc.issuer_cnpj) else doc.issuer_cnpj,
                        "supplier_name": doc.issuer_name,
                        "annual_purchases": 0.0,
                        "xml_count": 0,
                    }
                suppliers_map[key]["annual_purchases"] += doc.total_value
                suppliers_map[key]["xml_count"] += 1

        for it in doc.items:
            if it.is_icms_st:
                icms_st_exceptions.append(
                    IcmsStExceptionItem(
                        xml_key=doc.xml_key,
                        issue_date=doc.issue_date,
                        ncm=it.ncm,
                        cfop=it.cfop,
                        cst=it.cst,
                        product_desc=it.description,
                        value=round(it.value, 2),
                        icms_st_value=round(it.icms_st_value, 2),
                        note=f"Item {doc.direction} com CST/CSOSN {it.cst} (ST) — conferir estoque de abertura",
                    )
                )

    st_share = (sales_st_value / sales_total) if sales_total > 0 else (
        sum(e.value for e in icms_st_exceptions) / max(purchases_total + sales_total, 1.0)
    )
    return {
        "sales_total": round(sales_total, 2),
        "purchases_total": round(purchases_total, 2),
        "purchases_simples_total": round(purchases_simples_total, 2),
        "cmv_simples_share": round(purchases_simples_total / purchases_total, 4) if purchases_total > 0 else 0.0,
        "simples_suppliers": list(suppliers_map.values()),
        "icms_st_exceptions": icms_st_exceptions,
        "icms_st_sales_share": round(min(1.0, st_share), 4),
    }
