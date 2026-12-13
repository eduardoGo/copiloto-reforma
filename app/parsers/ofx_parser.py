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


def _parse_amount(raw: str) -> Optional[float]:
    """Converte valores monetários BR ('-6.643,00', 'R$ 1.200,50', '(500,00)') ou US ('-3554.76')."""
    txt = (raw or "").strip()
    if not txt or txt == "-":
        return None
    negative = False
    if txt.startswith("(") and txt.endswith(")"):
        negative = True
        txt = txt[1:-1].strip()
    txt = txt.replace("R$", "").replace(" ", "").replace("\u00a0", "")
    if txt.startswith("-"):
        negative = True
        txt = txt[1:]
    elif txt.startswith("+"):
        txt = txt[1:]
    if txt.endswith("-"):
        negative = True
        txt = txt[:-1]
    if not txt:
        return None

    if "," in txt and "." in txt:
        # Decide pelo último separador: '1.234,56' (BR) vs '1,234.56' (US)
        if txt.rfind(",") > txt.rfind("."):
            txt = txt.replace(".", "").replace(",", ".")
        else:
            txt = txt.replace(",", "")
    elif "," in txt:
        txt = txt.replace(",", ".")

    try:
        val = float(txt)
    except ValueError:
        return None
    return -abs(val) if negative else val


def _norm_header(name: str) -> str:
    import unicodedata

    norm = unicodedata.normalize("NFKD", (name or "")).encode("ascii", "ignore").decode("ascii")
    norm = re.sub(r"\s+", " ", norm.strip().lower())
    return norm


def _parse_csv_date(raw: str) -> Optional[str]:
    txt = (raw or "").strip().split(" ")[0]
    m_br = re.fullmatch(r"(\d{2})[/\-](\d{2})[/\-](\d{4})", txt)
    if m_br:
        return f"{m_br.group(3)}-{m_br.group(2)}-{m_br.group(1)}"
    m_iso = re.fullmatch(r"(\d{4})[/\-](\d{2})[/\-](\d{2})", txt)
    if m_iso:
        return f"{m_iso.group(1)}-{m_iso.group(2)}-{m_iso.group(3)}"
    return None


def _decode_csv_bytes(raw_bytes: bytes) -> str:
    try:
        return raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw_bytes.decode("cp1252", errors="replace")


def _detect_csv_header(lines: list[str]) -> tuple[int, str]:
    """Localiza a linha real de cabeçalho pulando preâmbulos de bancos (Inter, C6, Bradesco, Itaú)."""
    date_tokens = ("data", "date", "dt")
    other_tokens = (
        "valor",
        "amount",
        "descricao",
        "historico",
        "lancamento",
        "transacao",
        "titulo",
        "credito",
        "debito",
        "entrada",
        "saida",
    )
    for idx, line in enumerate(lines[:30]):
        stripped = line.strip()
        if not stripped:
            continue
        for delim in (";", ",", "\t"):
            if delim not in stripped:
                continue
            cols = [_norm_header(c) for c in next(csv.reader([stripped], delimiter=delim))]
            if len(cols) < 2:
                continue
            has_date = any(any(tok in c for tok in date_tokens) for c in cols)
            has_other = any(any(tok in c for tok in other_tokens) for c in cols)
            if has_date and has_other:
                return idx, delim
    # Fallback: primeira linha não-vazia
    first_non_empty = next((i for i, ln in enumerate(lines) if ln.strip()), 0)
    sample = lines[first_non_empty] if lines else ""
    delim = ";" if sample.count(";") >= sample.count(",") else ","
    return first_non_empty, delim


def _pick_col(
    norm_row: dict[str, str],
    candidates: tuple[str, ...],
    exclude_prefixes: tuple[str, ...] = (),
) -> str:
    for cand in candidates:
        if cand in norm_row and norm_row[cand]:
            return norm_row[cand]
    for key, val in norm_row.items():
        if not val:
            continue
        if exclude_prefixes and any(key.startswith(pref) for pref in exclude_prefixes):
            continue
        if any(cand in key for cand in candidates):
            return val
    return ""


def parse_bank_csv(raw_bytes: bytes) -> list[BankTransaction]:
    """Parser blindado para CSVs de bancos brasileiros (Inter, Nubank PJ, Cora, Bradesco, C6, Mercado Pago, Itaú, BB)."""
    text = _decode_csv_bytes(raw_bytes)
    lines = text.splitlines()
    if not lines:
        return []

    header_idx, delim = _detect_csv_header(lines)
    body = "\n".join(lines[header_idx:])
    reader = csv.DictReader(io.StringIO(body), delimiter=delim)

    txs: list[BankTransaction] = []
    for idx, row in enumerate(reader, start=1):
        norm = {_norm_header(k): (v or "").strip() for k, v in row.items() if k is not None}
        if not any(norm.values()):
            continue

        dt_raw = _pick_col(norm, ("data lancamento", "data contabil", "data", "date", "dt"))
        dt = _parse_csv_date(dt_raw)
        if dt is None:
            # Ignora rodapés/totais/linhas de saldo sem data válida
            continue

        # Valor único (Inter, Nubank, Cora, Mercado Pago) ou Crédito/Débito separados (C6, Bradesco, BB)
        val_raw = _pick_col(norm, ("valor", "amount"), exclude_prefixes=("saldo",))
        amt: Optional[float] = _parse_amount(val_raw) if val_raw else None
        if amt is None:
            credit_raw = _pick_col(norm, ("entrada", "credito"), exclude_prefixes=("saldo",))
            debit_raw = _pick_col(norm, ("saida", "debito"), exclude_prefixes=("saldo",))
            c_val = _parse_amount(credit_raw) if credit_raw else None
            d_val = _parse_amount(debit_raw) if debit_raw else None
            if c_val is None and d_val is None:
                continue
            c_num = abs(c_val) if c_val is not None else 0.0
            d_num = abs(d_val) if d_val is not None else 0.0
            if c_num == 0.0 and d_num == 0.0:
                continue
            amt = round(c_num - d_num, 2)

        # Monta descrição rica combinando colunas distintas (ex.: Histórico + Descrição no Inter; Título + Descrição no C6; Transação + Identificação na Cora)
        desc_parts: list[str] = []
        for col_cand in ("tipo transacao", "transacao", "historico", "titulo", "lancamento", "descricao", "identificacao"):
            val = _pick_col(norm, (col_cand,), exclude_prefixes=("data", "saldo"))
            if val and not any(val.lower() in existing.lower() or existing.lower() in val.lower() for existing in desc_parts):
                desc_parts.append(val)
        desc = " - ".join(desc_parts) if desc_parts else "Movimento CSV"

        fitid = _pick_col(norm, ("identificador", "fitid", "dcto", "id")) or f"CSV-{idx}"
        doc_source = " ".join(
            part
            for part in (
                desc,
                _pick_col(norm, ("cnpj",)),
                _pick_col(norm, ("cpf",)),
                _pick_col(norm, ("documento",)),
                _pick_col(norm, ("identificacao",)),
            )
            if part
        )
        doc, doc_type = extract_document_from_text(doc_source)
        txs.append(
            BankTransaction(
                date=dt,
                amount=amt,
                description=desc,
                fitid=fitid,
                trntype="DEBIT" if amt < 0 else "CREDIT",
                counterparty_doc=doc,
                counterparty_doc_type=doc_type,
            )
        )
    return txs
