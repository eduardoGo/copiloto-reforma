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
    assert sh_ofx.year_2027.amount == 346_552.0
    assert sh_ofx.year_2029.amount == 359_338.0
    assert sh_ofx.year_2033.amount == 474_415.0

    # Lucro Presumido e Lucro Real em 2027/2033
    lp = _row_by_key(state, "lucro_presumido")
    assert lp.year_2026.amount == 487_668.0
    assert lp.year_2027.amount == 555_528.0
    assert lp.year_2033.amount == 675_408.0

    lr = _row_by_key(state, "lucro_real")
    assert lr.year_2027.amount == 511_328.0
    assert lr.year_2033.amount == 631_208.0

    # OFX e Cola B2B
    assert calc.ofx_summary.eligible_total_annual == 240_000.0
    assert calc.ofx_summary.credit_2027_annual == 25_200.0
    assert calc.ofx_summary.credit_2033_annual == 64_800.0
    assert calc.kpis[0].value_formatted == "R$ 94.192 a R$ 119.392"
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

    lp_ofx = _row_by_key(state, "lucro_presumido_ofx")
    assert lp_ofx.year_2027.amount == 1_146_168.0
    assert lp_ofx.year_2033.amount == 996_000.0

    lr_hoje = _row_by_key(state, "lucro_real_hoje")
    assert lr_hoje.year_2027.amount == 1_096_728.0
    assert lr_hoje.year_2033.amount == 1_025_760.0

    lr_ofx = _row_by_key(state, "lucro_real_ofx")
    assert lr_ofx.year_2027.amount == 1_046_328.0
    assert lr_ofx.year_2033.amount == 896_160.0

    simples = _row_by_key(state, "simples_nacional")
    assert simples.is_ineligible is True

    assert calc.savings_decomposition.irpj_csll_savings_annual == 99_840.0
    assert calc.savings_decomposition.total_savings_2027 == 150_240.0
    assert calc.savings_decomposition.total_savings_2033 == 229_440.0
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
    assert calc.ofx_summary.credit_2027_annual == 29_610.0
    assert "Gastos pessoais" not in calc.discarded_summary

