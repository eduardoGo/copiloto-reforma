"""Parser de extratos bancários OFX 1.x (SGML), OFX 2.x (XML) e CSV com extração de CPF/CNPJ."""

from __future__ import annotations

import csv
from dataclasses import dataclass
import io
import re
from typing import Literal, Optional
import xml.etree.ElementTree as ET


@dataclass
class BankTransaction:
    date: str  # YYYY-MM-DD
    amount: float  # negativo = saída/débito, positivo = entrada/crédito
    description: str
    fitid: str
    trntype: str = "DEBIT"
    counterparty_doc: Optional[str] = None  # apenas dígitos (14=CNPJ ou 11=CPF)
    counterparty_doc_type: Optional[Literal["cnpj", "cpf"]] = None


STMTTRN_RE = re.compile(r"<STMTTRN>(.*?)(?:</STMTTRN>|(?=<STMTTRN>)|(?=</BANKTRANLIST>))", re.DOTALL | re.IGNORECASE)

_CNPJ_FORMATTED_RE = re.compile(r"(?<!\d)(\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2})(?!\d)")
_CNPJ_RAW_RE = re.compile(r"(?<!\d)(\d{14})(?!\d)")
_CPF_FORMATTED_RE = re.compile(r"(?<!\d)(\d{3}\.\d{3}\.\d{3}-\d{2})(?!\d)")
_CPF_RAW_RE = re.compile(r"(?<!\d)(\d{11})(?!\d)")


def is_valid_cnpj(value: str) -> bool:
    """Valida CNPJ (14 dígitos + dígitos verificadores módulo 11)."""
    digits = "".join(ch for ch in (value or "") if ch.isdigit())
    if len(digits) != 14 or len(set(digits)) == 1:
        return False

    def _calc_digit(base: str, weights: tuple[int, ...]) -> str:
        total = sum(int(d) * w for d, w in zip(base, weights))
        rem = total % 11
        return "0" if rem < 2 else str(11 - rem)

    d1 = _calc_digit(digits[:12], (5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2))
    d2 = _calc_digit(digits[:12] + d1, (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2))
    return digits[12:] == d1 + d2


def is_valid_cpf(value: str) -> bool:
    """Valida CPF (11 dígitos + dígitos verificadores módulo 11)."""
    digits = "".join(ch for ch in (value or "") if ch.isdigit())
    if len(digits) != 11 or len(set(digits)) == 1:
        return False

    def _calc_digit(base: str, start_weight: int) -> str:
        total = sum(int(d) * (start_weight - idx) for idx, d in enumerate(base))
        rem = (total * 10) % 11
        return "0" if rem == 10 else str(rem)

    d1 = _calc_digit(digits[:9], 10)
    d2 = _calc_digit(digits[:9] + d1, 11)
    return digits[9:] == d1 + d2


def extract_document_from_text(text: str) -> tuple[Optional[str], Optional[Literal["cnpj", "cpf"]]]:
    """Extrai o primeiro CNPJ (prioritário) ou CPF válido encontrado em um histórico bancário."""
    raw = text or ""
    for pattern in (_CNPJ_FORMATTED_RE, _CNPJ_RAW_RE):
        for match in pattern.finditer(raw):
            digits = "".join(ch for ch in match.group(1) if ch.isdigit())
            if is_valid_cnpj(digits):
                return digits, "cnpj"

    for pattern in (_CPF_FORMATTED_RE, _CPF_RAW_RE):
        for match in pattern.finditer(raw):
            digits = "".join(ch for ch in match.group(1) if ch.isdigit())
            if is_valid_cpf(digits):
                return digits, "cpf"

    return None, None


def _tag_value(block: str, tag: str) -> str:
    # Casa <TAG>VALOR até quebra de linha ou próxima tag '<'
    m = re.search(rf"<{tag}>\s*([^<\r\n]+)", block, re.IGNORECASE)
    return m.group(1).strip() if m else ""


def _normalize_ofx_date(raw_dt: str) -> str:
    digits = "".join(ch for ch in raw_dt if ch.isdigit())
    if len(digits) >= 8:
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"
    return "2026-06-15"


def _decode_ofx_bytes(raw_bytes: bytes) -> str:
    head = raw_bytes[:512].decode("ascii", errors="ignore").upper()
    if "CHARSET:1252" in head or "ISO-8859-1" in head:
        return raw_bytes.decode("cp1252", errors="replace")
    try:
        return raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return raw_bytes.decode("cp1252", errors="replace")


def parse_ofx(raw_bytes: bytes, filename: str = "extrato.ofx") -> list[BankTransaction]:
    """Faz parsing de OFX 1.x (SGML sem tags de fechamento) ou OFX 2.x (XML)."""
    text = _decode_ofx_bytes(raw_bytes)
    if not text.strip():
        return []

    # Se parecer OFX 2.x XML válido com namespace/root
    if text.lstrip().startswith("<?xml") or "</TRNAMT>" in text:
        try:
            xml_start = text.find("<OFX")
            xml_body = text[xml_start:] if xml_start >= 0 else text
            root = ET.fromstring(xml_body)
            txs: list[BankTransaction] = []
            for idx, node in enumerate(root.iter()):
                tag = node.tag.split("}", 1)[-1].upper()
                if tag == "STMTTRN":
                    fields = {child.tag.split("}", 1)[-1].upper(): (child.text or "").strip() for child in node}
                    amt_str = fields.get("TRNAMT", "0").replace(",", ".")
                    try:
                        amt = float(amt_str)
                    except ValueError:
                        continue
                    desc = fields.get("MEMO") or fields.get("NAME") or "Lançamento bancário"
                    doc, doc_type = extract_document_from_text(
                        f"{fields.get('NAME', '')} {fields.get('MEMO', '')}"
                    )
                    txs.append(
                        BankTransaction(
                            date=_normalize_ofx_date(fields.get("DTPOSTED", "")),
                            amount=amt,
                            description=desc,
                            fitid=fields.get("FITID") or f"OFX-{idx+1}",
                            trntype=fields.get("TRNTYPE") or ("DEBIT" if amt < 0 else "CREDIT"),
                            counterparty_doc=doc,
                            counterparty_doc_type=doc_type,
                        )
                    )
            if txs:
                return txs
        except ET.ParseError:
            pass

    # Fallback robusto para OFX 1.x SGML (padrão dos bancos brasileiros Itaú, BB, Bradesco, Santander, Cora)
    txs_sgml: list[BankTransaction] = []
    for idx, match in enumerate(STMTTRN_RE.finditer(text)):
        block = match.group(1)
        amt_raw = _tag_value(block, "TRNAMT").replace(",", ".")
        if not amt_raw:
            continue
        try:
            amt = float(amt_raw)
        except ValueError:
            continue
        memo = _tag_value(block, "MEMO")
        name = _tag_value(block, "NAME")
        desc = f"{name} {memo}".strip() if (name and memo and name.lower() not in memo.lower()) else (memo or name or "Lançamento OFX")
        fitid = _tag_value(block, "FITID") or f"SGML-{idx+1}"
        trntype = _tag_value(block, "TRNTYPE") or ("DEBIT" if amt < 0 else "CREDIT")
        dt = _normalize_ofx_date(_tag_value(block, "DTPOSTED"))
        doc, doc_type = extract_document_from_text(desc)
        txs_sgml.append(
            BankTransaction(
                date=dt,
                amount=amt,
                description=desc,
                fitid=fitid,
                trntype=trntype,
                counterparty_doc=doc,
                counterparty_doc_type=doc_type,
            )
        )
    return txs_sgml


def parse_bank_csv(raw_bytes: bytes) -> list[BankTransaction]:
    """Suporte a CSV simples com colunas (data, descricao, valor)."""
    text = raw_bytes.decode("utf-8", errors="ignore")
    dialect = ";" if text.count(";") > text.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=dialect)
    txs: list[BankTransaction] = []
    for idx, row in enumerate(reader):
        norm = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
        dt = norm.get("data") or norm.get("date") or "2026-06-15"
        if "/" in dt:
            parts = dt.split("/")
            if len(parts) == 3:
                dt = f"{parts[2]}-{parts[1].zfill(2)}-{parts[0].zfill(2)}"
        desc = norm.get("descricao") or norm.get("descrição") or norm.get("historico") or norm.get("description") or "Movimento CSV"
        val_raw = norm.get("valor") or norm.get("amount") or "0"
        val_clean = val_raw.replace("R$", "").replace(" ", "")
        if "," in val_clean and "." in val_clean:
            val_clean = val_clean.replace(".", "").replace(",", ".")
        elif "," in val_clean:
            val_clean = val_clean.replace(",", ".")
        try:
            amt = float(val_clean)
        except ValueError:
            continue
        doc_source = f"{desc} {norm.get('cnpj', '')} {norm.get('cpf', '')} {norm.get('documento', '')}"
        doc, doc_type = extract_document_from_text(doc_source)
        txs.append(
            BankTransaction(
                date=dt,
                amount=amt,
                description=desc,
                fitid=f"CSV-{idx+1}",
                trntype="DEBIT" if amt < 0 else "CREDIT",
                counterparty_doc=doc,
                counterparty_doc_type=doc_type,
            )
        )
    return txs
