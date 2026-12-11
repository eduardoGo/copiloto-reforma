"""Registro de tools determinísticas usadas pelo Copiloto do Dossiê."""

from __future__ import annotations

import copy
from typing import Any, Optional

from app.engine.tax_engine import calculate_dossier, fmt_brl, generate_default_editorial
from app.models.dossie_state import DossieState, now_iso


TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "consultar_auditoria_ofx",
        "description": "Lista lançamentos do extrato bancário (OFX) conciliados, elegíveis, em revisão ou descartados com motivo legal.",
        "parameters": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["all", "elegivel", "descartado", "revisao", "conciliado_xml"],
                    "description": "Filtro por status do item OFX.",
                }
            },
        },
    },
    {
        "name": "consultar_excecoes_st",
        "description": "Consulta documentos e NCMs com histórico de ICMS-ST isolados na aba Excecoes_ST.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "simular_e_se",
        "description": "Simula cenário hipotético sem alterar o dossiê salvo (desativar categorias OFX, simular repasse de preço B2B ou alterar folha).",
        "parameters": {
            "type": "object",
            "properties": {
                "desativar_categorias_ofx": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Lista de categorias/termos de OFX a excluir da simulação (ex.: ['aluguel_pj']).",
                },
                "repasse_preco_pct": {
                    "type": "number",
                    "description": "Percentual (0 a 100) do novo tributo repassado no preço ao cliente.",
                },
                "nova_folha_anual": {
                    "type": "number",
                    "description": "Novo valor anual de folha + pró-labore em reais.",
                },
            },
        },
    },
    {
        "name": "alterar_item_ofx_e_recalcular",
        "description": "Ativa ou desativa um item do OFX (ex.: marcar aluguel como Pessoa Física) e recalcula todo o dossiê oficial.",
        "parameters": {
            "type": "object",
            "properties": {
                "item_id_ou_termo": {"type": "string", "description": "ID ou palavra-chave do item OFX (ex.: 'aluguel')."},
                "ativo": {"type": "boolean", "description": "True para incluir no cálculo, False para excluir."},
                "motivo": {"type": "string", "description": "Motivo técnico da alteração informado pelo contador."},
            },
            "required": ["item_id_ou_termo", "ativo"],
        },
    },
    {
        "name": "atualizar_editorial",
        "description": "Edita textos narrativos (verdict_title, verdict_desc, step_1_body, step_2_body, step_3_body) ou toggles de bloco (show_b2b_pricing, show_ofx_table, show_suppliers_and_split, show_icms_st_guardrail).",
        "parameters": {
            "type": "object",
            "properties": {
                "campo": {"type": "string"},
                "valor": {"type": ["string", "boolean"]},
            },
            "required": ["campo", "valor"],
        },
    },
    {
        "name": "gerar_resumo_whatsapp",
        "description": "Gera mensagem curta e pronta para WhatsApp explicando a recomendação ao empresário com os números oficiais do motor.",
        "parameters": {"type": "object", "properties": {}},
    },
]


def consultar_auditoria_ofx(state: DossieState, status: str = "all") -> dict[str, Any]:
    items = state.inputs.ofx_items
    if status != "all":
        items = [it for it in items if it.status == status]
    return {
        "status_filtro": status,
        "quantidade": len(items),
        "total_anual": sum(it.annual_amount for it in items),
        "credito_2027_ativo": state.calculated.ofx_summary.credit_2027_annual,
        "credito_2033_ativo": state.calculated.ofx_summary.credit_2033_annual,
        "itens": [
            {
                "id": it.id,
                "categoria": it.category,
                "grupo": it.group_label,
                "valor_anual": it.annual_amount,
                "status": it.status,
                "ativo": it.active,
                "motivo": it.legal_reason,
            }
            for it in items
        ],
    }


def consultar_excecoes_st(state: DossieState) -> dict[str, Any]:
    return {
        "percentual_vendas_st": round(state.inputs.icms_st_sales_share * 100.0, 1),
        "confiabilidade_pct": state.calculated.reliability_score_pct,
        "quantidade_registros": len(state.inputs.icms_st_exceptions),
        "excecoes": [e.model_dump() for e in state.inputs.icms_st_exceptions],
    }


def simular_e_se(
    state: DossieState,
    desativar_categorias_ofx: Optional[list[str]] = None,
    repasse_preco_pct: Optional[float] = None,
    nova_folha_anual: Optional[float] = None,
) -> dict[str, Any]:
    sim_inputs = copy.deepcopy(state.inputs)
    removed_desc: list[str] = []

    if desativar_categorias_ofx:
        terms = [t.lower() for t in desativar_categorias_ofx]
        for item in sim_inputs.ofx_items:
            haystack = f"{item.id} {item.category} {item.group_label} {item.raw_description}".lower()
            if any(t in haystack for t in terms):
                if item.active:
                    removed_desc.append(f"{item.group_label} ({fmt_brl(item.annual_amount)})")
                item.active = False

    if repasse_preco_pct is not None:
        sim_inputs.b2b_price_pass_through_pct = max(0.0, min(100.0, float(repasse_preco_pct)))

    if nova_folha_anual is not None and nova_folha_anual >= 0:
        sim_inputs.annual_payroll = float(nova_folha_anual)

    sim_calc = calculate_dossier(sim_inputs)
    orig_calc = state.calculated

    orig_rec = next((r for r in orig_calc.regime_rows if r.regime_key == orig_calc.recommended_regime_key), orig_calc.regime_rows[0])
    sim_rec = next((r for r in sim_calc.regime_rows if r.regime_key == sim_calc.recommended_regime_key), sim_calc.regime_rows[0])

    return {
        "regime_recomendado_original": orig_calc.recommended_regime_label,
        "regime_recomendado_simulado": sim_calc.recommended_regime_label,
        "anexo_simples_simulado": sim_calc.simples_anexo,
        "fator_r_simulado": sim_calc.fator_r,
        "despesas_ofx_desativadas": removed_desc,
        "ofx_ativo_original": orig_calc.ofx_summary.eligible_total_annual,
        "ofx_ativo_simulado": sim_calc.ofx_summary.eligible_total_annual,
        "credito_ofx_2027_original": orig_calc.ofx_summary.credit_2027_annual,
        "credito_ofx_2027_simulado": sim_calc.ofx_summary.credit_2027_annual,
        "desembolso_2027_original": orig_rec.year_2027.amount,
        "desembolso_2027_simulado": sim_rec.year_2027.amount,
        "economia_2027_simulada": sim_calc.savings_decomposition.total_savings_2027,
        "kpis_simulados": [k.model_dump() for k in sim_calc.kpis],
    }


def alterar_item_ofx_e_recalcular(
    state: DossieState,
    item_id_ou_termo: str,
    ativo: bool,
    motivo: str = "",
) -> dict[str, Any]:
    term = item_id_ou_termo.strip().lower()
    matched = []
    for item in state.inputs.ofx_items:
        haystack = f"{item.id} {item.category} {item.group_label} {item.raw_description}".lower()
        if term == item.id.lower() or term in haystack:
            item.active = bool(ativo)
            item.decision_source = "contador"
            if motivo:
                item.legal_reason = motivo[:220]
            matched.append(f"{item.group_label} ({fmt_brl(item.annual_amount)})")

    if not matched:
        return {"ok": False, "mensagem": f"Nenhum item do extrato encontrado com o termo '{item_id_ou_termo}'."}

    state.calculated = calculate_dossier(state.inputs)
    if not state.editorial_customized:
        prev_blocks = state.editorial.blocks.model_copy()
        new_ed = generate_default_editorial(state.inputs, state.calculated)
        new_ed.blocks = prev_blocks
        state.editorial = new_ed
    state.updated_at = now_iso()
    return {
        "ok": True,
        "itens_alterados": matched,
        "ativo": ativo,
        "novo_ofx_elegivel_anual": state.calculated.ofx_summary.eligible_total_annual,
        "novo_credito_2027": state.calculated.ofx_summary.credit_2027_annual,
        "novo_credito_2033": state.calculated.ofx_summary.credit_2033_annual,
        "nova_economia_2027": state.calculated.savings_decomposition.total_savings_2027,
        "regime_recomendado": state.calculated.recommended_regime_label,
    }


def atualizar_editorial(state: DossieState, campo: str, valor: str | bool) -> dict[str, Any]:
    ed = state.editorial
    key = campo.strip()

    if key in ("show_ofx_table", "show_b2b_pricing", "show_suppliers_and_split", "show_icms_st_guardrail"):
        setattr(ed.blocks, key, bool(valor))
        state.updated_at = now_iso()
        return {"ok": True, "campo": key, "valor": bool(valor)}

    if key in ("verdict_eyebrow", "verdict_title", "verdict_desc", "table_note", "audit_footer", "page2_badge"):
        max_len = type(ed).model_fields[key].metadata[1].max_length if len(type(ed).model_fields[key].metadata) > 1 else 240
        text_val = str(valor).strip()
        if hasattr(ed, key):
            # Usa validação Pydantic real do modelo
            updated = ed.model_copy(update={key: text_val[:420] if key == "verdict_desc" else text_val})
            # Revalida via EditorialConfig para garantir invariantes
            ed_validated = type(ed).model_validate(updated.model_dump())
            state.editorial = ed_validated
            state.editorial_customized = True
            state.updated_at = now_iso()
            return {"ok": True, "campo": key, "valor": getattr(ed_validated, key)}

    if key in ("step_1_title", "step_1_body", "step_2_title", "step_2_body", "step_3_title", "step_3_body"):
        idx = int(key.split("_")[1]) - 1
        sub_field = key.split("_")[2]
        steps = [st.model_copy() for st in ed.action_steps]
        setattr(steps[idx], sub_field, str(valor).strip())
        ed_validated = type(ed).model_validate({**ed.model_dump(), "action_steps": [s.model_dump() for s in steps]})
        state.editorial = ed_validated
        state.editorial_customized = True
        state.updated_at = now_iso()
        return {"ok": True, "campo": key, "valor": getattr(ed_validated.action_steps[idx], sub_field)}

    return {"ok": False, "mensagem": f"Campo editorial '{campo}' não suportado."}


def gerar_resumo_whatsapp(state: DossieState) -> dict[str, Any]:
    inp = state.inputs
    calc = state.calculated
    kpi0 = calc.kpis[0] if calc.kpis else None
    step1 = state.editorial.action_steps[0].title
    ofx_c27 = fmt_brl(calc.ofx_summary.credit_2027_annual)

    if calc.layout_variant == "simples_b2b":
        bp = calc.b2b_pricing
        msg = (
            f"Olá! Finalizamos o diagnóstico da Reforma Tributária para a {inp.client_name}.\n\n"
            f"Resumo direto: a melhor decisão para 2027 é *{calc.recommended_regime_label}*.\n"
            f"• Impacto evitado: *{kpi0.value_formatted if kpi0 else ''}* por ano em relação à migração precipitada para o Simples Híbrido.\n"
            f"• Na negociação B2B (exemplo de {fmt_brl(bp.proposal_base)}), o custo líquido para seu cliente fica em *{fmt_brl(bp.simples_net_cost)}* contra *{fmt_brl(bp.competitor_net_cost)}* do concorrente no Lucro Real.\n"
            f"• Bônus no extrato: mapeamos *{fmt_brl(calc.ofx_summary.eligible_total_annual)}/ano* sem NF que valem *{ofx_c27}/ano* de crédito em 2027 se você migrar no futuro.\n\n"
            f"Próximo passo: {step1} Estou te enviando o dossiê completo de 2 páginas!"
        )
    else:
        wc = fmt_brl(calc.split_payment.estimated_working_capital)
        msg = (
            f"Olá! Concluímos a simulação da Reforma Tributária para a {inp.client_name}.\n\n"
            f"Conclusão prática: *{calc.recommended_regime_label}*.\n"
            f"• Economia estimada em 2027: *{kpi0.value_formatted if kpi0 else ''}* ({kpi0.subtext if kpi0 else ''}).\n"
            f"• Créditos achados no extrato bancário (OFX): *{ofx_c27}/ano em 2027* exigindo CT-e/NF em despesas que hoje saem sem documento.\n"
            f"• Atenção ao caixa (Split Payment 2º sem/27): reservar cerca de *{wc}* de capital de giro.\n\n"
            f"Próximo passo: {step1} Segue anexo o dossiê executivo de 2 páginas para alinharmos."
        )
    return {"mensagem_whatsapp": msg}


def dispatch_tool(name: str, args: dict[str, Any], state: DossieState) -> tuple[dict[str, Any], bool]:
    """Executa tool por nome e retorna (resultado, state_updated)."""
    if name == "consultar_auditoria_ofx":
        return consultar_auditoria_ofx(state, status=args.get("status", "all")), False
    if name == "consultar_excecoes_st":
        return consultar_excecoes_st(state), False
    if name == "simular_e_se":
        return (
            simular_e_se(
                state,
                desativar_categorias_ofx=args.get("desativar_categorias_ofx"),
                repasse_preco_pct=args.get("repasse_preco_pct"),
                nova_folha_anual=args.get("nova_folha_anual"),
            ),
            False,
        )
    if name == "alterar_item_ofx_e_recalcular":
        res = alterar_item_ofx_e_recalcular(
            state,
            item_id_ou_termo=args.get("item_id_ou_termo", ""),
            ativo=bool(args.get("ativo", False)),
            motivo=args.get("motivo", ""),
        )
        return res, bool(res.get("ok"))
    if name == "atualizar_editorial":
        res = atualizar_editorial(state, campo=args.get("campo", ""), valor=args.get("valor", ""))
        return res, bool(res.get("ok"))
    if name == "gerar_resumo_whatsapp":
        return gerar_resumo_whatsapp(state), False
    return {"ok": False, "erro": f"Tool '{name}' desconhecida."}, False
