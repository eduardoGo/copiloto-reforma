"""Assistente de classificação de despesas OFX (apenas sugestão, sem mutar estado)."""

from __future__ import annotations

import json
import os
import re
from typing import Literal
import urllib.request

from app.core.privacy import LgpdAnonymizer
from app.models.dossie_state import DossieState, OfxAuditItem, OfxClassificationSuggestion

_DECISION_LABELS: dict[str, str] = {
    "confirmar": "Sugestão: Incluir (gera crédito)",
    "descartar": "Sugestão: Descartar (R$ 0 — não gera crédito)",
    "pendente": "Sugestão: Manter pendente (faltam detalhes)",
}

_PF_PATTERN = re.compile(
    r"(\bpessoa\s+f[íi]sica\b|\bpf\b|\bcpf\b|\bsem\s+nota\b|\bsem\s+nf\b|\binformal\b|\bpor\s+fora\b|\brecibo\s+simples\b|\baut[ôo]nomo\s+sem\s+(nf|nota|recibo)\b)",
    re.IGNORECASE,
)

_PERSONAL_PATTERN = re.compile(
    r"(\balmo[çc]o\b|\bjantar\b|\brestaurante|\bifood\b|\blanche|\bsupermercad|\bpessoal\b|\bs[óo]cio|\bdiretoria\b|\bbrinde|\bpresente\b|\bconfraterniz|\bviagem\s+pessoal\b|\bf[ée]rias\b|\bacademia\b|\bescola\b|\bclube\b|\bchurrasc|\bbar\b|\blazer\b)",
    re.IGNORECASE,
)

_NON_CREDIT_FIN_PATTERN = re.compile(
    r"(\bfolha\b|\bsal[áa]rio|\bpr[óo]-?labore\b|\bfgts\b|\binss\b|\brescis|\bvale\s+refei|\bvale\s+aliment|\blucro|\bdividendo|\bdarf\b|\bdas\b|\bgnre\b|\biptu\b|\bipva\b|\bimposto|\btaxa\s+banc|\btarifa|\bmulta|\bjuros\b|\biof\b|\bempr[ée]stim|\bfinanciamento|\bsaque\b|\btransfer[êe]ncia\s+pr[óo]pria|\bmesma\s+titularidade|\baplica[çc][ãa]o\b|\bresgate\b)",
    re.IGNORECASE,
)

_ELIGIBLE_CATEGORIES: list[tuple[re.Pattern[str], str, str, str]] = [
    (
        re.compile(r"(\bfrete|\btransporte|\blog[íi]stica|\bentrega|\bct-?e\b|\bmotoboy|\bcarreto)", re.IGNORECASE),
        "Fretes e logística operacional",
        "Serviço de transporte operacional ligado à entrega/operação gera crédito pleno de CBS/IBS mediante CT-e ou NFS-e de PJ.",
        "Confirmar emissão de CT-e ou NFS-e contra o CNPJ da empresa.",
    ),
    (
        re.compile(r"(\boficina|\bmec[âa]nic|\bmanuten[çc][ãa]o|\bconserto|\bcaminh[ãa]o|\bfrota\b|\bempilhadeira|\bpe[çc]a|\bpneu|\breparo)", re.IGNORECASE),
        "Manutenção de frota e equipamentos",
        "Manutenção e peças de veículos ou máquinas operacionais geram crédito integral de CBS/IBS mediante NF-e/NFS-e.",
        "Verificar se o bem pertence à operação (não veículo particular de sócio) e exigir NF-e/NFS-e.",
    ),
    (
        re.compile(r"(\baluguel|\bloca[çc][ãa]o|\bgalp[ãa]o|\bdep[óo]sito|\bescrit[óo]rio|\bsala\s+comercial|\bimobili[áa]ria)", re.IGNORECASE),
        "Aluguel comercial PJ (redutor 70% LC 214)",
        "Locação de imóvel comercial PJ gera crédito com redutor de 70% na CBS/IBS (~3,15% em 2027 / ~8,1% em 2033). Condomínio não gera crédito.",
        "Confirmar que o locador é PJ (contribuinte regular) e excluir taxa de condomínio da base.",
    ),
    (
        re.compile(r"(\bsoftware|\bsaas\b|\bsistema|\berp\b|\bnuvem\b|\bcloud\b|\bhospedagem|\binternet\b|\btelefonia|\benergia|\bluz\b|\b[áa]gua\b)", re.IGNORECASE),
        "Tecnologia, sistemas e utilidades",
        "Softwares, serviços em nuvem, telecom e energia usados na atividade da empresa são creditáveis com NFS-e/fatura.",
        "Garantir fatura ou NFS-e emitida em nome do CNPJ da empresa.",
    ),
    (
        re.compile(r"(\bmarketing|\ban[úu]ncio|\btr[áa]fego|\bag[êe]ncia|\bpublicidade|\bgoogle\s+ads|\bmeta\s+ads|\bdesign)", re.IGNORECASE),
        "Marketing e aquisição comercial",
        "Investimentos em divulgação e serviços de agência PJ geram crédito de CBS/IBS quando vinculados à NFS-e.",
        "Conferir NFS-e emitida pelo fornecedor contra o CNPJ.",
    ),
    (
        re.compile(r"(\bconsultoria|\badvogad|\bjur[íi]dic|\bcontabil|\bterceiriz|\blimpeza|\bseguran[çc]a|\bvigil[âa]ncia|\bprestador|\bservi[çc]o)", re.IGNORECASE),
        "Serviços profissionais terceirizados",
        "Serviços prestados por Pessoa Jurídica para apoio ou execução da atividade-fim geram crédito com NFS-e.",
        "Checar se o prestador é PJ com NFS-e regular (se for Simples Nacional, o crédito transferido é menor).",
    ),
    (
        re.compile(r"(\bmercadoria|\bestoque|\bmat[ée]ria-?prima|\binsumo|\bembalagem|\bfornecedor|\bequipamento|\bnotebook|\bcomputador|\bpapelaria|\bsuprimento|\bcompra\b|\bferramenta)", re.IGNORECASE),
        "Insumos, mercadorias e suprimentos",
        "Aquisição de mercadorias, insumos ou equipamentos operacionais gera crédito integral na entrada com NF-e.",
        "Validar existência de NF-e de compra e finalidade operacional (não uso pessoal).",
    ),
]

_FUEL_PATTERN = re.compile(r"(\bcombust[íi]vel|\bdiesel\b|\bgasolina|\betanol|\babastecimento)", re.IGNORECASE)
_OPS_FLEET_PATTERN = re.compile(r"(\bfrota\b|\bentrega|\bcaminh[ãa]o|\bopera[çc][ãa]o|\btransporte|\blog[íi]stica|\bve[íi]culo\s+da\s+empresa)", re.IGNORECASE)
_HAS_FISCAL_DOC_PATTERN = re.compile(r"(\bnf-?e\b|\bnfs-?e\b|\bct-?e\b|\bcom\s+nota\b|\bcom\s+nf\b|\bpj\b|\bempresa\b|\bfornecedor\b)", re.IGNORECASE)


def _compute_delta_2027(
    state: DossieState,
    item: OfxAuditItem,
    decision: Literal["confirmar", "descartar", "pendente"],
) -> float:
    rate = state.inputs.cbs_rate_2027
    if decision == "confirmar" and not item.active:
        return round(item.annual_amount * rate, 2)
    if decision == "descartar" and item.active:
        return round(-item.annual_amount * rate, 2)
    return 0.0


def _classify_local(
    state: DossieState,
    item: OfxAuditItem,
    accountant_description: str,
    *,
    ai_source: str = "local_assist",
) -> OfxClassificationSuggestion:
    text = accountant_description.strip()

    def _build(
        decision: Literal["confirmar", "descartar", "pendente"],
        group_label: str,
        legal_reason: str,
        confidence: Literal["alta", "media", "baixa"],
        caveat: str,
    ) -> OfxClassificationSuggestion:
        return OfxClassificationSuggestion(
            item_id=item.id,
            suggested_decision=decision,
            suggested_label=_DECISION_LABELS[decision],
            suggested_group_label=group_label[:70],
            legal_reason=legal_reason[:220],
            confidence=confidence,
            caveat=caveat,
            estimated_credit_2027_delta=_compute_delta_2027(state, item, decision),
            ai_source=ai_source,
        )

    # 1. Vedações explícitas primeiro (PF / sem NF / informal)
    if _PF_PATTERN.search(text):
        return _build(
            "descartar",
            "Pagamento PF / sem NF (sem crédito)",
            "Pagamentos a Pessoa Física ou sem documento fiscal idôneo não geram crédito de CBS/IBS (LC 214/2025).",
            "alta",
            "Exigir NF-e/NFS-e de fornecedor PJ caso queira aproveitar crédito em operações futuras.",
        )

    # 2. Uso e consumo pessoal / alimentação / diretoria
    if _PERSONAL_PATTERN.search(text):
        return _build(
            "descartar",
            "Uso pessoal / alimentação (vedado)",
            "Despesa de uso e consumo pessoal vedada ao creditamento pelo art. 57 da LC 214/2025.",
            "alta",
            "Manter fora do cálculo de créditos (R$ 0).",
        )

    # 3. Folha / encargos / tributos / financeiro
    if _NON_CREDIT_FIN_PATTERN.search(text):
        return _build(
            "descartar",
            "Folha, tributos ou financeiro (sem crédito)",
            "Folha salarial, tributos, tarifas bancárias e movimentações financeiras não originam crédito de CBS/IBS.",
            "alta",
            "Confirmar que não há serviço tributado embutido com NFS-e separada.",
        )

    simples_mentioned = "simples nacional" in text.lower() or "simples" in text.lower()

    # 4. Categorias operacionais elegíveis (PJ com documento fiscal)
    for pattern, grp, reason, caveat in _ELIGIBLE_CATEGORIES:
        if pattern.search(text):
            conf: Literal["alta", "media", "baixa"] = "media" if simples_mentioned else "alta"
            final_caveat = (
                "Fornecedor no Simples Padrão transfere crédito reduzido (~2,2% em 2027 em vez de 10,5%)."
                if simples_mentioned
                else caveat
            )
            return _build("confirmar", grp, reason, conf, final_caveat)

    # 5. Combustível (depende de ser frota operacional vs veículo pessoal)
    if _FUEL_PATTERN.search(text):
        if _OPS_FLEET_PATTERN.search(text):
            return _build(
                "confirmar",
                "Combustível de frota operacional",
                "Combustível utilizado em frota operacional ou entregas gera crédito de CBS/IBS mediante NF-e.",
                "media",
                "Confirmar cupom/NF-e vinculado à frota da operação (veículo de uso pessoal não gera crédito).",
            )
        return _build(
            "pendente",
            "Combustível a confirmar finalidade",
            "Combustível só gera crédito se for de frota operacional/entregas com NF-e; veículo particular de sócios é vedado.",
            "baixa",
            "Informe se é frota de entregas/operação e se possui NF-e emitida contra o CNPJ.",
        )

    # 6. Menção genérica a NF/PJ sem especificar despesa -> média confiança, precisa checar se não é uso pessoal
    if _HAS_FISCAL_DOC_PATTERN.search(text) and len(text) >= 15:
        return _build(
            "confirmar",
            "Despesa operacional PJ com NF",
            "Despesa paga a Pessoa Jurídica com documento fiscal vinculado à operação gera crédito na LC 214/2025.",
            "media",
            "Garantir que o item não seja de uso e consumo pessoal (art. 57) e arquivar a NF-e/NFS-e.",
        )

    # 7. Fallback genérico -> manter pendente pedindo mais contexto
    return _build(
        "pendente",
        item.group_label if item.group_label != "Pagamentos sem nota a confirmar" else "Despesa aguardando detalhes",
        "Faltam detalhes para sugerir crédito: informe se o gasto é operacional, se o fornecedor é PJ e se há NF-e/NFS-e/CT-e.",
        "baixa",
        "Descreva o tipo de serviço/compra e se existe Nota Fiscal emitida contra o CNPJ da empresa.",
    )


def _try_llm_suggest(
    state: DossieState,
    item: OfxAuditItem,
    accountant_description: str,
) -> OfxClassificationSuggestion | None:
    openai_key = os.getenv("OPENAI_API_KEY")
    gemini_key = os.getenv("GEMINI_API_KEY")
    if not openai_key and not gemini_key:
        return None

    anonymizer = LgpdAnonymizer(state.inputs)
    safe_desc = anonymizer.anonymize_text(accountant_description)
    safe_raw = anonymizer.anonymize_text(item.raw_description)
    prompt = (
        "Você é um assistente tributário especialista na Reforma Tributária Brasileira (LC 214/2025). "
        "O contador descreveu um lançamento bancário sem XML vinculado. "
        "Apenas SUGIRA se deve 'confirmar' (gera crédito CBS/IBS com NF), 'descartar' (sem crédito/vedado art. 57/PF/folha/tributo) "
        "ou 'pendente' (informação insuficiente). "
        "Responda EXCLUSIVAMENTE em JSON válido e em português do Brasil com acentuação ortográfica correta "
        "(ex.: crédito, não, operação, manutenção, locação, jurídica) com as chaves: "
        '{"suggested_decision": "confirmar|descartar|pendente", "suggested_group_label": "<até 60 chars>", '
        '"legal_reason": "<até 200 chars>", "confidence": "alta|media|baixa", "caveat": "<até 160 chars>"}.\n\n'
        f"Setor da empresa: {state.inputs.sector}\n"
        f"Histórico bancário: {safe_raw}\n"
        f"Explicação do contador: {safe_desc}"
    )

    if openai_key:
        attempts: list[tuple[str, str, str, dict[str, object]]] = [
            (
                "https://api.openai.com/v1/chat/completions",
                openai_key.strip(),
                "llm_openai",
                {
                    "model": os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
                    "messages": [{"role": "user", "content": prompt}],
                    "response_format": {"type": "json_object"},
                    "temperature": 0.1,
                },
            )
        ]
    else:
        primary_gemini = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
        gemini_models = list(dict.fromkeys([primary_gemini, "gemini-3.8-flash"]))
        attempts = [
            (
                "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
                gemini_key.strip(),  # type: ignore[union-attr]
                "llm_gemini",
                {
                    "model": cand_model,
                    "reasoning_effort": "low",
                    "messages": [{"role": "user", "content": prompt}],
                    "response_format": {"type": "json_object"},
                    "temperature": 0.1,
                },
            )
            for cand_model in gemini_models
        ]

    import logging
    log = logging.getLogger(__name__)
    for endpoint, bearer, source, body_dict in attempts:
        try:
            body = json.dumps(body_dict).encode("utf-8")
            req = urllib.request.Request(
                endpoint,
                data=body,
                headers={"Authorization": f"Bearer {bearer}", "Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw_json = json.loads(resp.read().decode("utf-8"))["choices"][0]["message"]["content"]

            cleaned_json = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw_json or "").strip())
            parsed = json.loads(cleaned_json)
            dec = parsed["suggested_decision"]
            if dec not in ("confirmar", "descartar", "pendente"):
                continue
            conf = parsed.get("confidence", "media")
            if conf not in ("alta", "media", "baixa"):
                conf = "media"
            grp = anonymizer.deanonymize_text(str(parsed.get("suggested_group_label", item.group_label)))[:70]
            reason = anonymizer.deanonymize_text(str(parsed.get("legal_reason", "")))[:220]
            caveat = anonymizer.deanonymize_text(str(parsed.get("caveat", "")))[:200]
            if not reason:
                continue
            return OfxClassificationSuggestion(
                item_id=item.id,
                suggested_decision=dec,
                suggested_label=_DECISION_LABELS[dec],
                suggested_group_label=grp or item.group_label[:70],
                legal_reason=reason,
                confidence=conf,
                caveat=caveat or "Validar documento fiscal correspondente.",
                estimated_credit_2027_delta=_compute_delta_2027(state, item, dec),
                ai_source=source,
            )
        except Exception as exc:
            log.warning("Fallback em ofx_classifier (%s / %s)", body_dict.get("model"), type(exc).__name__)
    return None


def suggest_ofx_item_classification(
    state: DossieState,
    item: OfxAuditItem,
    accountant_description: str,
) -> OfxClassificationSuggestion:
    """Retorna sugestão de classificação sem alterar o DossieState salvo."""
    llm_res = _try_llm_suggest(state, item, accountant_description)
    if llm_res is not None:
        return llm_res
    return _classify_local(state, item, accountant_description)
