"""Orquestrador do Copiloto do Dossiê com Skills, LGPD e Tool Calling (LLM opcional + fallback determinístico)."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
from typing import Any
import urllib.error
import urllib.request

from app.ai.tools import TOOL_SCHEMAS, dispatch_tool
from app.core.privacy import LgpdAnonymizer
from app.engine.tax_engine import fmt_brl
from app.models.dossie_state import ChatMessage, DossieState

logger = logging.getLogger(__name__)

SKILLS_DIR = Path(__file__).resolve().parent / "skills"


def load_skills_prompt() -> str:
    parts: list[str] = []
    if SKILLS_DIR.exists():
        for md_file in sorted(SKILLS_DIR.glob("*.md")):
            parts.append(md_file.read_text(encoding="utf-8").strip())
    return "\n\n---\n\n".join(parts)


def get_ai_mode() -> str:
    if os.getenv("OPENAI_API_KEY"):
        return "llm_openai"
    if os.getenv("GEMINI_API_KEY"):
        return "llm_gemini"
    return "local_deterministic"


def _call_openai_compat_chat(
    endpoint_url: str,
    api_key: str,
    model: str,
    user_message: str,
    state: DossieState,
    anonymizer: LgpdAnonymizer,
    skills_text: str,
    extra_payload: dict[str, Any] | None = None,
) -> tuple[str, list[str], bool]:
    safe_context = anonymizer.export_llm_safe_summary(state)
    safe_user_msg = anonymizer.anonymize_text(user_message)

    messages: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": (
                f"{skills_text}\n\n"
                f"Dados sanitizados atuais do relatório:\n"
                f"{json.dumps(safe_context, ensure_ascii=False)}"
            ),
        },
    ]

    # Inclui as últimas 4 mensagens anteriores para manter memória natural da conversa
    prior_history = state.chat_history[:-1][-4:]
    for prev in prior_history:
        messages.append(
            {
                "role": prev.role,
                "content": anonymizer.anonymize_text(prev.content),
            }
        )

    messages.append({"role": "user", "content": safe_user_msg})
    openai_tools = [{"type": "function", "function": t} for t in TOOL_SCHEMAS]

    tools_used: list[str] = []
    any_updated = False

    for _ in range(4):
        body_dict: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "tools": openai_tools,
            "temperature": 0.1,
        }
        if extra_payload:
            body_dict.update(extra_payload)

        payload = json.dumps(body_dict).encode("utf-8")
        req = urllib.request.Request(
            endpoint_url,
            data=payload,
            headers={"Authorization": f"Bearer {api_key.strip()}", "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        choice = data["choices"][0]["message"]
        # Preserva extra_content (ex.: thought_signature do Gemini 3.8) intacto ao reenviar no ciclo de tools
        messages.append(choice)
        tool_calls = choice.get("tool_calls") or []
        if not tool_calls:
            reply_raw = choice.get("content") or ""
            return anonymizer.deanonymize_text(reply_raw), tools_used, any_updated

        for tc in tool_calls:
            fn_name = tc["function"]["name"]
            fn_args = json.loads(tc["function"].get("arguments") or "{}")
            tools_used.append(fn_name)
            result, updated = dispatch_tool(fn_name, fn_args, state)
            any_updated = any_updated or updated
            safe_result = anonymizer.anonymize_payload(result)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "content": json.dumps(safe_result, ensure_ascii=False),
                }
            )

    return anonymizer.deanonymize_text(
        messages[-1].get("content") or "Atualização concluída com os números do relatório."
    ), tools_used, any_updated


def _call_openai_chat(
    user_message: str,
    state: DossieState,
    anonymizer: LgpdAnonymizer,
    skills_text: str,
) -> tuple[str, list[str], bool]:
    api_key = os.environ["OPENAI_API_KEY"]
    model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    return _call_openai_compat_chat(
        "https://api.openai.com/v1/chat/completions",
        api_key,
        model,
        user_message,
        state,
        anonymizer,
        skills_text,
    )


def _call_gemini_chat(
    user_message: str,
    state: DossieState,
    anonymizer: LgpdAnonymizer,
    skills_text: str,
) -> tuple[str, list[str], bool]:
    api_key = os.environ["GEMINI_API_KEY"]
    primary_model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    models_to_try = list(dict.fromkeys([primary_model, "gemini-3.8-flash"]))
    last_exc: Exception | None = None
    for candidate_model in models_to_try:
        try:
            return _call_openai_compat_chat(
                "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
                api_key,
                candidate_model,
                user_message,
                state,
                anonymizer,
                skills_text,
                extra_payload={"reasoning_effort": "low"},
            )
        except Exception as exc:
            last_exc = exc
            logger.warning(
                "Modelo Gemini %s falhou (%s); tentando proximo fallback",
                candidate_model,
                type(exc).__name__,
            )
    raise last_exc if last_exc is not None else RuntimeError("Falha ao consultar Gemini")


def _run_local_deterministic_copilot(user_message: str, state: DossieState) -> tuple[str, list[str], bool]:
    """Interpretador local com consultas e recálculos exatos nas regras do relatório."""
    msg = user_message.strip()
    low = msg.lower()

    # 1. Aplicar exclusão / marcação de aluguel PF ou reativação no extrato
    is_pf_question = ("aluguel" in low and ("pf" in low or "física" in low or "fisica" in low))
    if is_pf_question or (
        ("tirar" in low or "desativ" in low or "remov" in low or "pf" in low or "aplicar" in low or "reativar" in low)
        and ("aluguel" in low or "frete" in low or "saas" in low or "oficina" in low or "marketing" in low or "anuncio" in low or "ofx" in low or "extrato" in low)
    ):
        # Verifica se é apenas simulação ("simular", "e se", "sem aplicar") ou alteração real
        is_sim_only = (is_pf_question or "simul" in low or "e se" in low or "hipot" in low) and (
            "aplicar" not in low and "regerar" not in low and "tirar" not in low and "recalcular" not in low
        )
        target_term = "aluguel"
        for cand in ("aluguel", "frete", "oficina", "saas", "marketing", "anuncio", "equip", "prestador", "ti"):
            if cand in low:
                target_term = cand
                break

        if is_sim_only:
            res, _ = dispatch_tool("simular_e_se", {"desativar_categorias_ofx": [target_term]}, state)
            des_orig = fmt_brl(res["desembolso_2027_original"] or 0)
            des_sim = fmt_brl(res["desembolso_2027_simulado"] or 0)
            cred_orig = fmt_brl(res["credito_ofx_2027_original"])
            cred_sim = fmt_brl(res["credito_ofx_2027_simulado"])
            removidos = ", ".join(res["despesas_ofx_desativadas"]) or f"categoria '{target_term}'"
            return (
                f"**Simulação feita com os dados deste relatório** (sem alterar o PDF salvo):\n"
                f"• Se tirarmos **{removidos}** (por exemplo, pagamento para Pessoa Física que não gera crédito):\n"
                f"  - As despesas consideradas caem de {fmt_brl(res['ofx_ativo_original'])} para **{fmt_brl(res['ofx_ativo_simulado'])}/ano**.\n"
                f"  - O crédito estimado em 2027 ajusta de {cred_orig} para **{cred_sim}/ano**.\n"
                f"  - Imposto total no cenário recomendado em 2027: **{des_sim}** (antes era {des_orig}).\n\n"
                f"Se quiser aplicar essa mudança no relatório agora, digite *\"Aplicar: tirar {target_term} PF e recalcular\"*.",
                ["simular_e_se"],
                False,
            )

        ativo = "reativar" in low or "incluir" in low
        res, updated = dispatch_tool(
            "alterar_item_ofx_e_recalcular",
            {
                "item_id_ou_termo": target_term,
                "ativo": ativo,
                "motivo": "Ajustado pelo contador no chat (aluguel pago a Pessoa Física não gera crédito)" if not ativo else "Incluído manualmente pelo contador",
            },
            state,
        )
        if not res.get("ok"):
            return res.get("mensagem", "Não encontrei essa despesa no extrato."), ["alterar_item_ofx_e_recalcular"], False
        itens_txt = ", ".join(res["itens_alterados"])
        acao = "incluídos no cálculo" if ativo else "retirados do cálculo"
        return (
            f"**Pronto! Relatório recalculado com os novos valores.** Os itens **{itens_txt}** foram **{acao}**.\n"
            f"• Novo total considerado do extrato: **{fmt_brl(res['novo_ofx_elegivel_anual'])}/ano**\n"
            f"• Novo crédito estimado em 2027: **{fmt_brl(res['novo_credito_2027'])}/ano** (e **{fmt_brl(res['novo_credito_2033'])}/ano** em 2033)\n"
            f"• Recomendação atual: **{res['regime_recomendado']}**.\n"
            f"A visualização no centro já foi atualizada.",
            ["alterar_item_ofx_e_recalcular"],
            updated,
        )

    # 2. WhatsApp para o cliente
    if "whatsapp" in low or "mensagem" in low or ("cliente" in low and ("resumo" in low or "explic" in low or "mandar" in low or "criar" in low)):
        res, _ = dispatch_tool("gerar_resumo_whatsapp", {}, state)
        return (
            f"Aqui está a mensagem pronta para enviar ao cliente no WhatsApp (com os números deste relatório):\n\n---\n{res['mensagem_whatsapp']}",
            ["gerar_resumo_whatsapp"],
            False,
        )

    # 3. Deixar veredito conservador / atualizar textos ou toggles
    if "conservador" in low or "suavizar" in low or ("passo" in low and ("inclui" in low or "ajust" in low or "mudar" in low)):
        if "conservador" in low or "suavizar" in low:
            novo_titulo = (
                "Recomendação Conservadora: Manter Simples Padrão e Reavaliar na Janela Semestral"
                if state.calculated.layout_variant == "simples_b2b"
                else "Recomendação Conservadora: Planejar Migração Gradual p/ Lucro Real + Auditoria OFX"
            )
            res, updated = dispatch_tool("atualizar_editorial", {"campo": "verdict_title", "valor": novo_titulo}, state)
            return (
                f"**Texto da recomendação ajustado para um tom mais conservador** (já atualizado na página ao lado):\n"
                f"\"{res['valor']}\"\n\nTodos os números das tabelas e gráficos foram preservados.",
                ["atualizar_editorial"],
                updated,
            )

    if ("esconder" in low or "ocultar" in low or "desligar" in low) and ("b2b" in low or "cola" in low or bool(re.search(r"\bst\b", low))):
        campo = "show_b2b_pricing" if ("b2b" in low or "cola" in low) else "show_icms_st_guardrail"
        res, updated = dispatch_tool("atualizar_editorial", {"campo": campo, "valor": False}, state)
        return (
            "Bloco opcional ocultado da visualização e do próximo PDF gerado.",
            ["atualizar_editorial"],
            updated,
        )

    # 3b. Explicar Cobertura Automática dos Arquivos / Confiabilidade dos Dados (antes do filtro de ICMS-ST!)
    if (
        "cobertura" in low
        or "confiab" in low
        or "score" in low
        or ("nota" in low and any(w in low for w in ("baixa", "baixo", "subir", "aumentar")))
    ):
        st_pct = round(state.inputs.icms_st_sales_share * 100.0)
        pend_n = state.calculated.ofx_summary.review_item_count
        pend_pts = min(10, pend_n * 2)
        score = state.calculated.reliability_score_pct
        base = 96 if state.inputs.icms_st_sales_share == 0 else 100
        parts = [
            f"**Cobertura Automática dos Arquivos (Confiabilidade dos Dados): {score}%**",
            "Isso **não é erro do sistema** — os cálculos do relatório estão exatos para os dados confirmados. "
            f"A nota começa em **{base}%** e desconta apenas o que precisa de conferência humana fora dos arquivos enviados:",
        ]
        if pend_pts > 0:
            parts.append(
                f"• **-{pend_pts} pontos por {pend_n} despesas pendentes no extrato:** o banco mostra apenas o nome curto da transferência (PIX/TED), sem a nota fiscal. "
                "**Como recuperar:** clique em **Classificar Extrato** (Etapa 2) e confirme quais têm NFS-e de PJ ou descarte as de PF."
            )
        if st_pct > 0:
            parts.append(
                f"• **-{st_pct} pontos por ICMS-ST ({st_pct}% das vendas):** nas notas de revenda (`CST 60` / `CSOSN 500`), o imposto foi pago antes na cadeia, por isso aparece `ST: R$ 0` no XML. "
                "**Como subir na prática:** levantar o estoque em 31/12/2026 e conferir os itens da aba `Excecoes_ST` no Excel."
            )
        if st_pct == 0 and pend_pts == 0:
            parts.append("• Não há despesas pendentes nem histórico de ICMS-ST reduzindo a pontuação atual.")
        return "\n".join(parts), ["consultar_excecoes_st", "consultar_auditoria_ofx"], False

    # 4. Consultar exceções ICMS-ST (fronteira de palavra evita falso positivo em "está", "imposto", "custo")
    if "icms" in low or "substitui" in low or "exce" in low or bool(re.search(r"\b(st|ncm|guardrail)\b", low)):
        res, _ = dispatch_tool("consultar_excecoes_st", {}, state)
        if not res["excecoes"]:
            return (
                f"Neste relatório não há operações com histórico de ICMS-ST sinalizadas (Confiabilidade dos dados: **{res['confiabilidade_pct']}%**).",
                ["consultar_excecoes_st"],
                False,
            )
        linhas = "\n".join(
            f"• NCM `{e['ncm']}` (CST {e['cst']} / CFOP {e['cfop']}): {e['product_desc']} — **{fmt_brl(e['value'])}** (ST destacado: {fmt_brl(e['icms_st_value'])})"
            for e in res["excecoes"]
        )
        return (
            f"**Notas com ICMS-ST ({res['percentual_vendas_st']}% das vendas | Confiabilidade: {res['confiabilidade_pct']}%):**\n"
            f"{linhas}\n\n"
            f"*(Quando o ST destacado aparece como `R$ 0` em `CST 60` ou `CSOSN 500`, significa revenda com imposto já recolhido anteriormente na cadeia.)*\n"
            f"Todos esses itens estão separados na aba `Excecoes_ST` do Excel para conferência antes da decisão final.",
            ["consultar_excecoes_st"],
            False,
        )

    # 5. Simular repasse de preço B2B ("e se repassar 50%")
    m_pct = re.search(r"repass\w*\s+(\d{1,3})\s*%", low)
    if m_pct or ("e se" in low and "aluguel" not in low):
        pct = float(m_pct.group(1)) if m_pct else 50.0
        res, _ = dispatch_tool("simular_e_se", {"repasse_preco_pct": pct}, state)
        return (
            f"**Simulação com {pct:.0f}% de repasse do imposto no preço B2B:**\n"
            f"• Novo imposto líquido estimado em 2027 ({res['regime_recomendado_simulado']}): **{fmt_brl(res['desembolso_2027_simulado'] or 0)}/ano** "
            f"(sem repasse era {fmt_brl(res['desembolso_2027_original'] or 0)}/ano).\n"
            f"• O comparativo principal do PDF permanece intacto.",
            ["simular_e_se"],
            False,
        )

    # 6. Conferir despesas do extrato (padrão / perguntas sobre números do extrato)
    if (
        "ofx" in low or "extrato" in low or "audit" in low or "descart" in low
        or "onde saiu" in low or "por que" in low or "despesa" in low or "entraram" in low
    ):
        res_elig, _ = dispatch_tool("consultar_auditoria_ofx", {"status": "elegivel"}, state)
        res_desc, _ = dispatch_tool("consultar_auditoria_ofx", {"status": "descartado"}, state)
        elig_lines = "\n".join(
            f"• **{it['grupo']}** (`{it['ativo'] and 'INCLUÍDA' or 'DESMARCADA'}`): **{fmt_brl(it['valor_anual'])}/ano** — {it['motivo']}"
            for it in res_elig["itens"]
        )
        desc_lines = "\n".join(
            f"• {it['grupo']} ({fmt_brl(it['valor_anual'])}): {it['motivo']}"
            for it in res_desc["itens"]
        )
        return (
            f"**Conferência das despesas do extrato bancário:**\n"
            f"Crédito potencial considerado: **{fmt_brl(res_elig['credito_2027_ativo'])}/ano em 2027** (e **{fmt_brl(res_elig['credito_2033_ativo'])}/ano em 2033**).\n\n"
            f"**Despesas incluídas por lei (se tiverem Nota Fiscal):**\n{elig_lines or '• Nenhuma despesa elegível marcada no momento.'}\n\n"
            f"**Descartadas por padrão (não geram crédito na regra geral):**\n{desc_lines or '• Nenhum item descartado.'}",
            ["consultar_auditoria_ofx"],
            False,
        )

    # Fallback consultivo com resumo real da recomendação
    res_all, _ = dispatch_tool("consultar_auditoria_ofx", {"status": "all"}, state)
    kpi0 = state.calculated.kpis[0]
    return (
        f"Estou aqui para tirar dúvidas sobre o relatório da **{state.inputs.client_name}**.\n\n"
        f"• Recomendação atual: **{state.calculated.recommended_regime_label}** ({kpi0.label}: **{kpi0.value_formatted}**).\n"
        f"• Despesas mapeadas no extrato: **{res_all['quantidade']} lançamentos** ({fmt_brl(res_all['credito_2027_ativo'])}/ano de crédito em 2027).\n\n"
        f"Você pode perguntar, por exemplo:\n"
        f"1. *\"Por que essas despesas entraram no cálculo?\"*\n"
        f"2. *\"E se o aluguel for de pessoa física?\"* ou *\"Aplicar: tirar aluguel PF e recalcular\"*\n"
        f"3. *\"Quais notas têm ICMS-ST?\"* ou *\"E se repassar 50% no preço?\"*\n"
        f"4. *\"Criar resumo para WhatsApp do cliente\"* ou *\"Deixar a recomendação mais conservadora\"*",
        ["consultar_auditoria_ofx"],
        False,
    )


def handle_copilot_message(user_message: str, state: DossieState) -> tuple[ChatMessage, bool]:
    """Processa pergunta do contador, executa tools reais e registra no histórico."""
    user_entry = ChatMessage(role="user", content=user_message, deterministic_badge=False)
    state.chat_history.append(user_entry)

    mode = get_ai_mode()
    anonymizer = LgpdAnonymizer(state.inputs)
    skills_text = load_skills_prompt()

    tools_used: list[str] = []
    state_updated = False
    reply_text = ""

    if mode == "llm_openai":
        try:
            reply_text, tools_used, state_updated = _call_openai_chat(user_message, state, anonymizer, skills_text)
        except Exception as exc:
            logger.warning("Fallback para modo local apos erro em %s: %s", mode, type(exc).__name__)
            reply_text, tools_used, state_updated = _run_local_deterministic_copilot(user_message, state)
    elif mode == "llm_gemini":
        try:
            reply_text, tools_used, state_updated = _call_gemini_chat(user_message, state, anonymizer, skills_text)
        except Exception as exc:
            logger.warning("Fallback para modo local apos erro em %s: %s", mode, type(exc).__name__)
            reply_text, tools_used, state_updated = _run_local_deterministic_copilot(user_message, state)
    else:
        reply_text, tools_used, state_updated = _run_local_deterministic_copilot(user_message, state)

    assistant_entry = ChatMessage(
        role="assistant",
        content=reply_text,
        tools_used=tools_used,
        deterministic_badge=True,
    )
    state.chat_history.append(assistant_entry)
    return assistant_entry, state_updated
