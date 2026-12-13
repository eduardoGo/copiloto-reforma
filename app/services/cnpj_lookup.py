"""Consulta pública de CNPJ (BrasilAPI) com cache SQLite e classificação CNAE/MEI/Simples."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from typing import Callable, Optional

import httpx

from app.parsers.ofx_parser import is_valid_cnpj
from app.storage import Storage

BRASILAPI_CNPJ_URL = "https://brasilapi.com.br/api/cnpj/v1/{cnpj}"

_PERSONAL_CNAE_KEYWORDS: tuple[str, ...] = (
    "restaurante",
    "lanchonete",
    "bar ",
    "bares",
    "churrasc",
    "padaria",
    "confeitaria",
    "supermercado",
    "hipermercado",
    "minimercado",
    "academia",
    "condicionamento fisico",
    "condicionamento físico",
    "hotel",
    "pousada",
    "motel",
    "clube",
    "entretenimento",
    "cabeleireiro",
    "estetica",
    "estética",
    "vestuario",
    "vestuário",
    "joalheria",
    "bebidas",
)

_OPERATIONAL_CNAE_KEYWORDS: tuple[str, ...] = (
    "software",
    "programas de computador",
    "desenvolvimento de sistemas",
    "tecnologia",
    "processamento de dados",
    "hospedagem na internet",
    "portal",
    "provedor",
    "telecomunica",
    "transporte",
    "carga",
    "logistica",
    "logística",
    "armazenamento",
    "aluguel",
    "locacao",
    "locação",
    "imobili",
    "manutencao",
    "manutenção",
    "reparacao",
    "reparação",
    "oficina",
    "pecas",
    "peças",
    "consultoria",
    "contabil",
    "contábil",
    "auditoria",
    "juridic",
    "jurídic",
    "advocacia",
    "publicidade",
    "marketing",
    "engenharia",
    "arquitetura",
    "energia eletrica",
    "energia elétrica",
    "atacad",
    "fabricacao",
    "fabricação",
    "industria",
    "indústria",
    "equipamentos",
    "informatica",
    "informática",
    "limpeza",
    "seguranca",
    "segurança",
    "vigilancia",
    "vigilância",
)


@dataclass
class CnpjProfile:
    cnpj: str
    razao_social: str
    nome_fantasia: str = ""
    cnae_code: str = ""
    cnae_description: str = ""
    simples_optante: Optional[bool] = None
    mei_optante: Optional[bool] = None
    source: str = "brasilapi"

    @property
    def display_name(self) -> str:
        name = (self.nome_fantasia or self.razao_social or f"CNPJ {self.cnpj}").strip()
        return name[:38]


def _digits(value: str) -> str:
    return "".join(ch for ch in (value or "") if ch.isdigit())


def _lookup_disabled() -> bool:
    return (os.getenv("COPILOTO_DISABLE_CNPJ_LOOKUP") or "").strip().lower() in ("1", "true", "yes", "on")


def lookup_cnpj_profile(
    cnpj: str,
    storage: Optional[Storage] = None,
    timeout: float = 2.5,
) -> Optional[CnpjProfile]:
    """Consulta CNPJ em cache local ou BrasilAPI; retorna None silenciosamente em caso de falha."""
    digits = _digits(cnpj)
    if not is_valid_cnpj(digits):
        return None

    if storage is not None:
        cached = storage.get_cached_cnpj(digits)
        if cached:
            try:
                data = json.loads(cached)
                return CnpjProfile(**data)
            except Exception:
                pass

    if _lookup_disabled():
        return None

    url = BRASILAPI_CNPJ_URL.format(cnpj=digits)
    try:
        resp = httpx.get(
            url,
            timeout=timeout,
            headers={"Accept": "application/json", "User-Agent": "CopilotoReforma/0.1"},
        )
        if resp.status_code != 200:
            return None
        payload = resp.json()
        if not isinstance(payload, dict):
            return None
    except Exception:
        return None

    profile = CnpjProfile(
        cnpj=digits,
        razao_social=str(payload.get("razao_social") or "").strip(),
        nome_fantasia=str(payload.get("nome_fantasia") or "").strip(),
        cnae_code=str(payload.get("cnae_fiscal") or "").strip(),
        cnae_description=str(payload.get("cnae_fiscal_descricao") or "").strip(),
        simples_optante=payload.get("opcao_pelo_simples")
        if isinstance(payload.get("opcao_pelo_simples"), bool)
        else None,
        mei_optante=payload.get("opcao_pelo_mei") if isinstance(payload.get("opcao_pelo_mei"), bool) else None,
        source="brasilapi",
    )
    if not profile.razao_social and not profile.nome_fantasia:
        return None

    if storage is not None:
        try:
            storage.save_cached_cnpj(digits, json.dumps(asdict(profile), ensure_ascii=False))
        except Exception:
            pass

    return profile


def build_cached_cnpj_resolver(
    storage: Optional[Storage],
    exclude_cnpj: str = "",
    max_lookups: int = 15,
    timeout: float = 2.5,
) -> Callable[[str], Optional[CnpjProfile]]:
    """Cria resolver com cache em memória + SQLite, limite por upload e proteção do CNPJ do cliente."""
    excluded = _digits(exclude_cnpj)
    memo: dict[str, Optional[CnpjProfile]] = {}
    lookups_done = 0

    def _resolve(raw_cnpj: str) -> Optional[CnpjProfile]:
        nonlocal lookups_done
        digits = _digits(raw_cnpj)
        if not digits or digits == excluded or not is_valid_cnpj(digits):
            return None
        if digits in memo:
            return memo[digits]

        # Tenta cache SQLite antes de descontar do limite de rede
        if storage is not None:
            cached = storage.get_cached_cnpj(digits)
            if cached:
                try:
                    prof = CnpjProfile(**json.loads(cached))
                    memo[digits] = prof
                    return prof
                except Exception:
                    pass

        if lookups_done >= max_lookups:
            memo[digits] = None
            return None

        lookups_done += 1
        prof = lookup_cnpj_profile(digits, storage=storage, timeout=timeout)
        memo[digits] = prof
        return prof

    return _resolve


def classify_cnpj_profile(profile: CnpjProfile) -> tuple[str, str, str, str, str, bool]:
    """Classifica fornecedor a partir de CNAE + regime (MEI/Simples) para o reconciliador OFX.

    Retorna: (status, pattern_tag, category, group_label, legal_reason, active)
    """
    nome = profile.display_name
    cnae_desc = (profile.cnae_description or "atividade não informada").strip()
    cnae_low = f" {cnae_desc.lower()} "

    if profile.mei_optante is True:
        reason = (
            f"Fornecedor {nome} é MEI (CNAE: {cnae_desc}) — compras de MEI não geram crédito de CBS/IBS na LC 214/2025."
        )[:220]
        return ("descartado", "FORNECEDOR MEI", "fornecedor_mei", f"Fornecedor MEI: {nome}"[:70], reason, False)

    if any(kw in cnae_low for kw in _PERSONAL_CNAE_KEYWORDS):
        reason = (
            f"Fornecedor {nome} (CNAE: {cnae_desc}) — despesa provável de uso/consumo pessoal vedada pelo art. 57 da LC 214/2025."
        )[:220]
        return ("descartado", "CNAE USO PESSOAL", "uso_pessoal", f"Uso pessoal (CNAE): {nome}"[:70], reason, False)

    if profile.simples_optante is True:
        reason = (
            f"Fornecedor {nome} (Simples · CNAE: {cnae_desc}) — crédito reduzido (~2,2% em 2027) salvo se optar pelo Simples Híbrido; confirmar NF."
        )[:220]
        return ("revisao", "CNPJ SIMPLES", "fornecedor_simples", f"Revisar (Simples): {nome}"[:70], reason, False)

    if any(kw in cnae_low for kw in _OPERATIONAL_CNAE_KEYWORDS):
        reason = (
            f"Fornecedor PJ {nome} (CNAE: {cnae_desc}) — atividade compatível com crédito de CBS/IBS; confirmar se há NF válida contra o CNPJ."
        )[:220]
        return ("revisao", "CNPJ OPERACIONAL", "cnpj_operacional", f"Revisar NF: {nome}"[:70], reason, False)

    reason = (
        f"Fornecedor {nome} (CNAE: {cnae_desc}) identificado no extrato sem XML; confirmar se é despesa operacional com NF."
    )[:220]
    return ("revisao", "CNPJ IDENTIFICADO", "revisao_manual", f"Revisar: {nome}"[:70], reason, False)
