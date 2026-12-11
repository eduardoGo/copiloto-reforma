"""Camada de anonimização reversível LGPD antes de envio de contexto para LLMs."""

from __future__ import annotations

import copy
import re
from typing import Any

from app.models.dossie_state import DossieInputs, DossieState

CNPJ_RE = re.compile(r"\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b|\b\d{14}\b")
CPF_RE = re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b")
ACCOUNT_RE = re.compile(r"\b(?:AG|CONTA|CC|CTA)[-:\s]*\d{3,10}(?:-\d)?\b", re.IGNORECASE)


class LgpdAnonymizer:
    """Mascara dados identificáveis de clientes/fornecedores e reverte tokens na resposta."""

    def __init__(self, inputs: DossieInputs) -> None:
        self.enabled = inputs.anonymization_active
        self._real_to_token: dict[str, str] = {}
        self._token_to_real: dict[str, str] = {}
        self._counter = 1

        if not self.enabled:
            return

        if inputs.client_name:
            self._register(inputs.client_name, "[CLIENTE_ANON]")
            # Também registra nome sem sufixo societário comum para pegar citações parciais
            short_name = re.sub(r"\s+(Ltda\.?|S/?A|ME|EPP)\s*$", "", inputs.client_name, flags=re.IGNORECASE).strip()
            if short_name and short_name != inputs.client_name and len(short_name) >= 4:
                self._register(short_name, "[CLIENTE_ANON]")

        if inputs.cnpj:
            self._register(inputs.cnpj, "[CNPJ_CLIENTE]")

        for idx, supplier in enumerate(inputs.simples_suppliers, start=1):
            if supplier.supplier_name:
                self._register(supplier.supplier_name, f"[FORNECEDOR_{idx:02d}]")
            if supplier.cnpj_masked and "*" not in supplier.cnpj_masked:
                self._register(supplier.cnpj_masked, f"[CNPJ_FORN_{idx:02d}]")

    def _register(self, real_value: str, token: str) -> str:
        clean = real_value.strip()
        if not clean:
            return clean
        if clean in self._real_to_token:
            return self._real_to_token[clean]
        # Garante token único se já existir mapeamento reverso diferente
        final_token = token
        if final_token in self._token_to_real and self._token_to_real[final_token] != clean:
            final_token = f"{token[:-1]}_{self._counter}]"
            self._counter += 1
        self._real_to_token[clean] = final_token
        self._token_to_real[final_token] = clean
        return final_token

    def anonymize_text(self, text: str) -> str:
        if not self.enabled or not text:
            return text
        result = text

        # Substitui termos mais longos primeiro para evitar colisões parciais
        for real_val in sorted(self._real_to_token.keys(), key=len, reverse=True):
            token = self._real_to_token[real_val]
            result = re.sub(re.escape(real_val), token, result, flags=re.IGNORECASE)

        def _replace_cnpj(match: re.Match[str]) -> str:
            val = match.group(0)
            if val in self._real_to_token:
                return self._real_to_token[val]
            tok = f"[CNPJ_{self._counter:02d}]"
            self._counter += 1
            return self._register(val, tok)

        def _replace_cpf(match: re.Match[str]) -> str:
            val = match.group(0)
            if val in self._real_to_token:
                return self._real_to_token[val]
            tok = f"[CPF_{self._counter:02d}]"
            self._counter += 1
            return self._register(val, tok)

        def _replace_account(match: re.Match[str]) -> str:
            val = match.group(0)
            if val in self._real_to_token:
                return self._real_to_token[val]
            tok = f"[CONTA_{self._counter:02d}]"
            self._counter += 1
            return self._register(val, tok)

        result = CNPJ_RE.sub(_replace_cnpj, result)
        result = CPF_RE.sub(_replace_cpf, result)
        result = ACCOUNT_RE.sub(_replace_account, result)
        return result

    def deanonymize_text(self, text: str) -> str:
        if not self.enabled or not text:
            return text
        result = text
        for token, real_val in self._token_to_real.items():
            result = result.replace(token, real_val)
        return result

    def anonymize_payload(self, obj: Any) -> Any:
        if not self.enabled:
            return obj
        if isinstance(obj, str):
            return self.anonymize_text(obj)
        if isinstance(obj, list):
            return [self.anonymize_payload(item) for item in obj]
        if isinstance(obj, dict):
            return {k: self.anonymize_payload(v) for k, v in obj.items()}
        return obj

    def export_llm_safe_summary(self, state: DossieState) -> dict[str, Any]:
        """Retorna visão sanitizada do dossiê pronta para envio a provedor de LLM."""
        payload = {
            "case_template": state.case_template,
            "inputs": {
                "client_name": state.inputs.client_name,
                "cnpj": state.inputs.cnpj,
                "sector": state.inputs.sector,
                "uf": state.inputs.uf,
                "b2b_share_pct": state.inputs.b2b_share_pct,
                "current_regime": state.inputs.current_regime,
                "annual_revenue": state.inputs.annual_revenue,
                "annual_payroll": state.inputs.annual_payroll,
                "cmv_total": state.inputs.cmv_total,
                "lair_annual": state.inputs.lair_annual,
                "icms_st_sales_share": state.inputs.icms_st_sales_share,
                "ofx_items": [item.model_dump() for item in state.inputs.ofx_items],
                "simples_suppliers": [s.model_dump() for s in state.inputs.simples_suppliers],
                "icms_st_exceptions": [e.model_dump() for e in state.inputs.icms_st_exceptions],
            },
            "calculated": state.calculated.model_dump(),
            "editorial": state.editorial.model_dump(),
        }
        return self.anonymize_payload(copy.deepcopy(payload))
