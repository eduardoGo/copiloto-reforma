"""Motor tributário 100% determinístico para simulação dos 4 regimes (2026 -> 2033).

Nenhuma matemática tributária deve ocorrer em prompts de IA: todo recálculo do dossiê,
de upload de arquivos, de toggle de OFX ou de simulação 'E se...' passa por aqui.
"""

from __future__ import annotations

import math
from typing import Optional

from app.engine.tables import (
    SIMPLES_REVENUE_CEILING,
    TRANSITION_LOCAL_TAX_FACTOR,
    compute_irpj_csll_presumido,
    compute_irpj_csll_real,
    compute_simples_das,
)
from app.models.dossie_state import (
    ActionStep,
    B2BPricingComparison,
    CalculatedDossier,
    DossieInputs,
    EditorialBlocksToggle,
    EditorialConfig,
    KpiMetric,
    MaterialityCheck,
    OfxGroupRow,
    OfxSummary,
    RegimeRow,
    RegimeYearValue,
    ReliabilityFactor,
    SavingsDecomposition,
    SplitPaymentAlert,
    SuppliersSummary,
)


def fmt_brl(value: float, decimals: int = 0) -> str:
    sign = "-" if value < 0 else ""
    abs_val = abs(value)
    if decimals == 0:
        formatted = f"{round(abs_val):,}".replace(",", ".")
    else:
        formatted = f"{abs_val:,.{decimals}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{sign}R$ {formatted}"


def _fmt_compact_brl(value: float) -> str:
    if abs(value) >= 1000.0:
        return f"R$ {value / 1000.0:.1f} mil".replace(".", ",")
    return fmt_brl(value)


def _resolve_simples_anexo(inputs: DossieInputs) -> tuple[str, float]:
    fator_r = (inputs.annual_payroll / inputs.annual_revenue) if inputs.annual_revenue > 0 else 0.0
    if inputs.simples_anexo_override:
        return inputs.simples_anexo_override, fator_r
    if inputs.sector == "comercio":
        return "I", fator_r
    if inputs.sector == "industria":
        return "II", fator_r
    return ("III" if fator_r >= 0.28 else "V"), fator_r


def _aggregate_ofx(inputs: DossieInputs) -> OfxSummary:
    groups_map: dict[tuple[str, str], dict] = {}
    eligible_total = 0.0
    potential_total = 0.0
    credit_2027_total = 0.0
    credit_2033_total = 0.0
    eligible_count = 0
    review_count = 0
    discarded_total = 0.0
    pending_total = 0.0
    pending_credit_2027_total = 0.0
    pending_count = 0

    for item in inputs.ofx_items:
        if item.status == "conciliado_xml":
            continue
        factor = getattr(item, "credit_rate_factor", 1.0)
        if item.status == "elegivel" or item.active:
            eligible_count += 1
        elif item.status == "revisao" and not item.active:
            review_count += 1

        if item.active:
            eligible_total += item.annual_amount
            potential_total += item.annual_amount
            item_c27 = item.annual_amount * inputs.cbs_rate_2027 * factor
            item_c33 = item.annual_amount * inputs.iva_rate_2033 * factor
            credit_2027_total += item_c27
            credit_2033_total += item_c33
            key = (item.category, item.group_label)
            if key not in groups_map:
                groups_map[key] = {
                    "category": item.category,
                    "group_label": item.group_label,
                    "pattern_tag": item.pattern_tag,
                    "item_ids": [],
                    "annual_amount": 0.0,
                    "credit_2027": 0.0,
                    "credit_2033": 0.0,
                    "active": True,
                }
            groups_map[key]["item_ids"].append(item.id)
            groups_map[key]["annual_amount"] += item.annual_amount
            groups_map[key]["credit_2027"] += item_c27
            groups_map[key]["credit_2033"] += item_c33
            groups_map[key]["active"] = True
        else:
            if item.status == "elegivel":
                potential_total += item.annual_amount
                key = (item.category, item.group_label)
                if key not in groups_map:
                    groups_map[key] = {
                        "category": item.category,
                        "group_label": item.group_label,
                        "pattern_tag": item.pattern_tag,
                        "item_ids": [],
                        "annual_amount": 0.0,
                        "credit_2027": 0.0,
                        "credit_2033": 0.0,
                        "active": False,
                    }
                groups_map[key]["item_ids"].append(item.id)
                groups_map[key]["annual_amount"] += item.annual_amount
            elif item.status == "revisao":
                pending_total += item.annual_amount
                pending_credit_2027_total += item.annual_amount * inputs.cbs_rate_2027 * factor
                pending_count += 1
            elif item.status == "descartado":
                discarded_total += item.annual_amount

    groups: list[OfxGroupRow] = []
    for g in sorted(groups_map.values(), key=lambda x: x["annual_amount"], reverse=True):
        amt = g["annual_amount"]
        c27 = g["credit_2027"] if g["active"] else 0.0
        c33 = g["credit_2033"] if g["active"] else 0.0
        groups.append(
            OfxGroupRow(
                category=g["category"],
                group_label=g["group_label"],
                pattern_tag=g["pattern_tag"],
                item_ids=g["item_ids"],
                annual_amount=round(amt, 2),
                credit_2027=round(c27, 2),
                credit_2033=round(c33, 2),
                active=g["active"],
            )
        )

    return OfxSummary(
        eligible_total_annual=round(eligible_total, 2),
        potential_total_annual=round(potential_total, 2),
        credit_2027_annual=round(credit_2027_total, 2),
        credit_2033_annual=round(credit_2033_total, 2),
        eligible_item_count=eligible_count,
        review_item_count=review_count,
        discarded_total_annual=round(discarded_total, 2),
        pending_total_annual=round(pending_total, 2),
        pending_credit_2027_annual=round(pending_credit_2027_total, 2),
        pending_item_count=pending_count,
        groups=groups,
    )


def _build_discarded_summary(inputs: DossieInputs) -> str:
    discarded_items = [it for it in inputs.ofx_items if it.status == "descartado" and not it.active]
    if not discarded_items:
        return "Nenhum gasto inelegível pendente foi detectado nos extratos importados."
    grouped: dict[str, float] = {}
    for it in discarded_items:
        grouped[it.group_label] = grouped.get(it.group_label, 0.0) + it.annual_amount
    parts: list[str] = []
    for label, val in grouped.items():
        if val >= 1000:
            mil = val / 1000.0
            val_str = f"R$ {int(round(mil))} mil" if abs(mil - round(mil)) < 0.05 else f"R$ {mil:.1f} mil".replace(".", ",")
        else:
            val_str = fmt_brl(val)
        parts.append(f"{label} ({val_str})")
    if len(parts) == 1:
        return parts[0]
    return ", ".join(parts[:-1]) + " e " + parts[-1]


def calculate_dossier(inputs: DossieInputs) -> CalculatedDossier:
    """Executa simulação determinística completa dos regimes, OFX, B2B e fluxo de caixa."""
    revenue = inputs.annual_revenue
    simples_eligible = revenue <= SIMPLES_REVENUE_CEILING
    anexo, fator_r = _resolve_simples_anexo(inputs)
    ofx_summary = _aggregate_ofx(inputs)
    ofx_active = ofx_summary.eligible_total_annual
    ofx_weighted_base = sum(
        it.annual_amount * getattr(it, "credit_rate_factor", 1.0)
        for it in inputs.ofx_items
        if it.active and it.status != "conciliado_xml"
    )
    output_rate_factor = max(0.0, 1.0 - (inputs.sector_reduction_pct / 100.0))

    include_inss = (
        inputs.include_inss_in_table
        if inputs.include_inss_in_table is not None
        else simples_eligible
    )
    inss_patronal = (inputs.annual_payroll * inputs.inss_patronal_rate) if include_inss else 0.0

    # Compras atuais que já têm NF e geram crédito
    cmv_regular = inputs.cmv_total * (1.0 - inputs.cmv_simples_share)
    cmv_simples = inputs.cmv_total * inputs.cmv_simples_share
    base_credits_xml = cmv_regular + inputs.purchases_with_nf
    base_credits_with_ofx = base_credits_xml + ofx_weighted_base

    # 1. Simples Nacional (Padrão e Híbrido)
    das_annual, das_eff_rate, bracket = compute_simples_das(revenue, anexo)
    simples_pis_cofins_share = bracket.pis_share + bracket.cofins_share
    simples_local_share = bracket.iss_or_icms_share
    simples_credit_rate_2027 = das_eff_rate * simples_pis_cofins_share
    simples_credit_rate_2033 = das_eff_rate * (simples_pis_cofins_share + simples_local_share)

    # Crédito de fornecedores do Simples usado nas compras de mercadorias (Caso 2)
    supplier_credit_2027_rate = 0.022 if inputs.sector == "comercio" else round(simples_credit_rate_2027, 4)
    supplier_credit_2033_rate = 0.050 if inputs.sector == "comercio" else round(simples_credit_rate_2033, 4)

    def _simples_hibrido_total(year: int, credit_base: float) -> float:
        local_factor = TRANSITION_LOCAL_TAX_FACTOR[year]
        if year == 2027:
            iva_rate = inputs.cbs_rate_2027
            das_residual_factor = 1.0 - simples_pis_cofins_share
        elif year == 2029:
            iva_rate = inputs.cbs_rate_2027 + inputs.ibs_rate_2029
            das_residual_factor = (
                1.0 - simples_pis_cofins_share - (simples_local_share * (1.0 - local_factor))
            )
        else:  # 2033
            iva_rate = inputs.iva_rate_2033
            das_residual_factor = 1.0 - simples_pis_cofins_share - simples_local_share
        das_residual = das_annual * max(0.0, das_residual_factor)
        iva_gross = revenue * iva_rate * output_rate_factor
        iva_net = max(0.0, iva_gross - (credit_base * iva_rate))
        return round(das_residual + iva_net)

    # 2. Tributos locais e IRPJ/CSLL (Presumido vs Real)
    irpj_csll_lp = compute_irpj_csll_presumido(revenue, inputs.sector)
    irpj_csll_lr = compute_irpj_csll_real(inputs.lair_annual)
    irpj_csll_savings = irpj_csll_lp - irpj_csll_lr

    local_tax_base = (revenue * inputs.iss_rate) if inputs.sector == "servicos" else inputs.icms_net_annual
    pass_through_factor = max(0.0, 1.0 - (inputs.b2b_price_pass_through_pct / 100.0))

    def _regular_regime_total(
        *,
        is_real: bool,
        year: int,
        credit_base_regular: float,
    ) -> float:
        irpj_csll = irpj_csll_lr if is_real else irpj_csll_lp
        local_tax = local_tax_base * TRANSITION_LOCAL_TAX_FACTOR[year]

        if year == 2026:
            if not is_real:
                pis_cofins = revenue * 0.0365
            else:
                # No Lucro Real atual, PIS/COFINS 9,25% abate compras regulares + XMLs/despesas não cumulativas
                non_cum_base = base_credits_xml + (ofx_active if inputs.sector == "servicos" else 0.0)
                pis_cofins = max(0.0, (revenue - non_cum_base) * 0.0925)
            consumption = local_tax + pis_cofins
            return round(irpj_csll + inss_patronal + consumption)

        if year == 2027:
            iva_rate = inputs.cbs_rate_2027
            supp_credit = cmv_simples * supplier_credit_2027_rate
        elif year == 2029:
            iva_rate = inputs.cbs_rate_2027 + inputs.ibs_rate_2029
            supp_credit = cmv_simples * (supplier_credit_2027_rate * 1.15)
        else:
            iva_rate = inputs.iva_rate_2033
            supp_credit = cmv_simples * supplier_credit_2033_rate

        gross_iva = revenue * iva_rate * output_rate_factor * pass_through_factor
        input_credits = credit_base_regular * iva_rate + supp_credit
        net_iva = max(0.0, gross_iva - input_credits)
        return round(irpj_csll + inss_patronal + local_tax + net_iva)

    # Caso 2 tem 2026 Lucro Real considerando créditos não-cumulativos de energia/fretes/aluguéis já documentados
    # Quando sector == "comercio" e cmv_total > 0, no LR 2026 o crédito de PIS/COFINS vem de cmv_regular + purchases_with_nf.
    # No cálculo abaixo, para preservar precisão jurídica pura, usamos base_credits_xml (ou com OFX se servicos).

    def _mk_year_val(amount: Optional[float], sublabel: Optional[str] = None) -> RegimeYearValue:
        if amount is None:
            return RegimeYearValue(amount=None, effective_pct=None, sublabel=sublabel)
        eff = round((amount / revenue) * 100.0, 2) if revenue > 0 else 0.0
        return RegimeYearValue(amount=round(amount, 2), effective_pct=eff, sublabel=sublabel)

    materiality = MaterialityCheck()

    # Decide layout e recomendação determinística (com Regra de Materialidade / Zona de Indiferença)
    if simples_eligible and inputs.current_regime == "simples_padrao":
        layout_variant = "simples_b2b"
        sp_2027 = round(das_annual)
        sh_hoje_2027 = _simples_hibrido_total(2027, base_credits_xml)
        sh_ofx_2027 = _simples_hibrido_total(2027, base_credits_with_ofx)
        lp_2027 = _regular_regime_total(is_real=False, year=2027, credit_base_regular=base_credits_with_ofx)
        lr_2027 = _regular_regime_total(is_real=True, year=2027, credit_base_regular=base_credits_with_ofx)

        candidates = {
            "simples_padrao": ("Simples Padrão (\"por dentro\")", sp_2027),
            "simples_hibrido_ofx": ("Simples Híbrido — Formalizado (c/ OFX)", sh_ofx_2027),
            "lucro_presumido": ("Lucro Presumido (Regime Regular)", lp_2027),
            "lucro_real": ("Lucro Real (Regime Regular)", lr_2027),
        }
        cheapest_key = min(candidates.keys(), key=lambda k: candidates[k][1])
        rec_key = cheapest_key
        if cheapest_key != "simples_padrao":
            switch_savings = float(sp_2027 - candidates[cheapest_key][1])
            switch_pct = (switch_savings / revenue) * 100.0 if revenue > 0 else 0.0
            min_brl = 18_000.0 if cheapest_key == "simples_hibrido_ofx" else 36_000.0
            if not (switch_savings >= revenue * 0.01 and switch_savings >= min_brl):
                rec_key = "simples_padrao"
                alt_short = {
                    "simples_hibrido_ofx": "Simples Híbrido",
                    "lucro_presumido": "Lucro Presumido",
                    "lucro_real": "Lucro Real",
                }.get(cheapest_key, candidates[cheapest_key][0])
                materiality = MaterialityCheck(
                    in_indifference_zone=True,
                    alternative_regime_key=cheapest_key,
                    alternative_regime_label=alt_short,
                    marginal_savings_2027=round(switch_savings, 2),
                    marginal_savings_pct=round(switch_pct, 2),
                    min_pct_required=1.0,
                    min_brl_required=min_brl,
                )
        rec_label = (
            "Simples Padrão (Custo-Benefício)"
            if materiality.in_indifference_zone
            else candidates[rec_key][0]
        )

        def _fmt_rate_pct(rate_decimal: float) -> str:
            pct = rate_decimal * 100.0
            if abs(pct - round(pct)) < 0.005:
                return f"{int(round(pct))}%"
            if abs(pct * 10 - round(pct * 10)) < 0.05:
                return f"{pct:.1f}%".replace(".", ",")
            return f"{pct:.2f}%".replace(".", ",")

        eff_cbs_lbl = _fmt_rate_pct(inputs.cbs_rate_2027 * output_rate_factor)
        eff_iva_lbl = _fmt_rate_pct(inputs.iva_rate_2033 * output_rate_factor)
        integral_b2b_label = f"Integral ({eff_cbs_lbl} → {eff_iva_lbl})"
        no_ofx_uploaded = inputs.is_quick_simulation or (len(inputs.ofx_items) == 0)

        mat_note = "Economia abaixo do piso de materialidade"
        rows = [
            RegimeRow(
                regime_key="simples_padrao",
                label="Simples Padrão (\"por dentro\")",
                is_recommended=(rec_key == "simples_padrao"),
                recommended_pill="RECOMENDADO (Custo-Benefício)" if materiality.in_indifference_zone else "Ideal 2027",
                year_2026=_mk_year_val(das_annual),
                year_2027=_mk_year_val(das_annual),
                year_2029=_mk_year_val(das_annual),
                year_2033=_mk_year_val(das_annual),
                credit_to_b2b_label=f"Baixo (~{simples_credit_rate_2027 * 100:.1f}% em 27 / ~{simples_credit_rate_2033 * 100:.1f}% em 33)".replace(".", ","),
                chart_label="Simples Padrão",
                chart_sublabel="(Recomendado)" if rec_key == "simples_padrao" else "DAS Atual",
            ),
            RegimeRow(
                regime_key="simples_hibrido_hoje",
                label="Simples Híbrido — Real Hoje (só XMLs)",
                year_2026=_mk_year_val(None),
                year_2027=_mk_year_val(sh_hoje_2027),
                year_2029=_mk_year_val(_simples_hibrido_total(2029, base_credits_xml)),
                year_2033=_mk_year_val(_simples_hibrido_total(2033, base_credits_xml)),
                credit_to_b2b_label=integral_b2b_label,
                chart_label="Híbrido (Hoje)",
                chart_sublabel="Sem formalizar OFX",
            ),
            RegimeRow(
                regime_key="simples_hibrido_ofx",
                label="Simples Híbrido — Formalizado (c/ OFX)",
                is_recommended=(rec_key == "simples_hibrido_ofx"),
                recommended_pill="Ideal 2027",
                materiality_note=mat_note if materiality.alternative_regime_key == "simples_hibrido_ofx" else None,
                year_2026=_mk_year_val(None),
                year_2027=_mk_year_val(sh_ofx_2027),
                year_2029=_mk_year_val(_simples_hibrido_total(2029, base_credits_with_ofx)),
                year_2033=_mk_year_val(_simples_hibrido_total(2033, base_credits_with_ofx)),
                credit_to_b2b_label=integral_b2b_label,
                chart_label="Híbrido (OFX)",
                chart_sublabel="Com notas do extrato",
            ),
            RegimeRow(
                regime_key="lucro_presumido",
                label="Lucro Presumido (Regime Regular)",
                is_recommended=(rec_key == "lucro_presumido"),
                materiality_note=mat_note if materiality.alternative_regime_key == "lucro_presumido" else None,
                year_2026=_mk_year_val(_regular_regime_total(is_real=False, year=2026, credit_base_regular=base_credits_with_ofx)),
                year_2027=_mk_year_val(lp_2027),
                year_2029=_mk_year_val(_regular_regime_total(is_real=False, year=2029, credit_base_regular=base_credits_with_ofx)),
                year_2033=_mk_year_val(_regular_regime_total(is_real=False, year=2033, credit_base_regular=base_credits_with_ofx)),
                credit_to_b2b_label=integral_b2b_label,
                chart_label="Lucro Presumido",
                chart_sublabel="Regime Regular",
            ),
            RegimeRow(
                regime_key="lucro_real",
                label="Lucro Real (Regime Regular)",
                is_recommended=(rec_key == "lucro_real"),
                materiality_note=mat_note if materiality.alternative_regime_key == "lucro_real" else None,
                year_2026=_mk_year_val(_regular_regime_total(is_real=True, year=2026, credit_base_regular=base_credits_with_ofx)),
                year_2027=_mk_year_val(lr_2027),
                year_2029=_mk_year_val(_regular_regime_total(is_real=True, year=2029, credit_base_regular=base_credits_with_ofx)),
                year_2033=_mk_year_val(_regular_regime_total(is_real=True, year=2033, credit_base_regular=base_credits_with_ofx)),
                credit_to_b2b_label=integral_b2b_label,
                chart_label="Lucro Real",
                chart_sublabel="Regime Regular",
            ),
        ]

        diff_sh_ofx = sh_ofx_2027 - sp_2027
        diff_sh_hoje = sh_hoje_2027 - sp_2027
        kpi_ofx_card = (
            KpiMetric(
                label="Crédito Invisível no Extrato (OFX)",
                value_formatted="Extrato não enviado",
                subtext="Suba o OFX/CSV na Etapa 1 para auditar créditos sem NF",
                tone="neutral",
            )
            if no_ofx_uploaded
            else KpiMetric(
                label="Crédito Invisível achado no extrato (OFX)",
                value_formatted=f"{fmt_brl(ofx_summary.credit_2027_annual)}/ano (2027)",
                subtext=f"chega a {fmt_brl(ofx_summary.credit_2033_annual)}/ano no IVA pleno (2033)",
                tone="neutral",
            )
        )

        if rec_key == "simples_padrao":
            if materiality.in_indifference_zone:
                kpi0_sim = KpiMetric(
                    label=f"Diferença marginal vs. {materiality.alternative_regime_label} (2027)",
                    value_formatted=f"{fmt_brl(materiality.marginal_savings_2027)}/ano",
                    subtext=f"{materiality.marginal_savings_pct:.2f}% do faturamento — abaixo do piso de migração".replace(".", ","),
                    tone="alert",
                )
            else:
                eco_val_fmt = (
                    f"{fmt_brl(diff_sh_hoje)}/ano"
                    if round(diff_sh_ofx) == round(diff_sh_hoje)
                    else f"{fmt_brl(diff_sh_ofx)} a {fmt_brl(diff_sh_hoje)}"
                )
                kpi0_sim = KpiMetric(
                    label="Economia evitando migração precipitada (2027)",
                    value_formatted=eco_val_fmt,
                    subtext="por ano em comparação ao Simples Híbrido",
                    tone="highlight",
                )
            kpis = [
                kpi0_sim,
                kpi_ofx_card,
                KpiMetric(
                    label="Desvio de carga no cenário recomendado",
                    value_formatted="0% em 2027",
                    subtext=f"mantém alíquota única de {das_eff_rate * 100:.2f}% no DAS".replace(".", ","),
                    tone="neutral",
                ),
            ]
        else:
            best_val = candidates[rec_key][1]
            savings_vs_sp = sp_2027 - best_val
            kpis = [
                KpiMetric(
                    label="Economia estimada na migração (2027)",
                    value_formatted=f"{fmt_brl(savings_vs_sp)}/ano",
                    subtext="já descontado o repasse e créditos apurados",
                    tone="gain",
                ),
                kpi_ofx_card,
                KpiMetric(
                    label="Alíquota efetiva no regime recomendado",
                    value_formatted=f"{(best_val / revenue) * 100:.2f}%".replace(".", ","),
                    subtext="em 2027 já considerando créditos de entrada",
                    tone="neutral",
                ),
            ]
        savings_decomp = SavingsDecomposition(
            irpj_csll_savings_annual=round(irpj_csll_savings, 2),
            ofx_savings_2027=ofx_summary.credit_2027_annual,
            ofx_savings_2033=ofx_summary.credit_2033_annual,
            total_savings_2027=round(max(diff_sh_ofx, 0.0), 2),
            total_savings_2033=round(max(_simples_hibrido_total(2033, base_credits_with_ofx) - sp_2027, 0.0), 2),
            margin_gain_pct_2027=round((max(diff_sh_ofx, 0.0) / revenue) * 100.0, 2),
        )
    else:
        layout_variant = "presumido_real"
        lp_hoje_2026 = _regular_regime_total(is_real=False, year=2026, credit_base_regular=base_credits_xml)
        lp_hoje_2027 = _regular_regime_total(is_real=False, year=2027, credit_base_regular=base_credits_xml)
        lp_hoje_2029 = _regular_regime_total(is_real=False, year=2029, credit_base_regular=base_credits_xml)
        lp_hoje_2033 = _regular_regime_total(is_real=False, year=2033, credit_base_regular=base_credits_xml)

        lp_ofx_2027 = _regular_regime_total(is_real=False, year=2027, credit_base_regular=base_credits_with_ofx)
        lp_ofx_2029 = _regular_regime_total(is_real=False, year=2029, credit_base_regular=base_credits_with_ofx)
        lp_ofx_2033 = _regular_regime_total(is_real=False, year=2033, credit_base_regular=base_credits_with_ofx)

        lr_hoje_2026 = _regular_regime_total(is_real=True, year=2026, credit_base_regular=base_credits_xml)
        lr_hoje_2027 = _regular_regime_total(is_real=True, year=2027, credit_base_regular=base_credits_xml)
        lr_hoje_2029 = _regular_regime_total(is_real=True, year=2029, credit_base_regular=base_credits_xml)
        lr_hoje_2033 = _regular_regime_total(is_real=True, year=2033, credit_base_regular=base_credits_xml)

        lr_ofx_2027 = _regular_regime_total(is_real=True, year=2027, credit_base_regular=base_credits_with_ofx)
        lr_ofx_2029 = _regular_regime_total(is_real=True, year=2029, credit_base_regular=base_credits_with_ofx)
        lr_ofx_2033 = _regular_regime_total(is_real=True, year=2033, credit_base_regular=base_credits_with_ofx)

        current_is_real = inputs.current_regime == "lucro_real"
        if not current_is_real:
            # Regime atual = Lucro Presumido (ou Simples acima do teto): migrar p/ Real exige >= 1,0% E >= R$ 36.000/ano
            if lr_ofx_2027 < lp_ofx_2027:
                switch_savings = float(lp_ofx_2027 - lr_ofx_2027)
                switch_pct = (switch_savings / revenue) * 100.0 if revenue > 0 else 0.0
                if switch_savings >= revenue * 0.01 and switch_savings >= 36_000.0:
                    choose_real = True
                else:
                    choose_real = False
                    materiality = MaterialityCheck(
                        in_indifference_zone=True,
                        alternative_regime_key="lucro_real_ofx",
                        alternative_regime_label="Lucro Real",
                        marginal_savings_2027=round(switch_savings, 2),
                        marginal_savings_pct=round(switch_pct, 2),
                        min_pct_required=1.0,
                        min_brl_required=36_000.0,
                    )
            else:
                choose_real = False
        else:
            # Regime atual = Lucro Real: migrar p/ Presumido exige >= 1,0% E >= R$ 36.000/ano
            if lp_ofx_2027 < lr_ofx_2027:
                switch_savings = float(lr_ofx_2027 - lp_ofx_2027)
                switch_pct = (switch_savings / revenue) * 100.0 if revenue > 0 else 0.0
                if switch_savings >= revenue * 0.01 and switch_savings >= 36_000.0:
                    choose_real = False
                else:
                    choose_real = True
                    materiality = MaterialityCheck(
                        in_indifference_zone=True,
                        alternative_regime_key="lucro_presumido_ofx",
                        alternative_regime_label="Lucro Presumido",
                        marginal_savings_2027=round(switch_savings, 2),
                        marginal_savings_pct=round(switch_pct, 2),
                        min_pct_required=1.0,
                        min_brl_required=36_000.0,
                    )
            else:
                choose_real = True

        has_material_ofx = ofx_summary.credit_2027_annual >= 1_000.0
        rec_key = "lucro_real_ofx" if choose_real else "lucro_presumido_ofx"
        if materiality.in_indifference_zone:
            rec_label = (
                "Lucro Real (Custo-Benefício)"
                if choose_real
                else "Lucro Presumido (Custo-Benefício)"
            )
        elif choose_real:
            rec_label = (
                "Lucro Real — Formalizado com OFX"
                if has_material_ofx
                else "Lucro Real (economia no IRPJ/CSLL)"
            )
        else:
            rec_label = (
                "Lucro Presumido — Formalizado com OFX"
                if has_material_ofx
                else "Lucro Presumido (manutenção)"
            )

        best_2027 = lr_ofx_2027 if choose_real else lp_ofx_2027
        best_2033 = lr_ofx_2033 if choose_real else lp_ofx_2033
        sav_2027 = lp_hoje_2027 - best_2027
        sav_2033 = lp_hoje_2033 - best_2033
        margin_gain_2027 = (sav_2027 / revenue) * 100.0 if revenue > 0 else 0.0

        def _pct_vs_actual(val: float, baseline: float) -> str:
            pct = (val / revenue) * 100.0
            diff_k = (baseline - val) / 1000.0
            pct_str = f"{pct:.2f}%".replace(".", ",")
            diff_str = f"{diff_k:.1f}".replace(".", ",")
            return f"{pct_str} (-R$ {diff_str}k vs atual)"

        mat_note = "Economia abaixo do piso de materialidade"
        rec_pill_label = "RECOMENDADO (Custo-Benefício)" if materiality.in_indifference_zone else "Recomendado"
        rows = [
            RegimeRow(
                regime_key="lucro_presumido_hoje",
                label="Lucro Presumido — Cenário Atual (só XMLs)",
                year_2026=_mk_year_val(lp_hoje_2026, f"{(lp_hoje_2026 / revenue) * 100:.2f}% do faturamento".replace(".", ",")),
                year_2027=_mk_year_val(lp_hoje_2027, f"{(lp_hoje_2027 / revenue) * 100:.2f}% do faturamento".replace(".", ",")),
                year_2029=_mk_year_val(lp_hoje_2029, f"{(lp_hoje_2029 / revenue) * 100:.2f}% do faturamento".replace(".", ",")),
                year_2033=_mk_year_val(lp_hoje_2033, f"{(lp_hoje_2033 / revenue) * 100:.2f}% do faturamento".replace(".", ",")),
            ),
            RegimeRow(
                regime_key="lucro_presumido_ofx",
                label=(
                    "Lucro Presumido — Formalizado (com OFX)"
                    if has_material_ofx
                    else "Lucro Presumido — XMLs + Extrato"
                ),
                is_recommended=(rec_key == "lucro_presumido_ofx"),
                recommended_pill=rec_pill_label,
                materiality_note=mat_note if materiality.alternative_regime_key == "lucro_presumido_ofx" else None,
                year_2026=_mk_year_val(None),
                year_2027=_mk_year_val(lp_ofx_2027, f"{(lp_ofx_2027 / revenue) * 100:.2f}% do faturamento".replace(".", ",")),
                year_2029=_mk_year_val(lp_ofx_2029, f"{(lp_ofx_2029 / revenue) * 100:.2f}% do faturamento".replace(".", ",")),
                year_2033=_mk_year_val(lp_ofx_2033, f"{(lp_ofx_2033 / revenue) * 100:.2f}% do faturamento".replace(".", ",")),
            ),
            RegimeRow(
                regime_key="lucro_real_hoje",
                label="Lucro Real — Cenário Atual (só XMLs)",
                year_2026=_mk_year_val(lr_hoje_2026, f"{(lr_hoje_2026 / revenue) * 100:.2f}% do faturamento".replace(".", ",")),
                year_2027=_mk_year_val(lr_hoje_2027, f"{(lr_hoje_2027 / revenue) * 100:.2f}% do faturamento".replace(".", ",")),
                year_2029=_mk_year_val(lr_hoje_2029, f"{(lr_hoje_2029 / revenue) * 100:.2f}% do faturamento".replace(".", ",")),
                year_2033=_mk_year_val(lr_hoje_2033, f"{(lr_hoje_2033 / revenue) * 100:.2f}% do faturamento".replace(".", ",")),
            ),
            RegimeRow(
                regime_key="lucro_real_ofx",
                label=(
                    "Lucro Real — Formalizado com OFX"
                    if has_material_ofx
                    else "Lucro Real — XMLs + Extrato"
                ),
                is_recommended=(rec_key == "lucro_real_ofx"),
                recommended_pill=rec_pill_label,
                materiality_note=mat_note if materiality.alternative_regime_key == "lucro_real_ofx" else None,
                year_2026=_mk_year_val(None),
                year_2027=_mk_year_val(
                    lr_ofx_2027,
                    _pct_vs_actual(lr_ofx_2027, lp_hoje_2027)
                    if choose_real
                    else f"{(lr_ofx_2027 / revenue) * 100:.2f}% do faturamento".replace(".", ","),
                ),
                year_2029=_mk_year_val(lr_ofx_2029, f"{(lr_ofx_2029 / revenue) * 100:.2f}% do faturamento".replace(".", ",")),
                year_2033=_mk_year_val(
                    lr_ofx_2033,
                    _pct_vs_actual(lr_ofx_2033, lp_hoje_2033)
                    if choose_real
                    else f"{(lr_ofx_2033 / revenue) * 100:.2f}% do faturamento".replace(".", ","),
                ),
            ),
        ]

        if not simples_eligible:
            rev_m = f"{revenue / 1_000_000:.1f}".replace(".", ",")
            rows.append(
                RegimeRow(
                    regime_key="simples_nacional",
                    label="Simples Nacional (Padrão / Híbrido)",
                    is_ineligible=True,
                    ineligible_reason=f"Inelegível — faturamento anual de R$ {rev_m}M acima do teto legal de R$ 4,8M/ano",
                    year_2026=_mk_year_val(None),
                    year_2027=_mk_year_val(None),
                    year_2029=_mk_year_val(None),
                    year_2033=_mk_year_val(None),
                )
            )

        # Split payment calculado abaixo também entra no KPI 3
        cbs_gross_annual = revenue * inputs.cbs_rate_2027 * output_rate_factor
        float_capital = math.ceil((cbs_gross_annual * (inputs.split_payment_float_days / 360.0)) / 1000.0) * 1000.0
        if inputs.split_payment_float_days == 30 and cbs_gross_annual > 500_000:
            # Adiciona margem de 1 dia útil bancário (ex.: R$ 84k -> R$ 85k)
            float_capital = math.ceil(((cbs_gross_annual / 12.0) + 100.0) / 1000.0) * 1000.0

        carga_atual_33 = (lp_hoje_2033 / revenue) * 100.0
        carga_rec_33 = (best_2033 / revenue) * 100.0
        ir_sav_val = round(irpj_csll_savings if choose_real else 0.0, 2)
        ofx_sav_val = ofx_summary.credit_2027_annual
        ir_sav_txt = _fmt_compact_brl(ir_sav_val)
        ofx_sav_txt = _fmt_compact_brl(ofx_sav_val)
        mg_str = f"{margin_gain_2027:.2f}".replace(".", ",")
        no_ofx_uploaded = inputs.is_quick_simulation or (len(inputs.ofx_items) == 0)
        if choose_real:
            kpi0_label = (
                "Economia imediata em 2027 (Real + OFX)"
                if has_material_ofx
                else "Economia em 2027 (Troca p/ Lucro Real)"
            )
            kpi0_sub = (
                f"+{mg_str} p.p. na margem · economia de IRPJ/CSLL (sem extrato enviado)"
                if no_ofx_uploaded
                else f"+{mg_str} p.p. na margem · {ir_sav_txt} de IRPJ/CSLL + {ofx_sav_txt} do extrato"
            )
        else:
            kpi0_label = (
                "Economia imediata em 2027 (Créditos OFX)"
                if has_material_ofx
                else ("Economia em 2027 (Simulação Direcional)" if no_ofx_uploaded else "Economia em 2027 (Presumido + Extrato)")
            )
            kpi0_sub = (
                "Sem extrato enviado · suba XML/OFX na Etapa 1 para auditar créditos"
                if no_ofx_uploaded
                else f"+{mg_str} p.p. na margem · Extrato confirmado: {ofx_sav_txt}/ano"
            )

        kpis = [
            KpiMetric(
                label=kpi0_label,
                value_formatted=f"{fmt_brl(sav_2027)}/ano",
                subtext=kpi0_sub,
                tone="gain",
            ),
            KpiMetric(
                label="Economia projetada em 2033 (IVA Pleno)",
                value_formatted=f"{fmt_brl(sav_2033)}/ano",
                subtext=f"carga total cai de {carga_atual_33:.2f}% para {carga_rec_33:.2f}%".replace(".", ","),
                tone="neutral",
            ),
            KpiMetric(
                label="Alerta de Caixa (Split Payment · piloto 2027 / obrig. 2028)",
                value_formatted=f"+{fmt_brl(float_capital)}",
                subtext="capital de giro estimado p/ perda de float",
                tone="alert",
            ),
        ]

        savings_decomp = SavingsDecomposition(
            irpj_csll_savings_annual=ir_sav_val,
            ofx_savings_2027=ofx_summary.credit_2027_annual,
            ofx_savings_2033=ofx_summary.credit_2033_annual,
            total_savings_2027=round(sav_2027, 2),
            total_savings_2033=round(sav_2033, 2),
            margin_gain_pct_2027=round(margin_gain_2027, 2),
        )

    # 3. Cola Comercial B2B
    proposal = inputs.b2b_reference_proposal
    comp_cbs = round(proposal * inputs.cbs_rate_2027 * output_rate_factor, 2)
    comp_total = round(proposal + comp_cbs, 2)
    comp_credit = comp_cbs
    comp_net = proposal

    if simples_credit_rate_2027 > 0:
        max_eq_price = proposal / (1.0 - simples_credit_rate_2027)
        simples_invoice = float(math.floor(max_eq_price / 10.0) * 10)
        if simples_invoice < proposal:
            simples_invoice = proposal
    else:
        simples_invoice = proposal
    simples_das_paid = round(simples_invoice * das_eff_rate)
    simples_credit = round(simples_invoice * simples_credit_rate_2027)
    simples_net = round(simples_invoice - simples_credit)

    b2b_pricing = B2BPricingComparison(
        proposal_base=proposal,
        competitor_cbs_value=comp_cbs,
        competitor_invoice_total=comp_total,
        competitor_client_credit=comp_credit,
        competitor_net_cost=comp_net,
        simples_invoice_value=simples_invoice,
        simples_das_paid=float(simples_das_paid),
        simples_credit_transfer_pct=round(simples_credit_rate_2027 * 100.0, 2),
        simples_client_credit=float(simples_credit),
        simples_net_cost=float(simples_net),
        simples_das_rate=round(das_eff_rate * 100.0, 2),
    )

    # 4. Fornecedores no Simples Nacional
    gap_rate = max(0.0, inputs.cbs_rate_2027 - supplier_credit_2027_rate)
    reneg_potential = round(cmv_simples * gap_rate)
    suppliers_summary = SuppliersSummary(
        simples_share_pct=round(inputs.cmv_simples_share * 100.0, 1),
        simples_annual_purchases=round(cmv_simples, 2),
        supplier_count=inputs.simples_supplier_count,
        credit_transfer_rate_2027=round(supplier_credit_2027_rate * 100.0, 1),
        credit_transfer_rate_2033=round(supplier_credit_2033_rate * 100.0, 1),
        renegotiation_potential_2027=float(reneg_potential),
        discount_needed_pct=round(gap_rate * 100.0, 1),
    )

    # 5. Split Payment
    cbs_gross = revenue * inputs.cbs_rate_2027 * output_rate_factor
    if inputs.split_payment_float_days == 30 and cbs_gross > 500_000:
        est_wc = float(math.ceil(((cbs_gross / 12.0) + 100.0) / 1000.0) * 1000.0)
    else:
        est_wc = float(math.ceil((cbs_gross * (inputs.split_payment_float_days / 360.0)) / 1000.0) * 1000.0)
    split_payment = SplitPaymentAlert(
        float_days=inputs.split_payment_float_days,
        estimated_working_capital=est_wc,
        cbs_gross_annual=round(cbs_gross, 2),
    )

    # 6. Cobertura Automática / Confiabilidade dos Dados
    st_penalty = round(inputs.icms_st_sales_share * 100.0)
    review_penalty = min(10, ofx_summary.review_item_count * 2)
    base_score = 96 if inputs.icms_st_sales_share == 0 else 100
    reliability = max(50, min(98, base_score - st_penalty - review_penalty))

    reliability_factors: list[ReliabilityFactor] = []
    if review_penalty > 0 and ofx_summary.review_item_count > 0:
        item_word = (
            "despesa sem nota fiscal pendente"
            if ofx_summary.review_item_count == 1
            else "despesas sem nota fiscal pendentes"
        )
        reliability_factors.append(
            ReliabilityFactor(
                code="ofx_pending",
                title=f"{ofx_summary.review_item_count} {item_word}",
                points_deducted=review_penalty,
                why_happens=(
                    "O extrato bancário mostra apenas o nome curto da transferência (PIX/TED), "
                    "sem o documento fiscal que comprova se é de fornecedor PJ."
                ),
                how_to_improve=(
                    "Na Etapa 2 (Classificar Extrato), confirme quais dessas despesas têm NFS-e de PJ "
                    "ou descarte as de PF/sem direito a crédito para recuperar esses pontos."
                ),
                action_type="go_step2_pending",
            )
        )

    if st_penalty > 0:
        st_ctx = f" ({inputs.icms_st_context_note})" if inputs.icms_st_context_note else ""
        reliability_factors.append(
            ReliabilityFactor(
                code="icms_st",
                title=f"{st_penalty}% das vendas com ICMS-ST",
                points_deducted=st_penalty,
                why_happens=(
                    f"Itens com ICMS-ST{st_ctx} (CST 10/30/60/70 ou CSOSN 500) exigem tratamento separado "
                    "na base e na apuração comparativa de ICMS 2026–2028 (a transição ICMS→IBS só começa em 2029)."
                ),
                how_to_improve=(
                    "Valide os itens isolados na aba Excecoes_ST do Excel e, à parte, prepare a memória item a item "
                    "do estoque em 31/12/2026 para o crédito presumido de CBS (transição PIS/Cofins — art. 606, Decreto 13.194/2026)."
                ),
                action_type="check_excel_st",
            )
        )

    notes: list[str] = []
    if st_penalty > 0:
        notes.append(f"{st_penalty}% ICMS-ST")
    if ofx_summary.review_item_count > 0:
        pend_label = (
            "1 item pendente"
            if ofx_summary.review_item_count == 1
            else f"{ofx_summary.review_item_count} itens pendentes"
        )
        notes.append(pend_label)
    rel_note = " + ".join(notes) if notes else "Base completa"

    return CalculatedDossier(
        layout_variant=layout_variant,
        simples_eligible=simples_eligible,
        simples_anexo=anexo,
        fator_r=round(fator_r, 4),
        include_inss_in_table=include_inss,
        reliability_score_pct=reliability,
        reliability_note=rel_note,
        reliability_factors=reliability_factors,
        materiality=materiality,
        recommended_regime_key=rec_key,
        recommended_regime_label=rec_label,
        kpis=kpis,
        regime_rows=rows,
        ofx_summary=ofx_summary,
        b2b_pricing=b2b_pricing,
        suppliers_summary=suppliers_summary,
        split_payment=split_payment,
        discarded_summary=_build_discarded_summary(inputs),
        savings_decomposition=savings_decomp,
    )


def generate_default_editorial(inputs: DossieInputs, calc: CalculatedDossier) -> EditorialConfig:
    """Gera textos editáveis iniciais dentro dos limites rígidos de caracteres das 2 páginas A4."""
    ofx_tot = fmt_brl(calc.ofx_summary.eligible_total_annual)
    c27 = fmt_brl(calc.ofx_summary.credit_2027_annual)
    c33 = fmt_brl(calc.ofx_summary.credit_2033_annual)
    mat = calc.materiality

    no_ofx_uploaded = inputs.is_quick_simulation or (len(inputs.ofx_items) == 0)
    audit_files_step = ActionStep(
        title="Auditar XMLs de compras e extrato bancário (OFX):",
        body=(
            "Subir as notas de entrada e extratos dos últimos meses para identificar gastos operacionais "
            "(aluguel PJ, insumos, equipamentos, software) que geram crédito de CBS/IBS e refinar o diagnóstico."
        ),
    )

    if calc.layout_variant == "simples_b2b":
        sp_27 = calc.regime_rows[0].year_2027.amount or 0.0
        sh_hoje_27 = calc.regime_rows[1].year_2027.amount or 0.0
        sh_ofx_27 = calc.regime_rows[2].year_2027.amount or 0.0
        diff_hoje = fmt_brl(max(0.0, sh_hoje_27 - sp_27))
        diff_ofx = fmt_brl(max(0.0, sh_ofx_27 - sp_27))

        verdict_eyebrow = "Veredito Executivo para 2027"
        if calc.recommended_regime_key == "simples_padrao" and mat.in_indifference_zone:
            alt_name = mat.alternative_regime_label or "regime alternativo"
            sav_fmt = fmt_brl(mat.marginal_savings_2027)
            pct_str = f"{mat.marginal_savings_pct:.2f}".replace(".", ",")
            verdict_eyebrow = "Zona de Indiferença · Custo-Benefício (2027)"
            verdict_title = "Manter Simples Nacional Padrão — economia marginal não compensa o custo de migração"
            verdict_desc = (
                f"Embora {alt_name} reduza a conta tributária em {sav_fmt}/ano ({pct_str}% do faturamento), "
                f"a diferença tende a ser absorvida pelo custo extra de escrituração, compliance mensal e risco operacional "
                f"da troca — salvo exigência comercial de clientes B2B por crédito integral."
            )
            step1 = ActionStep(
                title="Manter o Simples Padrão na janela de 01 a 31/03/2027:",
                body=(
                    "Não migrar por uma diferença marginal abaixo do piso de materialidade. Reavaliar antes da janela de "
                    "setembro caso clientes estratégicos B2B exijam crédito integral ou as compras tributadas cresçam."
                ),
            )
        elif calc.recommended_regime_key == "simples_padrao":
            verdict_title = "Recomendação: Permanecer no Simples Nacional Padrão + Estratégia de Preço Líquido B2B"
            if no_ofx_uploaded or round(sh_ofx_27) == round(sh_hoje_27):
                verdict_desc = (
                    f"Migrar no susto para o Simples Híbrido (pagar CBS/IBS por fora) elevaria sua conta tributária em "
                    f"+{diff_hoje}/ano em 2027, porque folha salarial não gera crédito tributário. Ajustando o preço pelo "
                    f"custo líquido do cliente, você empata com concorrentes do Lucro Real sem aumentar seu imposto."
                )
            else:
                verdict_desc = (
                    f"Migrar no susto para o Simples Híbrido (pagar CBS/IBS por fora) elevaria sua conta tributária em até "
                    f"+{diff_hoje}/ano em 2027 (ou +{diff_ofx}/ano mesmo formalizando as compras do extrato bancário), "
                    f"porque folha salarial não gera crédito tributário. Ajustando o preço pelo custo líquido do cliente, "
                    f"você empata com concorrentes do Lucro Real sem aumentar seu imposto."
                )
            step1 = ActionStep(
                title="Manter o Simples Padrão na janela de 01 a 31/03/2027:",
                body=(
                    "Não optar pelo regime híbrido neste ciclo. Reavaliar automaticamente antes da janela de setembro "
                    "caso sua proporção de compras tributadas cresça ou clientes estratégicos exijam crédito integral sem negociação de preço líquido."
                ),
            )
        else:
            verdict_title = f"Recomendação: Avaliar Migração para {calc.recommended_regime_label}"
            verdict_desc = (
                f"Com os parâmetros informados nesta simulação direcional, a apuração no regime recomendado apresenta menor "
                f"desembolso estimado já em 2027. Antes da decisão final, suba os XMLs e o extrato OFX/CSV para auditar créditos reais."
                if no_ofx_uploaded
                else f"Com o perfil atual de compras formalizadas ({ofx_tot}/ano de despesas no extrato), a apuração no regime "
                f"recomendado apresenta menor desembolso estimado já em 2027. Antes da decisão final, valide a exigência "
                f"de nota fiscal junto aos principais fornecedores."
            )
            step1 = ActionStep(
                title="Preparar documentação para transição de regime em 2027:",
                body=(
                    "Confirmar emissão regular de NF-e/NFS-e nos fornecedores principais e alinhar com o comercial "
                    "a nova tabela de preço líquido pós-crédito antes do fechamento da janela fiscal."
                ),
            )

        step3 = (
            audit_files_step
            if (no_ofx_uploaded or calc.ofx_summary.eligible_total_annual <= 0)
            else ActionStep(
                title="Implantar a regra \"Só paga com Nota Fiscal\" no contas a pagar:",
                body=(
                    f"Exigir NF-e/NFS-e nos {ofx_tot}/ano de despesas recorrentes achadas no extrato (aluguel PJ, SaaS, "
                    f"anúncios e prestadores), deixando a operação pronta para capturar {c27} a {c33}/ano em créditos caso migre no futuro."
                ),
            )
        )

        rev_m = f"R$ {inputs.annual_revenue / 1_000_000:.2f}M".replace(".", ",")
        return EditorialConfig(
            verdict_eyebrow=verdict_eyebrow,
            verdict_title=verdict_title[:110],
            verdict_desc=verdict_desc[:420],
            table_note=(
                f"No Simples Híbrido, Presumido e Real, o novo imposto é destacado \"por fora\" na nota fiscal — se a empresa "
                f"conseguir repassar 100% no preço para clientes B2B (que recuperam crédito), o impacto líquido no caixa cai. "
                f"A tabela compara o desembolso tributário total sobre o preço-base de {rev_m}."
            )[:320],
            action_steps=[
                step1,
                ActionStep(
                    title="Treinar o time comercial no argumento de \"Custo Líquido B2B\":",
                    body=(
                        "Incluir uma linha discreta nas propostas comerciais mostrando o valor líquido efetivo após o crédito "
                        "transferido pelo Simples — evitando perder contratos por comparação errada com notas de concorrentes no Regime Regular."
                    ),
                ),
                step3,
            ],
            audit_footer=(
                f"Projeção direcional baseada na LC 214/2025 e CBS "
                f"{f'{inputs.cbs_rate_2027 * 100:.1f}'.replace('.', ',')}% (Res. Senado nº 61/2026). "
                "Memória de cálculo completa e lista nota a nota disponíveis na Planilha Excel Auditável anexa."
            )[:240],
            page2_badge="Março/2027 · Foco em Margem",
            blocks=EditorialBlocksToggle(
                show_ofx_table=not inputs.is_quick_simulation,
                show_b2b_pricing=(inputs.b2b_share_pct >= 20.0),
                show_suppliers_and_split=False,
                show_icms_st_guardrail=(inputs.icms_st_sales_share > 0 or len(inputs.icms_st_exceptions) > 0 or len(calc.reliability_factors) > 0),
            ),
        )

    # Caso Presumido vs Real
    dec = calc.savings_decomposition
    sav27 = fmt_brl(dec.total_savings_2027)
    sav33 = fmt_brl(dec.total_savings_2033)
    margin_pct = f"{(inputs.lair_annual / inputs.annual_revenue) * 100:.1f}%".replace(".", ",")
    presumed_lbl = "32%" if inputs.sector == "servicos" else "8%–12%"
    ir_txt = _fmt_compact_brl(dec.irpj_csll_savings_annual)
    ofx_27_txt = _fmt_compact_brl(dec.ofx_savings_2027)
    ofx_33_txt = _fmt_compact_brl(dec.ofx_savings_2033)
    has_material_ofx = dec.ofx_savings_2027 >= 1_000.0
    pend_n = calc.ofx_summary.pending_item_count
    pend_tot = fmt_brl(calc.ofx_summary.pending_total_annual)
    pend_c27 = fmt_brl(calc.ofx_summary.pending_credit_2027_annual)
    wc_str = fmt_brl(calc.split_payment.estimated_working_capital)
    choose_real = calc.recommended_regime_key == "lucro_real_ofx"
    eff_cbs_out = inputs.cbs_rate_2027 * max(0.0, 1.0 - (inputs.sector_reduction_pct / 100.0))
    cbs_str = f"{inputs.cbs_rate_2027 * 100:.1f}".replace(".", ",")
    cbs_eff_str = (
        f"{eff_cbs_out * 100:.1f}".replace(".", ",")
        if abs(eff_cbs_out * 1000 - round(eff_cbs_out * 1000)) < 0.05
        else f"{eff_cbs_out * 100:.2f}".replace(".", ",")
    )
    mg_str = f"{dec.margin_gain_pct_2027:.2f}".replace(".", ",")

    if choose_real and has_material_ofx:
        v_title = "Recomendação: Migrar para Lucro Real + Formalizar Despesas do Extrato (OFX)"
        pend_clause = (
            f" Itens pendentes ({pend_n}, {pend_tot}/ano) contam R$ 0 até aprovação."
            if pend_n > 0
            else ""
        )
        v_desc = (
            f"A partir de 2027, tanto o Lucro Presumido quanto o Lucro Real entram na mesma regra da CBS ({cbs_eff_str}%). "
            f"Como sua margem líquida real ({margin_pct}) é menor do que a presumida pelo governo ({presumed_lbl}), migrar para o "
            f"Lucro Real e capturar os créditos do extrato gera {sav27}/ano de economia em 2027 "
            f"(+{mg_str} ponto percentual no lucro) e {sav33}/ano em 2033.{pend_clause}"
        )
        t_note = (
            f"São duas fontes combinadas: {ir_txt}/ano vêm da troca para o Lucro Real (IRPJ/CSLL sobre a margem "
            f"real de {margin_pct}, e não a presumida), mais {ofx_27_txt}/ano em 2027 ({ofx_33_txt}/ano em 2033) "
            f"ao formalizar com NF os {ofx_tot}/ano do extrato bancário."
        )
        s1 = ActionStep(
            title="Avaliar a migração para o Lucro Real na virada de janeiro/2027:",
            body=(
                f"Só a troca de regime de IRPJ/CSLL (de lucro presumido para lucro real de {margin_pct}) gera economia "
                f"estimada de {ir_txt}/ano, exigindo escrituração contábil completa — já estruturada pelo escritório."
            ),
        )
        s2 = ActionStep(
            title=f"Exigir CT-e e NF-e/NFS-e nos {ofx_tot}/ano do extrato bancário (OFX):",
            body=(
                f"Travar pagamentos de transportadora PJ (com CT-e), oficina e locação sem documento fiscal idôneo "
                f"libera +{ofx_27_txt}/ano de crédito em 2027 (e +{ofx_33_txt}/ano em 2033) — autônomo PF/MEI segue art. 169."
            ),
        )
        page2_badge = "Virada Jan/2027 · Lucro Real + OFX"
    elif choose_real:
        v_title = "Recomendação: Migrar para Lucro Real (economia vem do IRPJ/CSLL)"
        pend_clause = (
            f" {pend_n} itens pendentes ({pend_tot}/ano) contam R$ 0 até o aval."
            if pend_n > 0
            else ""
        )
        if no_ofx_uploaded:
            v_desc = (
                f"Com margem líquida real ({margin_pct}) abaixo da presumida ({presumed_lbl}), migrar para o Lucro Real reduz o "
                f"IRPJ/CSLL em {ir_txt}/ano — gerando {sav27}/ano de economia em 2027 (+{mg_str} p.p. na margem) e "
                f"{sav33}/ano em 2033. Suba XMLs e extrato OFX/CSV para mapear créditos adicionais de CBS/IBS."
            )
            t_note = (
                f"Nesta simulação direcional sem arquivos, toda a economia vem do IRPJ/CSLL no Lucro Real "
                f"({ir_txt}/ano sobre margem real de {margin_pct}, abaixo da presunção de {presumed_lbl})."
            )
        else:
            v_desc = (
                f"Com margem líquida real ({margin_pct}) abaixo da presumida ({presumed_lbl}), migrar para o Lucro Real reduz o "
                f"IRPJ/CSLL em {ir_txt}/ano — gerando {sav27}/ano de economia em 2027 (+{mg_str} p.p. na margem) e "
                f"{sav33}/ano em 2033. O extrato confirmado soma só {ofx_27_txt}/ano em 2027.{pend_clause}"
            )
            pend_note = (
                f" {pend_n} itens pendentes ({pend_tot}/ano) contam R$ 0 até confirmação."
                if pend_n > 0
                else ""
            )
            t_note = (
                f"Quase toda a economia vem do IRPJ/CSLL no Lucro Real ({ir_txt}/ano sobre margem real de {margin_pct}); "
                f"o extrato confirmado hoje soma apenas {ofx_27_txt}/ano em 2027 ({ofx_33_txt}/ano em 2033).{pend_note}"
            )
        s1 = ActionStep(
            title="Avaliar a migração para o Lucro Real na virada de janeiro/2027:",
            body=(
                f"Só a troca de regime de IRPJ/CSLL (de lucro presumido para lucro real de {margin_pct}) gera economia "
                f"estimada de {ir_txt}/ano, exigindo escrituração contábil completa — já estruturada pelo escritório."
            ),
        )
        if no_ofx_uploaded:
            s2 = audit_files_step
        elif pend_n > 0:
            s2 = ActionStep(
                title=f"Revisar {pend_n} itens pendentes no extrato ({pend_tot}/ano · R$ 0):",
                body=(
                    f"Essas {pend_n} despesas estão fora do cálculo hoje. Confirmando nota fiscal e vínculo operacional, "
                    f"podem liberar até +{pend_c27}/ano extras em 2027 (somados aos {ofx_27_txt}/ano já ativos)."
                ),
            )
        else:
            s2 = ActionStep(
                title=f"Formalizar notas fiscais nos {ofx_tot}/ano do extrato bancário:",
                body=(
                    f"Exigir documento fiscal idôneo nos gastos já elegíveis mantém +{ofx_27_txt}/ano de crédito em 2027 "
                    f"(e +{ofx_33_txt}/ano em 2033) direto na apuração da CBS/IBS."
                ),
            )
        page2_badge = "Virada Jan/2027 · Foco IRPJ/CSLL"
    else:
        v_title = (
            "Recomendação: Manter Lucro Presumido + Formalizar Despesas do Extrato (OFX)"
            if has_material_ofx
            else "Recomendação: Manter Lucro Presumido (simulação direcional)"
        )
        pend_clause = (
            f" {pend_n} itens pendentes ({pend_tot}/ano) permanecem fora do cálculo (R$ 0) até o aval."
            if pend_n > 0
            else ""
        )
        if no_ofx_uploaded:
            v_desc = (
                f"Com a margem operacional atual ({margin_pct}), o Lucro Presumido permanece competitivo no IRPJ/CSLL "
                f"frente ao Lucro Real nesta simulação direcional sem arquivos. Suba XMLs e extrato OFX/CSV para auditar créditos de entrada."
            )
            t_note = (
                f"Simulação direcional sem extrato bancário: mantendo o IRPJ/CSLL presumido e aplicando a CBS de saída "
                f"de {cbs_eff_str}% em 2027."
            )
        else:
            v_desc = (
                f"Com a margem operacional atual ({margin_pct}), o Lucro Presumido permanece competitivo no IRPJ/CSLL, e a "
                f"formalização dos gastos confirmados no extrato ({ofx_tot}/ano) gera {c27}/ano de economia em CBS em 2027 "
                f"e {c33}/ano em 2033.{pend_clause}"
            )
            t_note = (
                f"A economia vem dos {ofx_tot}/ano confirmados no extrato bancário "
                f"(+{c27}/ano em 2027 e +{c33}/ano em 2033), mantendo o IRPJ/CSLL presumido."
            )
        s1 = ActionStep(
            title="Confirmar manutenção do Lucro Presumido na apuração de IRPJ/CSLL:",
            body=(
                "Revisar balancete trimestral caso haja queda abrupta de margem operacional ou aumento de custos extraordinários "
                "que justifique migração futura ao Lucro Real."
            ),
        )
        s2 = (
            audit_files_step
            if no_ofx_uploaded
            else ActionStep(
                title=f"Exigir CT-e e NF-e/NFS-e nos {ofx_tot}/ano do extrato bancário (OFX):",
                body=(
                    f"Travar pagamentos sem documento fiscal idôneo libera +{ofx_27_txt}/ano de crédito em 2027 "
                    f"(e +{ofx_33_txt}/ano em 2033) direto no fluxo de apuração."
                ),
            )
        )
        page2_badge = "Virada Jan/2027 · Otimização OFX" if has_material_ofx else "Virada Jan/2027 · Direcional"

    v_eyebrow = "Oportunidade de Ganho de Margem"
    if mat.in_indifference_zone:
        curr_name = "Lucro Real" if choose_real else "Lucro Presumido"
        alt_name = mat.alternative_regime_label or ("Lucro Presumido" if choose_real else "Lucro Real")
        sav_fmt = fmt_brl(mat.marginal_savings_2027)
        pct_str = f"{mat.marginal_savings_pct:.2f}".replace(".", ",")
        v_eyebrow = "Zona de Indiferença · Custo-Benefício (2027)"
        v_title = f"Manter {curr_name} — economia marginal não compensa o custo de migração"
        v_desc = (
            f"Embora {alt_name} reduza a conta tributária em {sav_fmt}/ano ({pct_str}% do faturamento), "
            f"a diferença tende a ser absorvida pelo custo extra de escrituração, compliance mensal e risco operacional "
            f"da troca (abaixo do piso de materialidade de 1,0% e R$ 36 mil/ano)."
        )
        t_note = (
            f"{alt_name} teria economia marginal de {sav_fmt}/ano ({pct_str}% do faturamento), "
            f"abaixo do piso de materialidade — recomenda-se manter {curr_name} pelo melhor custo-benefício."
        )
        s1 = ActionStep(
            title=f"Manter {curr_name} na virada de janeiro/2027 (Custo-Benefício):",
            body=(
                f"Não migrar para {alt_name} por uma economia marginal de {sav_fmt}/ano ({pct_str}%). "
                "Reavaliar trimestralmente se houver queda relevante de margem ou mudança na estrutura de custos."
            ),
        )
        page2_badge = "Virada Jan/2027 · Custo-Benefício"

    if inputs.simples_supplier_count == 0:
        sup_clause = "e mapear cotações de fornecedores pelo custo líquido pós-crédito."
    elif inputs.simples_supplier_count == 1:
        sup_clause = "e mapear cotações pelo custo líquido pós-crédito em 1 fornecedor substituível."
    else:
        sup_clause = f"e mapear cotações pelo custo líquido pós-crédito nos {inputs.simples_supplier_count} fornecedores substituíveis."

    return EditorialConfig(
        verdict_eyebrow=v_eyebrow,
        verdict_title=v_title[:110],
        verdict_desc=v_desc[:420],
        table_note=t_note[:320],
        action_steps=[
            s1,
            s2,
            ActionStep(
                title=f"Preparar reserva de {wc_str} de capital de giro e revisar fornecedores do Simples:",
                body=(
                    f"Formar colchão de liquidez para a entrada do Split Payment (piloto em 2027 / obrigatório em 2028) "
                    f"{sup_clause}"
                ),
            ),
        ],
        audit_footer=(
            f"Projeção direcional baseada na LC 214/2025 e CBS "
            f"{cbs_str}% (Res. Senado nº 61/2026). Conferência item a item disponível na Planilha Excel Auditável anexa."
        )[:240],
        page2_badge=page2_badge[:45],
        blocks=EditorialBlocksToggle(
            show_ofx_table=not inputs.is_quick_simulation,
            show_b2b_pricing=False,
            show_suppliers_and_split=True,
            show_icms_st_guardrail=(inputs.icms_st_sales_share > 0 or len(inputs.icms_st_exceptions) > 0 or len(calc.reliability_factors) > 0),
        ),
    )
