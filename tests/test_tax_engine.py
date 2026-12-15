"""Testes unitários do motor tributário determinístico (Casos 1, 2 e regras de transição)."""

from __future__ import annotations

import copy

from app.engine.demos import build_demo_caso1, build_demo_caso2
from app.engine.tax_engine import calculate_dossier


def _row_by_key(state, key: str):
    return next(r for r in state.calculated.regime_rows if r.regime_key == key)


def test_caso1_valores_exatos_prototipo():
    state = build_demo_caso1()
    calc = state.calculated

    assert calc.layout_variant == "simples_b2b"
    assert calc.simples_eligible is True
    assert calc.simples_anexo == "III"
    assert calc.fator_r == 0.32
    assert calc.reliability_score_pct == 96
    assert calc.recommended_regime_key == "simples_padrao"

    # Simples Padrão
    sp = _row_by_key(state, "simples_padrao")
    assert sp.year_2026.amount == 252_360.0
    assert sp.year_2027.amount == 252_360.0
    assert sp.year_2033.amount == 252_360.0
    assert sp.year_2027.effective_pct == 14.02

    # Simples Híbrido (Hoje e OFX)
    sh_hoje = _row_by_key(state, "simples_hibrido_hoje")
    assert sh_hoje.year_2027.amount == 371_752.0
    assert sh_hoje.year_2029.amount == 388_498.0
    assert sh_hoje.year_2033.amount == 539_215.0

    sh_ofx = _row_by_key(state, "simples_hibrido_ofx")
    # Aluguel R$ 84k tem redutor de 70% na LC 214/2025 (~3,15% em 2027 / ~8,1% em 2033)
    assert sh_ofx.year_2027.amount == 352_726.0
    assert sh_ofx.year_2029.amount == 366_482.0
    assert sh_ofx.year_2033.amount == 490_291.0

    # Lucro Presumido e Lucro Real em 2027/2033
    lp = _row_by_key(state, "lucro_presumido")
    assert lp.year_2026.amount == 487_668.0
    assert lp.year_2027.amount == 561_702.0
    assert lp.year_2033.amount == 691_284.0

    lr = _row_by_key(state, "lucro_real")
    assert lr.year_2027.amount == 517_502.0
    assert lr.year_2033.amount == 647_084.0

    # OFX e Cola B2B
    assert calc.ofx_summary.eligible_total_annual == 240_000.0
    assert calc.ofx_summary.credit_2027_annual == 19_026.0
    assert calc.ofx_summary.credit_2033_annual == 48_924.0
    assert calc.kpis[0].value_formatted == "R$ 100.366 a R$ 119.392"
    assert calc.b2b_pricing.simples_invoice_value == 10_220.0
    assert calc.b2b_pricing.simples_client_credit == 224.0
    assert calc.b2b_pricing.simples_net_cost == 9_996.0


def test_caso2_valores_exatos_prototipo():
    state = build_demo_caso2()
    calc = state.calculated

    assert calc.layout_variant == "presumido_real"
    assert calc.simples_eligible is False
    assert calc.reliability_score_pct == 89
    assert calc.recommended_regime_key == "lucro_real_ofx"

    lp_hoje = _row_by_key(state, "lucro_presumido_hoje")
    assert lp_hoje.year_2026.amount == 1_217_280.0
    assert lp_hoje.year_2027.amount == 1_196_568.0
    assert lp_hoje.year_2033.amount == 1_125_600.0

    # Locação pátio R$ 96k tem redutor de 70% na LC 214/2025 (~3,15% em 2027 / ~8,1% em 2033)
    lp_ofx = _row_by_key(state, "lucro_presumido_ofx")
    assert lp_ofx.year_2027.amount == 1_153_224.0
    assert lp_ofx.year_2033.amount == 1_014_144.0

    lr_hoje = _row_by_key(state, "lucro_real_hoje")
    assert lr_hoje.year_2027.amount == 1_096_728.0
    assert lr_hoje.year_2033.amount == 1_025_760.0

    lr_ofx = _row_by_key(state, "lucro_real_ofx")
    assert lr_ofx.year_2027.amount == 1_053_384.0
    assert lr_ofx.year_2033.amount == 914_304.0

    simples = _row_by_key(state, "simples_nacional")
    assert simples.is_ineligible is True

    assert calc.savings_decomposition.irpj_csll_savings_annual == 99_840.0
    assert calc.savings_decomposition.total_savings_2027 == 143_184.0
    assert calc.savings_decomposition.total_savings_2033 == 211_296.0
    assert calc.suppliers_summary.renegotiation_potential_2027 == 77_688.0
    assert calc.split_payment.estimated_working_capital == 85_000.0


def test_fator_r_abaixo_28_muda_para_anexo_v():
    base = build_demo_caso1()
    inputs_low_payroll = copy.deepcopy(base.inputs)
    inputs_low_payroll.annual_payroll = 360_000.0  # 20% < 28%
    calc = calculate_dossier(inputs_low_payroll)

    assert calc.fator_r == 0.20
    assert calc.simples_anexo == "V"
    sp = next(r for r in calc.regime_rows if r.regime_key == "simples_padrao")
    # Anexo V Faixa 4 (1,8M): 20,5% * 1,8M - 17.100 = 351.900
    assert sp.year_2027.amount == 351_900.0


def test_desativar_item_ofx_recalcula_creditos():
    base = build_demo_caso2()
    inputs_mod = copy.deepcopy(base.inputs)
    # Desativa locação (R$ 96.000)
    for item in inputs_mod.ofx_items:
        if item.category == "aluguel_pj":
            item.active = False

    calc = calculate_dossier(inputs_mod)
    assert calc.ofx_summary.eligible_total_annual == 384_000.0
    assert calc.ofx_summary.credit_2027_annual == 40_320.0
    lr_ofx = next(r for r in calc.regime_rows if r.regime_key == "lucro_real_ofx")
    assert lr_ofx.year_2027.amount == 1_056_408.0


def test_ativar_item_descartado_entra_no_calculo():
    base = build_demo_caso1()
    inputs_mod = copy.deepcopy(base.inputs)
    for item in inputs_mod.ofx_items:
        if item.id == "c1_desc_pessoal":  # R$ 42.000 descartado por padrão
            item.active = True

    calc = calculate_dossier(inputs_mod)
    assert calc.ofx_summary.eligible_total_annual == 282_000.0
    assert calc.ofx_summary.credit_2027_annual == 23_436.0
    assert "Gastos pessoais" not in calc.discarded_summary


def test_reducao_setorial_60_e_30_reduz_cbs_saida():
    base = build_demo_caso1()
    calc_padrao = calculate_dossier(base.inputs)

    inp_60 = copy.deepcopy(base.inputs)
    inp_60.sector_reduction_pct = 60
    calc_60 = calculate_dossier(inp_60)

    inp_30 = copy.deepcopy(base.inputs)
    inp_30.sector_reduction_pct = 30
    calc_30 = calculate_dossier(inp_30)

    lp_padrao = next(r for r in calc_padrao.regime_rows if r.regime_key == "lucro_presumido").year_2027.amount
    lp_30 = next(r for r in calc_30.regime_rows if r.regime_key == "lucro_presumido").year_2027.amount
    lp_60 = next(r for r in calc_60.regime_rows if r.regime_key == "lucro_presumido").year_2027.amount

    assert lp_60 < lp_30 < lp_padrao
    assert calc_60.b2b_pricing.competitor_cbs_value < calc_30.b2b_pricing.competitor_cbs_value < calc_padrao.b2b_pricing.competitor_cbs_value


def test_zona_amarela_presumido_para_real_mantem_presumido():
    import io
    from openpyxl import load_workbook
    from app.engine.tax_engine import generate_default_editorial
    from app.exporters.excel_exporter import export_dossier_excel
    from app.exporters.html_renderer import render_dossier_html
    from app.models.dossie_state import DossieInputs, DossieState, OfficeBranding

    # Comércio R$ 6M/ano, LAIR R$ 480k -> economia IRPJ/CSLL = R$ 21.600/ano (0,36% < 1,0% e < R$ 36k)
    inputs = DossieInputs(
        client_name="Comércio Marginal Ltda.",
        cnpj="11.222.333/0001-81",
        sector="comercio",
        uf="SP",
        current_regime="lucro_presumido",
        annual_revenue=6_000_000.0,
        annual_payroll=600_000.0,
        cmv_total=3_600_000.0,
        icms_net_annual=300_000.0,
        lair_annual=480_000.0,
    )
    calc = calculate_dossier(inputs)
    ed = generate_default_editorial(inputs, calc)

    assert calc.materiality.in_indifference_zone is True
    assert calc.recommended_regime_key == "lucro_presumido_ofx"
    assert calc.materiality.alternative_regime_key == "lucro_real_ofx"
    assert calc.materiality.marginal_savings_2027 == 21_600.0
    assert calc.materiality.marginal_savings_pct == 0.36
    assert "Manter Lucro Presumido" in ed.verdict_title
    assert "economia marginal não compensa o custo de migração" in ed.verdict_title
    assert "R$ 21.600/ano" in ed.verdict_desc

    lp_row = next(r for r in calc.regime_rows if r.regime_key == "lucro_presumido_ofx")
    lr_row = next(r for r in calc.regime_rows if r.regime_key == "lucro_real_ofx")
    assert lp_row.is_recommended is True
    assert lp_row.recommended_pill == "RECOMENDADO (Custo-Benefício)"
    assert lr_row.is_recommended is False
    assert lr_row.materiality_note == "Economia abaixo do piso de materialidade"

    state = DossieState(
        case_template="presumido_real",
        branding=OfficeBranding(),
        inputs=inputs,
        calculated=calc,
        editorial=ed,
    )
    html = render_dossier_html(state)
    assert "verdict-card indifference" in html
    assert "RECOMENDADO (Custo-Benefício)" in html
    assert "Economia abaixo do piso de materialidade" in html

    wb = load_workbook(io.BytesIO(export_dossier_excel(state)))
    ws = wb["Memoria_Calculo"]
    excel_rows = list(ws.iter_rows(min_row=2, values_only=True))
    lp_excel = next(r for r in excel_rows if "Lucro Presumido" in str(r[0]) and r[5] != "Não")
    lr_excel = next(r for r in excel_rows if "Lucro Real" in str(r[0]) and "Economia abaixo" in str(r[6]))
    assert lp_excel[5] == "Sim (Custo-Benefício)"
    assert lr_excel[6] == "Economia abaixo do piso de materialidade"


def test_zona_amarela_simples_padrao_para_hibrido_cita_b2b():
    from app.engine.tax_engine import generate_default_editorial
    from app.models.dossie_state import DossieInputs

    # Comércio Simples R$ 1,5M/ano (Anexo I) com compras altas (R$ 1,35M) e ICMS regular -> Híbrido economiza ~R$ 5,6k/ano (< R$ 18k)
    inputs = DossieInputs(
        client_name="Varejo Pequeno Ltda.",
        cnpj="22.333.444/0001-01",
        sector="comercio",
        uf="SP",
        current_regime="simples_padrao",
        annual_revenue=1_500_000.0,
        annual_payroll=180_000.0,
        cmv_total=1_350_000.0,
        icms_net_annual=90_000.0,
        lair_annual=120_000.0,
    )
    calc = calculate_dossier(inputs)
    ed = generate_default_editorial(inputs, calc)

    assert calc.materiality.in_indifference_zone is True
    assert calc.recommended_regime_key == "simples_padrao"
    assert calc.materiality.alternative_regime_key == "simples_hibrido_ofx"
    assert calc.materiality.min_brl_required == 18_000.0
    assert "Manter Simples Nacional Padrão" in ed.verdict_title
    assert "salvo exigência comercial de clientes B2B por crédito integral" in ed.verdict_desc


def test_casos_1_e_2_nao_entram_na_zona_amarela():
    c1 = build_demo_caso1()
    c2 = build_demo_caso2()
    assert c1.calculated.materiality.in_indifference_zone is False
    assert c1.calculated.recommended_regime_key == "simples_padrao"
    assert c2.calculated.materiality.in_indifference_zone is False
    assert c2.calculated.recommended_regime_key == "lucro_real_ofx"


def test_modo_rapido_clinica_simples_redutor_60():
    from app.engine.tax_engine import generate_default_editorial
    from app.exporters.html_renderer import render_dossier_html
    from app.models.dossie_state import DossieInputs, DossieState, OfficeBranding

    inputs = DossieInputs(
        client_name="Clínica Exemplo Ltda. (Dados Fictícios)",
        cnpj="11.222.333/0001-81",
        sector="servicos",
        uf="SP",
        current_regime="simples_padrao",
        annual_revenue=1_800_000.0,
        annual_payroll=560_000.0,
        lair_annual=540_000.0,
        sector_reduction_pct=60,
        is_quick_simulation=True,
        data_base_label="Simulação direcional (sem arquivos)",
    )
    calc = calculate_dossier(inputs)
    ed = generate_default_editorial(inputs, calc)

    # P0.1: alíquota efetiva com redutor -60% (4,2% -> 10,8%)
    sh_row = next(r for r in calc.regime_rows if r.regime_key == "simples_hibrido_hoje")
    assert sh_row.credit_to_b2b_label == "Integral (4,2% → 10,8%)"

    # P0.3: sem faixas repetidas e sem R$ 0/ano quando não há OFX
    assert " a " not in calc.kpis[0].value_formatted
    assert calc.kpis[1].value_formatted == "Extrato não enviado"
    assert "Suba o OFX/CSV na Etapa 1" in calc.kpis[1].subtext
    assert "mesmo formalizando as compras do extrato bancário" not in ed.verdict_desc
    assert ed.action_steps[2].title == "Auditar XMLs de compras e extrato bancário (OFX):"
    assert "R$ 0/ano" not in ed.action_steps[2].body

    state = DossieState(
        case_template="simples_b2b",
        branding=OfficeBranding(),
        inputs=inputs,
        calculated=calc,
        editorial=ed,
    )
    html = render_dossier_html(state)
    # P0.1 & P0.2 no HTML
    assert "Simulação direcional · Sem arquivos (0 XML / 0 OFX)" in html
    assert "Cobertura Automática dos Arquivos: 96%" not in html
    assert "+ CBS 4,2% destacada por fora (c/ redutor -60%)" in html
    assert "+ CBS 10,5% destacada por fora" not in html
    assert "2027 (CBS 4,2%)" in html
    assert "2033 (IVA 10,8%)" in html


def test_modo_rapido_clinica_presumido_redutor_60():
    from app.engine.tax_engine import generate_default_editorial
    from app.exporters.html_renderer import render_dossier_html
    from app.models.dossie_state import DossieInputs, DossieState, OfficeBranding

    inputs = DossieInputs(
        client_name="Clínica Exemplo Presumido Ltda.",
        cnpj="33.444.555/0001-99",
        sector="servicos",
        uf="SP",
        current_regime="lucro_presumido",
        annual_revenue=2_400_000.0,
        annual_payroll=600_000.0,
        lair_annual=600_000.0,
        sector_reduction_pct=60,
        is_quick_simulation=True,
        data_base_label="Simulação direcional (sem arquivos)",
    )
    calc = calculate_dossier(inputs)
    ed = generate_default_editorial(inputs, calc)

    # P0.5: CBS efetiva 4,2% (2.4M * 0.042 = 100.800), presunção 32% para serviços, sem R$ 0/ano
    lp_row = next(r for r in calc.regime_rows if r.regime_key == "lucro_presumido_hoje")
    lr_row = next(r for r in calc.regime_rows if r.regime_key == "lucro_real_hoje")
    assert lp_row.year_2027.amount is not None and lr_row.year_2027.amount is not None
    # LAIR 600k < 32% de 2,4M (768k), então Lucro Real economiza em IRPJ/CSLL
    assert lr_row.year_2027.amount < lp_row.year_2027.amount
    assert "8%–12%" not in ed.verdict_desc
    assert "32%" in ed.verdict_desc
    assert "R$ 0" not in ed.action_steps[1].body
    assert ed.action_steps[1].title == "Auditar XMLs de compras e extrato bancário (OFX):"

    state = DossieState(
        case_template="presumido_real",
        branding=OfficeBranding(),
        inputs=inputs,
        calculated=calc,
        editorial=ed,
    )
    html = render_dossier_html(state)
    assert "Simulação direcional · Sem arquivos (0 XML / 0 OFX)" in html
    assert "Cobertura Automática dos Arquivos: 96%" not in html
    assert "2027 (CBS 4,2%)" in html
    assert "2033 (IVA Pleno 10,8%)" in html
    assert "2027 (CBS 10,5%)" not in html
    assert "Fornecedores no Simples Padrão (A auditar nos XMLs)" in html


def test_pluralizacao_fornecedor_singular():
    from app.engine.tax_engine import generate_default_editorial
    from app.models.dossie_state import DossieInputs

    inputs = DossieInputs(
        client_name="Comércio Singular Ltda.",
        cnpj="44.555.666/0001-11",
        sector="comercio",
        uf="SP",
        current_regime="lucro_presumido",
        annual_revenue=6_000_000.0,
        cmv_total=3_600_000.0,
        cmv_simples_share=0.20,
        simples_supplier_count=1,
        icms_net_annual=300_000.0,
        lair_annual=300_000.0,
    )
    calc = calculate_dossier(inputs)
    ed = generate_default_editorial(inputs, calc)
    step3 = ed.action_steps[2].body
    assert "em 1 fornecedor substituível" in step3
    assert "nos 1 fornecedor" not in step3


