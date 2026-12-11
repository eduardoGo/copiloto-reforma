"""Parser de extratos bancários OFX 1.x (SGML), OFX 2.x (XML) e CSV."""

from __future__ import annotations

import csv
from dataclasses import dataclass
import io
import re
import xml.etree.ElementTree as ET


@dataclass
class BankTransaction:
    date: str  # YYYY-MM-DD
    amount: float  # negativo = saída/débito, positivo = entrada/crédito
    description: str
    fitid: str
    trntype: str = "DEBIT"


STMTTRN_RE = re.compile(r"<STMTTRN>(.*?)(?:</STMTTRN>|(?=<STMTTRN>)|(?=</BANKTRANLIST>))", re.DOTALL | re.IGNORECASE)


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
                    txs.append(
                        BankTransaction(
                            date=_normalize_ofx_date(fields.get("DTPOSTED", "")),
                            amount=amt,
                            description=fields.get("MEMO") or fields.get("NAME") or "Lançamento bancário",
                            fitid=fields.get("FITID") or f"OFX-{idx+1}",
                            trntype=fields.get("TRNTYPE") or ("DEBIT" if amt < 0 else "CREDIT"),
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
        txs_sgml.append(
            BankTransaction(
                date=dt,
                amount=amt,
                description=desc,
                fitid=fitid,
                trntype=trntype,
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
        txs.append(
            BankTransaction(
                date=dt,
                amount=amt,
                description=desc,
                fitid=f"CSV-{idx+1}",
                trntype="DEBIT" if amt < 0 else "CREDIT",
            )
        )
    return txs
