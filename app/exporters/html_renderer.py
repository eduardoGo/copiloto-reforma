"""Renderizador HTML/CSS/SVG autocontido (2 páginas A4 white-label) a partir do dossie_state."""

from __future__ import annotations

import html
import math

from app.engine.tax_engine import fmt_brl
from app.models.dossie_state import DossieState, RegimeYearValue


def _e(value: object) -> str:
    return html.escape(str(value or ""), quote=True)


def _fmt_k(val: float) -> str:
    k = val / 1000.0
    if k >= 1000:
        return f"R$ {int(round(k)):,}".replace(",", ".") + "k"
    return f"{int(round(k))}k"


def _fmt_rate_pct(rate: float) -> str:
    pct = round(rate * 100.0, 2)
    if abs(pct - round(pct)) < 1e-6:
        return f"{int(round(pct))}%"
    txt = f"{pct:.2f}".rstrip("0").rstrip(".")
    return txt.replace(".", ",") + "%"


def _fmt_year_cell(yv: RegimeYearValue, is_rec: bool, revenue: float) -> str:
    if yv.amount is None:
        return '<td class="num">—</td>'
    pct = yv.sublabel or (f"{yv.effective_pct:.2f}%".replace(".", ",") if yv.effective_pct is not None else "")
    return f'<td class="num">{fmt_brl(yv.amount)}<span class="pct">{_e(pct)}</span></td>'


def _render_chart_simples(state: DossieState) -> str:
    rows = state.calculated.regime_rows
    values = []
    for r in rows:
        if r.year_2027.amount:
            values.append(r.year_2027.amount)
        if r.year_2033.amount:
            values.append(r.year_2033.amount)
    max_val = max(values) if values else 700_000.0
    top_tick = max(100_000.0, math.ceil((max_val * 1.12) / 100_000.0) * 100_000.0)

    baseline_y = 132.0
    chart_h = 114.0
    scale = chart_h / top_tick

    ticks_svg = []
    for frac in (0.0, 0.333, 0.666, 1.0):
        tick_val = top_tick * frac
        y = baseline_y - tick_val * scale
        dash = "" if frac == 0 else 'stroke-dasharray="3,3"'
        stroke = "#CBD5E1" if frac == 0 else "#E2E8F0"
        label = "0" if frac == 0 else f"{int(round(tick_val / 1000.0))}k"
        ticks_svg.append(f'<line x1="46" y1="{y:.1f}" x2="668" y2="{y:.1f}" stroke="{stroke}" {dash} stroke-width="1" />')
        ticks_svg.append(f'<text x="40" y="{y + 3:.1f}" text-anchor="end" font-size="9" fill="#64748B">{label}</text>')

    bars_svg = []
    start_x = 64
    step_x = 126
    accent = _e(state.branding.accent_color)
    primary = _e(state.branding.primary_color)

    for idx, row in enumerate(rows[:5]):
        x1 = start_x + idx * step_x
        x2 = x1 + 38
        cx = x1 + 36
        v27 = row.year_2027.amount or 0.0
        v33 = row.year_2033.amount or 0.0
        h27 = max(4.0, v27 * scale)
        h33 = max(4.0, v33 * scale)
        y27 = baseline_y - h27
        y33 = baseline_y - h33

        lbl = _e(row.chart_label or row.label[:16])
        sub = _e(row.chart_sublabel or "")
        lbl_fill = accent if row.is_recommended else "#334155"
        sub_fill = accent if row.is_recommended else "#64748B"
        fw = "700" if row.is_recommended else "600"

        bars_svg.append(
            f'<rect x="{x1}" y="{y27:.1f}" width="34" height="{h27:.1f}" rx="3" fill="{accent}" />'
            f'<text x="{x1 + 17}" y="{y27 - 4:.1f}" text-anchor="middle" font-size="9" font-weight="700" fill="{accent}">{int(round(v27/1000))}k</text>'
            f'<rect x="{x2}" y="{y33:.1f}" width="34" height="{h33:.1f}" rx="3" fill="{primary}" />'
            f'<text x="{x2 + 17}" y="{y33 - 4:.1f}" text-anchor="middle" font-size="9" font-weight="700" fill="{primary}">{int(round(v33/1000))}k</text>'
            f'<text x="{cx}" y="145" text-anchor="middle" font-size="9.5" font-weight="{fw}" fill="{lbl_fill}">{lbl}</text>'
            f'<text x="{cx}" y="156" text-anchor="middle" font-size="8.5" fill="{sub_fill}">{sub}</text>'
        )

    output_factor = 1.0 - (state.inputs.sector_reduction_pct / 100.0)
    cbs_pct = _fmt_rate_pct(state.inputs.cbs_rate_2027 * output_factor)
    iva_pct = _fmt_rate_pct(state.inputs.iva_rate_2033 * output_factor)
    return f"""
        <div class="chart-box">
          <div class="chart-header">
            <div class="chart-title">Carga Tributária Anual Estimada: 2027 vs. 2033 (em R$ mil/ano)</div>
            <div class="chart-legend">
              <span><i class="legend-dot" style="background: {accent};"></i>2027 (CBS {cbs_pct})</span>
              <span><i class="legend-dot" style="background: {primary};"></i>2033 (IVA Pleno {iva_pct})</span>
            </div>
          </div>
          <svg viewBox="0 0 680 162" width="100%" height="150" role="img" aria-label="Gráfico comparativo dos regimes">
            {''.join(ticks_svg)}
            {''.join(bars_svg)}
          </svg>
        </div>
    """


def _render_chart_presumido(state: DossieState) -> str:
    rows = {r.regime_key: r for r in state.calculated.regime_rows}
    lp_hoje = rows.get("lucro_presumido_hoje")
    lr_hoje = rows.get("lucro_real_hoje")
    lr_ofx = rows.get("lucro_real_ofx")
    lp_ofx = rows.get("lucro_presumido_ofx")

    rec_is_real = state.calculated.recommended_regime_key == "lucro_real_ofx"
    best_row = lr_ofx if rec_is_real else lp_ofx

    vals_27 = [
        (lp_hoje.year_2027.amount if lp_hoje else 0.0) or 0.0,
        (lr_hoje.year_2027.amount if lr_hoje else 0.0) or 0.0,
        (best_row.year_2027.amount if best_row else 0.0) or 0.0,
    ]
    vals_33 = [
        (lp_hoje.year_2033.amount if lp_hoje else 0.0) or 0.0,
        (lr_hoje.year_2033.amount if lr_hoje else 0.0) or 0.0,
        (best_row.year_2033.amount if best_row else 0.0) or 0.0,
    ]

    max_val = max(vals_27 + vals_33 + [100_000.0])
    top_tick = max(200_000.0, math.ceil((max_val * 1.12) / 100_000.0) * 100_000.0)
    baseline_y = 132.0
    chart_h = 114.0
    scale = chart_h / top_tick

    ticks_svg = []
    for frac in (0.0, 0.333, 0.666, 1.0):
        tick_val = top_tick * frac
        y = baseline_y - tick_val * scale
        dash = "" if frac == 0 else 'stroke-dasharray="3,3"'
        stroke = "#CBD5E1" if frac == 0 else "#E2E8F0"
        lbl = "0" if frac == 0 else (f"{tick_val / 1000:.0f}k" if tick_val < 1_000_000 else f"{tick_val / 1000:,.0f}k".replace(",", "."))
        ticks_svg.append(f'<line x1="48" y1="{y:.1f}" x2="665" y2="{y:.1f}" stroke="{stroke}" {dash} stroke-width="1" />')
        ticks_svg.append(f'<text x="42" y="{y + 3:.1f}" text-anchor="end" font-size="9" fill="#64748B">{lbl}</text>')

    dec = state.calculated.savings_decomposition
    sav27_k = f"{dec.total_savings_2027 / 1000:.1f}".replace(".", ",")
    sav33_k = f"{dec.total_savings_2033 / 1000:.1f}".replace(".", ",")
    has_material_ofx = dec.ofx_savings_2027 >= 1_000.0
    no_ofx = state.inputs.is_quick_simulation or (
        state.calculated.ofx_summary.eligible_total_annual <= 0
        and state.calculated.ofx_summary.pending_item_count == 0
    )
    ir_k = f"{dec.irpj_csll_savings_annual / 1000:.1f}".replace(".", ",")
    o27_k = f"{dec.ofx_savings_2027 / 1000:.1f}".replace(".", ",")
    o33_k = f"{dec.ofx_savings_2033 / 1000:.1f}".replace(".", ",")
    ir_lbl = f"-{ir_k}k" if dec.irpj_csll_savings_annual >= 1_000.0 else f"-{fmt_brl(dec.irpj_csll_savings_annual)}"
    o27_lbl = f"-{o27_k}k" if dec.ofx_savings_2027 >= 1_000.0 else f"-{fmt_brl(dec.ofx_savings_2027)}"
    o33_lbl = f"-{o33_k}k" if dec.ofx_savings_2033 >= 1_000.0 else f"-{fmt_brl(dec.ofx_savings_2033)}"

    accent = _e(state.branding.accent_color)
    gain = "#059669"

    def _bar(x: int, val: float, color: str, text_color: str) -> str:
        h = max(4.0, val * scale)
        y = baseline_y - h
        return (
            f'<rect x="{x}" y="{y:.1f}" width="52" height="{h:.1f}" rx="3" fill="{color}" />'
            f'<text x="{x + 26}" y="{y - 5:.1f}" text-anchor="middle" font-size="9" font-weight="700" fill="{text_color}">{_fmt_k(val)}</text>'
        )

    output_factor = 1.0 - (state.inputs.sector_reduction_pct / 100.0)
    cbs_pct = _fmt_rate_pct(state.inputs.cbs_rate_2027 * output_factor)
    iva_pct = _fmt_rate_pct(state.inputs.iva_rate_2033 * output_factor)
    chart_title = (
        "Economia: Presumido vs. Real + OFX (R$ mil/ano)"
        if has_material_ofx
        else "Economia: Presumido vs. Lucro Real (R$ mil/ano)"
    )
    if has_material_ofx:
        rec_legend = "Real + OFX (Recomendado)" if rec_is_real else "Presumido + OFX (Recomendado)"
    elif no_ofx:
        rec_legend = "Lucro Real (Recomendado)" if rec_is_real else "Presumido (Recomendado)"
    else:
        rec_legend = "Real + Extrato (Recomendado)" if rec_is_real else "Presumido + Extrato (Recomendado)"
    sub_27 = f"IRPJ/CSLL ({ir_lbl}) · sem OFX" if no_ofx else f"IRPJ/CSLL ({ir_lbl}) + OFX ({o27_lbl})"
    sub_33 = f"IRPJ/CSLL ({ir_lbl}) · sem OFX" if no_ofx else f"IRPJ/CSLL ({ir_lbl}) + OFX ({o33_lbl})"

    return f"""
        <div class="chart-box">
          <div class="chart-header">
            <div class="chart-title">{chart_title}</div>
            <div class="chart-legend">
              <span><i class="legend-dot" style="background: #64748B;"></i>Presumido Atual</span>
              <span><i class="legend-dot" style="background: {accent};"></i>Real (base atual)</span>
              <span><i class="legend-dot" style="background: {gain};"></i>{rec_legend}</span>
            </div>
          </div>
          <svg viewBox="0 0 680 158" width="100%" height="148" role="img" aria-label="Gráfico comparativo Presumido vs Real">
            {''.join(ticks_svg)}
            {_bar(85, vals_27[0], "#64748B", "#475569")}
            {_bar(145, vals_27[1], accent, accent)}
            {_bar(205, vals_27[2], gain, "#047857")}
            <rect x="266" y="42" width="84" height="36" rx="5" fill="#ECFDF5" stroke="{gain}" stroke-width="1" />
            <text x="308" y="56" text-anchor="middle" font-size="8.5" font-weight="700" fill="#047857">Economia 2027:</text>
            <text x="308" y="69" text-anchor="middle" font-size="9.5" font-weight="800" fill="#065F46">-R$ {sav27_k}k/ano</text>
            <text x="171" y="146" text-anchor="middle" font-size="10" font-weight="700" fill="#1E293B">2027 (CBS {cbs_pct})</text>
            <text x="171" y="156" text-anchor="middle" font-size="8.3" fill="#64748B">{sub_27}</text>
            <line x1="366" y1="20" x2="366" y2="148" stroke="#E2E8F0" stroke-width="1" />
            {_bar(386, vals_33[0], "#64748B", "#475569")}
            {_bar(446, vals_33[1], accent, accent)}
            {_bar(506, vals_33[2], gain, "#047857")}
            <rect x="567" y="48" width="90" height="36" rx="5" fill="#ECFDF5" stroke="{gain}" stroke-width="1" />
            <text x="612" y="62" text-anchor="middle" font-size="8.5" font-weight="700" fill="#047857">Economia 2033:</text>
            <text x="612" y="75" text-anchor="middle" font-size="9.5" font-weight="800" fill="#065F46">-R$ {sav33_k}k/ano</text>
            <text x="472" y="146" text-anchor="middle" font-size="10" font-weight="700" fill="#1E293B">2033 (IVA Pleno {iva_pct})</text>
            <text x="472" y="156" text-anchor="middle" font-size="8.3" fill="#64748B">{sub_33}</text>
          </svg>
        </div>
    """


def render_dossier_html(state: DossieState) -> str:
    """Renderiza HTML completo (preview fiel + pronto para Playwright PDF A4 2 páginas)."""
    b = state.branding
    inp = state.inputs
    calc = state.calculated
    ed = state.editorial
    is_simples = calc.layout_variant == "simples_b2b"

    primary = _e(b.primary_color)
    accent = _e(b.accent_color)
    gain_color = accent if is_simples else "#059669"

    logo_html = (
        f'<img src="{_e(b.logo_data_url)}" alt="Logo" style="width:100%;height:100%;object-fit:contain;border-radius:6px;" />'
        if b.logo_data_url
        else _e(b.logo_initials.upper())
    )

    if inp.is_quick_simulation:
        rel_badge = '<span class="badge badge-amber-green">Simulação direcional · Sem arquivos (0 XML / 0 OFX)</span>'
    else:
        rel_badge_class = "badge-green" if calc.reliability_score_pct >= 93 else "badge-amber-green"
        rel_icon = "●" if calc.reliability_score_pct >= 93 else "⚠"
        rel_extra = f" ({_e(calc.reliability_note)})" if calc.reliability_note else ""
        rel_badge = f'<span class="badge {rel_badge_class}">{rel_icon} Cobertura Automática dos Arquivos: {calc.reliability_score_pct}%{rel_extra}</span>'

    lgpd_badge = (
        '<span class="badge badge-lgpd">🔒 Anonimização ativa (LGPD)</span>'
        if inp.anonymization_active
        else '<span class="badge badge-lgpd">Modo nominal (interno)</span>'
    )
    demo_badge = (
        '<span class="badge badge-demo">EXEMPLO ILUSTRATIVO · DADOS FICTÍCIOS</span>'
        if inp.is_demo_example
        else ""
    )

    badge_container = (
        f'<div class="header-badges">{demo_badge}<div class="badge-row">{rel_badge}{lgpd_badge}</div></div>'
        if is_simples
        else f'<div class="badge-row">{demo_badge}{rel_badge}{lgpd_badge}</div>'
    )

    # Raio-X da operação
    rev_k_month = (
        f"R$ {int(round(inp.annual_revenue / 12_000))} mil/mês"
        if inp.annual_revenue >= 120_000
        else f"{fmt_brl(inp.annual_revenue / 12)}/mês"
    )
    ofx_tot_str = fmt_brl(calc.ofx_summary.eligible_total_annual)
    output_factor = 1.0 - (inp.sector_reduction_pct / 100.0)
    cbs_str = _fmt_rate_pct(inp.cbs_rate_2027)
    iva_str = _fmt_rate_pct(inp.iva_rate_2033)
    eff_cbs_str = _fmt_rate_pct(inp.cbs_rate_2027 * output_factor)
    eff_iva_str = _fmt_rate_pct(inp.iva_rate_2033 * output_factor)
    sector_label = {"servicos": "Serviços", "comercio": "Comércio", "industria": "Indústria"}.get(
        inp.sector, inp.sector.title()
    )

    reduction_html = ""
    if inp.sector_reduction_pct > 0:
        red_label = (
            "Saúde, Educação, Agro — LC 214"
            if inp.sector_reduction_pct == 60
            else "Profissões Regulamentadas — LC 214"
        )
        reduction_html = (
            f' <span class="sep">|</span> Redutor setorial: <strong>-{inp.sector_reduction_pct}% ({red_label} · CBS saída {eff_cbs_str} / IVA {eff_iva_str})</strong>'
        )

    if is_simples:
        fator_r_pct = f"{round(calc.fator_r * 100)}%"
        premises_html = (
            f'<strong>Raio-X da Operação:</strong> Faturamento: <strong>{fmt_brl(inp.annual_revenue)}/ano</strong> ({rev_k_month}) '
            f'<span class="sep">|</span> Carteira: <strong>{inp.b2b_share_pct:.0f}% clientes empresas (B2B)</strong> '
            f'<span class="sep">|</span> Folha + Pró-labore: <strong>{fmt_brl(inp.annual_payroll)}/ano</strong> ({fator_r_pct} → Anexo {calc.simples_anexo} / Fator R) '
            f'<span class="sep">|</span> Compras atuais com NF: <strong>{fmt_brl(inp.purchases_with_nf)}/ano</strong> '
            f'<span class="sep">|</span> Gastos operacionais sem NF achados no banco (OFX): <strong>{ofx_tot_str}/ano</strong> '
            f'<span class="sep">|</span> Referência legal: <strong>CBS {cbs_str}</strong> em 2027 (Res. Senado nº 61/2026) e <strong>IVA pleno {iva_str}</strong> em 2033.{reduction_html}'
        )
    else:
        cmv_reg = inp.cmv_total * (1.0 - inp.cmv_simples_share)
        cmv_simp = inp.cmv_total * inp.cmv_simples_share
        cmv_reg_str = (
            f"R$ {cmv_reg / 1_000_000:.3f}M".replace(".", ",")
            if cmv_reg >= 1_000_000
            else fmt_brl(cmv_reg)
        )
        cmv_simp_str = (
            f"R$ {int(round(cmv_simp / 1000))} mil"
            if cmv_simp >= 10_000
            else fmt_brl(cmv_simp)
        )
        margin_pct = f"{(inp.lair_annual / inp.annual_revenue) * 100:.1f}%".replace(".", ",")
        ceiling_note = " — acima do teto do Simples" if not calc.simples_eligible else ""
        premises_html = (
            f'<strong>Raio-X da Operação:</strong> Faturamento: <strong>{fmt_brl(inp.annual_revenue)}/ano</strong> ({rev_k_month}{ceiling_note}) '
            f'<span class="sep">|</span> CMV (Mercadorias): <strong>{fmt_brl(inp.cmv_total)}/ano</strong> ({(1 - inp.cmv_simples_share) * 100:.0f}% fornecedores Regulares = {cmv_reg_str}; {inp.cmv_simples_share * 100:.0f}% Simples Padrão = {cmv_simp_str}) '
            f'<span class="sep">|</span> Despesas com NF: <strong>{fmt_brl(inp.purchases_with_nf)}/ano</strong> '
            f'<span class="sep">|</span> Despesas sem NF no banco (OFX): <strong>{ofx_tot_str}/ano</strong> '
            f'<span class="sep">|</span> Folha + encargos: <strong>{fmt_brl(inp.annual_payroll)}/ano</strong> '
            f'<span class="sep">|</span> Lucro antes do IR: <strong>{fmt_brl(inp.lair_annual)}/ano</strong> (margem {margin_pct}).{reduction_html}'
        )

    if inp.is_quick_simulation:
        premises_html += (
            '<div class="sim-notice"><strong>Simulação direcional sem arquivos:</strong> '
            'baseada nos parâmetros informados na Etapa 1 — suba XMLs e extrato OFX/CSV depois para auditar créditos nota a nota.</div>'
        )
    elif inp.partial_sample_note:
        premises_html += f'<div class="sim-notice"><strong>Nota da amostra:</strong> {_e(inp.partial_sample_note)}</div>'

    # KPIs
    kpi_cards_html = []
    for kpi in calc.kpis:
        cls = "kpi-card"
        if kpi.tone in ("highlight", "gain", "alert"):
            cls += f" {kpi.tone}"
        kpi_cards_html.append(
            f"""
            <div class="{cls}">
              <div class="kpi-label">{_e(kpi.label)}</div>
              <div class="kpi-value">{_e(kpi.value_formatted)}</div>
              <div class="kpi-sub">{_e(kpi.subtext)}</div>
            </div>
            """
        )

    # Tabela Comparativa Página 1
    if is_simples:
        thead_html = f"""
            <tr>
              <th style="width: 31%;">Regime Tributário</th>
              <th class="num" style="width: 13%;">2026 (Atual)</th>
              <th class="num" style="width: 13%;">2027 (CBS {eff_cbs_str})</th>
              <th class="num" style="width: 13%;">2029 (Início IBS)</th>
              <th class="num" style="width: 13%;">2033 (IVA {eff_iva_str})</th>
              <th style="width: 17%;">Crédito ao Cliente B2B</th>
            </tr>
        """
        tbody_rows = []
        for row in calc.regime_rows:
            tr_cls = ' class="row-recommended"' if row.is_recommended else ""
            pill = f' <span class="pill-rec">{_e(row.recommended_pill)}</span>' if row.is_recommended else ""
            mat_pill = f' <span class="pill-mat">{_e(row.materiality_note)}</span>' if row.materiality_note else ""
            tbody_rows.append(
                f"<tr{tr_cls}>"
                f"<td>{_e(row.label)}{pill}{mat_pill}</td>"
                f"{_fmt_year_cell(row.year_2026, row.is_recommended, inp.annual_revenue)}"
                f"{_fmt_year_cell(row.year_2027, row.is_recommended, inp.annual_revenue)}"
                f"{_fmt_year_cell(row.year_2029, row.is_recommended, inp.annual_revenue)}"
                f"{_fmt_year_cell(row.year_2033, row.is_recommended, inp.annual_revenue)}"
                f"<td>{_e(row.credit_to_b2b_label or '—')}</td>"
                f"</tr>"
            )
        comp_title = "Comparativo dos 4 Regimes na Transição (2026 → 2033)"
        rev_m_txt = f"R$ {inp.annual_revenue / 1_000_000:.2f}M".replace(".", ",")
        comp_intro = (
            f"Projeção anual de desembolso tributário total (impostos sobre faturamento + IRPJ/CSLL + INSS patronal, "
            f"já descontados os créditos de entrada) sobre a base de {rev_m_txt}/ano:"
        )
        note_prefix = "Nota de leitura:"
        chart_html = _render_chart_simples(state)
    else:
        thead_html = f"""
            <tr>
              <th style="width: 43%;">Regime e Cenário Operacional</th>
              <th class="num" style="width: 19%;">2026 (Atual)</th>
              <th class="num" style="width: 19%;">2027 (CBS {eff_cbs_str})</th>
              <th class="num" style="width: 19%;">2033 (IVA Pleno {eff_iva_str})</th>
            </tr>
        """
        tbody_rows = []
        for row in calc.regime_rows:
            if row.is_ineligible:
                tbody_rows.append(
                    f'<tr class="row-ineligible">'
                    f'<td>{_e(row.label)}</td>'
                    f'<td colspan="3" style="text-align: center;">{_e(row.ineligible_reason)}</td>'
                    f'</tr>'
                )
                continue
            tr_cls = ' class="row-recommended"' if row.is_recommended else ""
            pill = f' <span class="pill-rec">{_e(row.recommended_pill)}</span>' if row.is_recommended else ""
            mat_pill = f' <span class="pill-mat">{_e(row.materiality_note)}</span>' if row.materiality_note else ""
            tbody_rows.append(
                f"<tr{tr_cls}>"
                f"<td>{_e(row.label)}{pill}{mat_pill}</td>"
                f"{_fmt_year_cell(row.year_2026, row.is_recommended, inp.annual_revenue)}"
                f"{_fmt_year_cell(row.year_2027, row.is_recommended, inp.annual_revenue)}"
                f"{_fmt_year_cell(row.year_2033, row.is_recommended, inp.annual_revenue)}"
                f"</tr>"
            )
        comp_title = "Comparativo de Regimes: Presumido vs. Real (2026 → 2033)"
        comp_intro = (
            "Total anual de tributos apurados (IRPJ + CSLL + tributos líquidos sobre consumo: "
            "PIS/Cofins/ICMS/CBS/IBS — excluído INSS patronal por ser idêntico nos dois regimes):"
        )
        note_prefix = "De onde vem a economia?"
        chart_html = _render_chart_presumido(state)

    # ==================== PÁGINA 2 ====================
    sec_num = 1
    page2_sections: list[str] = []

    if ed.blocks.show_ofx_table:
        ofx_rows_html = []
        active_groups = [g for g in calc.ofx_summary.groups if g.active]
        if not active_groups:
            ofx_rows_html.append(
                '<tr><td colspan="5" style="text-align:center;color:#64748B;">Nenhum grupo de despesa OFX ativo na simulação atual.</td></tr>'
            )
        else:
            for g in active_groups[:5]:
                ofx_rows_html.append(
                    f"<tr>"
                    f"<td>{_e(g.group_label)}</td>"
                    f'<td><code class="tag">{_e(g.pattern_tag)}</code></td>'
                    f'<td class="num">{fmt_brl(g.annual_amount)}</td>'
                    f'<td class="num">{fmt_brl(g.credit_2027)}</td>'
                    f'<td class="num">{fmt_brl(g.credit_2033)}</td>'
                    f"</tr>"
                )
            if len(active_groups) > 5:
                rest = active_groups[5:]
                rest_amt = sum(g.annual_amount for g in rest)
                rest_c27 = sum(g.credit_2027 for g in rest)
                rest_c33 = sum(g.credit_2033 for g in rest)
                ofx_rows_html.append(
                    f"<tr>"
                    f"<td>Outros grupos operacionais ({len(rest)} itens)</td>"
                    f'<td><code class="tag">DIVERSOS OFX</code></td>'
                    f'<td class="num">{fmt_brl(rest_amt)}</td>'
                    f'<td class="num">{fmt_brl(rest_c27)}</td>'
                    f'<td class="num">{fmt_brl(rest_c33)}</td>'
                    f"</tr>"
                )
        total_label = (
            "Total de Créditos Invisíveis Recuperáveis com Nota Fiscal"
            if is_simples
            else "Total de Créditos Imediatos Recuperáveis Exigindo CT-e / NF"
        )
        ofx_tot_color = accent if is_simples else "#047857"
        pend_n = calc.ofx_summary.pending_item_count
        pend_tot_str = fmt_brl(calc.ofx_summary.pending_total_annual)
        pend_c27_str = fmt_brl(calc.ofx_summary.pending_credit_2027_annual)
        ofx_intro = (
            f"Identificamos <strong>{ofx_tot_str}/ano</strong> em gastos reais da operação pagos no banco sem nota fiscal vinculada. "
            f"Se você migrar para o regime regular no futuro, exigir nota fiscal nesses gastos vira dinheiro direto em crédito:"
            if is_simples
            else f"Cruzando 12 meses de movimentação bancária com os XMLs recebidos, consideramos hoje apenas <strong>{ofx_tot_str}/ano</strong> "
            f"em despesas confirmadas sem documento fiscal vinculado:"
        )
        discard_block = (
            f'<div class="discard-box"><strong>Corretamente descartados pela auditoria (não geram crédito por lei):</strong> {_e(calc.discarded_summary)}.</div>'
            if is_simples
            else ""
        )
        pending_block = (
            f'<div class="pending-box"><strong>Fora do cálculo por precaução (R$ 0 nos totais acima):</strong> '
            f'{pend_n} despesas do extrato ({pend_tot_str}/ano) aguardam confirmação do contador e não entram nos créditos. '
            f'Se tiverem NF válida, podem somar até +{pend_c27_str}/ano em 2027.</div>'
            if pend_n > 0
            else ""
        )
        ofx_title = (
            f"{sec_num}. Dinheiro na Mesa: Cruzamento Extrato Bancário (OFX) × Notas Fiscais (XML)"
            if is_simples
            else f"{sec_num}. Extrato Bancário (OFX) × Notas Fiscais ({ofx_tot_str}/ano confirmados)"
        )
        page2_sections.append(
            f"""
            <div class="section-title">{_e(ofx_title)}</div>
            <p class="section-intro">{ofx_intro}</p>
            <table>
              <thead>
                <tr>
                  <th style="width: 33%;">Grupo de Despesas no Extrato (OFX)</th>
                  <th style="width: 23%;">Padrão no Extrato</th>
                  <th class="num" style="width: 14%;">Gasto Anual</th>
                  <th class="num" style="width: 14%;">Crédito 2027 ({cbs_str})</th>
                  <th class="num" style="width: 16%;">Crédito 2033 ({iva_str.replace(',0', '')})</th>
                </tr>
              </thead>
              <tbody>
                {''.join(ofx_rows_html)}
                <tr class="row-total">
                  <td colspan="2">{total_label}</td>
                  <td class="num">{ofx_tot_str}</td>
                  <td class="num" style="color: {ofx_tot_color};">{fmt_brl(calc.ofx_summary.credit_2027_annual)}/ano</td>
                  <td class="num" style="color: {ofx_tot_color};">{fmt_brl(calc.ofx_summary.credit_2033_annual)}/ano</td>
                </tr>
              </tbody>
            </table>
            {discard_block}
            {pending_block}
            """
        )
        sec_num += 1

    if ed.blocks.show_b2b_pricing:
        bp = calc.b2b_pricing
        prop_fmt = fmt_brl(bp.proposal_base)
        comp_cbs_label = (
            f"+ CBS {eff_cbs_str} destacada por fora (c/ redutor -{inp.sector_reduction_pct}%)"
            if inp.sector_reduction_pct > 0
            else f"+ CBS {cbs_str} destacada por fora"
        )
        page2_sections.append(
            f"""
            <div class="section-title">{sec_num}. Cola Comercial: "Preço Líquido B2B" (Proposta de {prop_fmt} em 2027)</div>
            <p class="section-intro">
              Como vencer cotações contra concorrentes do Lucro Real sem abandonar o Simples Padrão — compare o <strong>custo real pós-crédito</strong> que sai do bolso do seu cliente empresa:
            </p>
            <div class="compare-grid">
              <div class="compare-card">
                <div class="compare-head">
                  <span class="compare-title">Concorrente (Lucro Real / Híbrido)</span>
                  <span class="compare-tag">Crédito Integral</span>
                </div>
                <div class="compare-line"><span>Preço base da proposta</span><strong>{fmt_brl(bp.proposal_base)}</strong></div>
                <div class="compare-line"><span>{comp_cbs_label}</span><span>+ {fmt_brl(bp.competitor_cbs_value)}</span></div>
                <div class="compare-line"><span>Valor total da Nota Fiscal emitida</span><strong>{fmt_brl(bp.competitor_invoice_total)}</strong></div>
                <div class="compare-line credit"><span>(-) Crédito que o cliente B2B recupera</span><span>- {fmt_brl(bp.competitor_client_credit)}</span></div>
                <div class="compare-result">
                  <span>Custo real pro cliente:</span>
                  <span>{fmt_brl(bp.competitor_net_cost)}</span>
                </div>
                <div class="compare-foot">Nota parece mais cara, mas cliente abate o imposto pago.</div>
              </div>
              <div class="compare-card winner">
                <div class="compare-head">
                  <span class="compare-title">{_e(inp.client_name)} (Simples Padrão)</span>
                  <span class="compare-tag">Vantagem Líquida</span>
                </div>
                <div class="compare-line"><span>Valor fechado na Nota Fiscal</span><strong>{fmt_brl(bp.simples_invoice_value)}</strong></div>
                <div class="compare-line"><span>Imposto pago no DAS ({f"{bp.simples_das_rate:.2f}".replace(".", ",")}%)</span><span>{fmt_brl(bp.simples_das_paid)}</span></div>
                <div class="compare-line"><span>Desembolso bruto do cliente na fatura</span><strong>{fmt_brl(bp.simples_invoice_value)}</strong></div>
                <div class="compare-line credit"><span>(-) Crédito transferido no DAS (~{f"{bp.simples_credit_transfer_pct:.2f}".replace(".", ",")}%)</span><span>- {fmt_brl(bp.simples_client_credit)}</span></div>
                <div class="compare-result">
                  <span>Custo real pro cliente:</span>
                  <span>{fmt_brl(bp.simples_net_cost)}</span>
                </div>
                <div class="compare-foot">Empata e ganha a venda mantendo sua carga reduzida!</div>
              </div>
            </div>
            """
        )
        sec_num += 1

    if ed.blocks.show_suppliers_and_split:
        sup = calc.suppliers_summary
        sp = calc.split_payment
        cmv_m = f"R$ {inp.cmv_total / 1_000_000:.2f}M".replace(".", ",") if inp.cmv_total >= 1_000_000 else fmt_brl(inp.cmv_total)
        sup_amt_k = (
            f"R$ {int(round(sup.simples_annual_purchases / 1000))} mil/ano"
            if sup.simples_annual_purchases >= 10_000
            else f"{fmt_brl(sup.simples_annual_purchases)}/ano"
        )
        sup_word = "fornecedor" if sup.supplier_count == 1 else "fornecedores"
        sup_rate_27_str = f"{sup.credit_transfer_rate_2027:.1f}".replace(".", ",")
        sup_share_str = f"{sup.simples_share_pct:.0f}"
        sup_disc_str = f"{sup.discount_needed_pct:.0f}"
        if inp.is_quick_simulation or (inp.cmv_total <= 0 and sup.simples_annual_purchases <= 0):
            suppliers_card_html = """
              <div class="info-card indigo">
                <div class="info-card-title">Fornecedores no Simples Padrão (A auditar nos XMLs)</div>
                <p>
                  Nenhum XML de compras foi enviado nesta simulação direcional. Ao subir as notas de entrada na Etapa 1, o sistema identifica automaticamente compras de fornecedores no Simples Padrão que transferem crédito menor de CBS/IBS.
                </p>
                <div class="info-highlight">
                  Próximo passo: suba os XMLs de compras para calcular o potencial real de renegociação ou substituição de fornecedores.
                </div>
              </div>
            """
        else:
            suppliers_card_html = f"""
              <div class="info-card indigo">
                <div class="info-card-title">Fornecedores no Simples Padrão ({sup_share_str}% = {sup_amt_k})</div>
                <p>
                  Dos {cmv_m} em compras de mercadorias, {sup_share_str}% ({sup_amt_k} em {sup.supplier_count} {sup_word}) vêm de empresas no Simples Padrão, que transferem apenas <strong>~{sup_rate_27_str}% de crédito em 2027</strong> em vez de {cbs_str}.
                </p>
                <div class="info-highlight">
                  Potencial extra de economia: até <strong>{fmt_brl(sup.renegotiation_potential_2027)}/ano em 2027</strong> renegociando ~{sup_disc_str}% de desconto em itens substituíveis ou migrando parte para fornecedores no Regime Regular.
                </div>
              </div>
            """
        page2_sections.append(
            f"""
            <div class="section-title" style="margin-top: 8px;">{sec_num}. Raio-X de Compras (Fornecedores) e Alerta de Fluxo de Caixa</div>
            <div class="dual-grid">
              {suppliers_card_html}
              <div class="info-card amber">
                <div class="info-card-title">Alerta de Caixa: Split Payment (piloto 2027 / obrig. 2028)</div>
                <p>
                  Com a entrada gradual do pagamento automático na fonte (piloto em 2027 / obrigatório em 2028 via Pix, TED e boleto), a parcela de CBS das vendas deixa de ficar ~{sp.float_days} dias no caixa antes do vencimento da guia.
                </p>
                <div class="info-highlight">
                  Capital de giro extra estimado: <strong>~{fmt_brl(sp.estimated_working_capital)}</strong> (mitigável casando prazos de recebimento e exigindo notas de entrada no mesmo dia).
                </div>
              </div>
            </div>
            """
        )
        sec_num += 1

    if ed.blocks.show_icms_st_guardrail and (calc.reliability_factors or inp.icms_st_sales_share > 0 or inp.icms_st_exceptions):
        factor_lines: list[str] = []
        for fac in calc.reliability_factors:
            if fac.code == "ofx_pending":
                factor_lines.append(
                    f'<li><strong>{_e(fac.title)} (-{fac.points_deducted} pts):</strong> '
                    f'o extrato traz só o nome curto (PIX/TED). Na tela <em>Classificar Extrato</em>, confirme quais têm NFS-e de PJ para recuperar esses pontos.</li>'
                )
            else:
                factor_lines.append(
                    f'<li><strong>{_e(fac.title)} (-{fac.points_deducted} pts):</strong> '
                    f'{_e(fac.why_happens)} Confira os itens na aba <code class="tag">Excecoes_ST</code> do Excel e, à parte, organize a memória item a item do estoque em 31/12/2026 para o <strong>crédito presumido de CBS</strong> (transição PIS/Cofins — art. 606, Decreto 13.194/2026).</li>'
                )
        if not factor_lines:
            st_pct = f"{round(inp.icms_st_sales_share * 100)}%"
            ctx = f" ({_e(inp.icms_st_context_note)})" if inp.icms_st_context_note else ""
            factor_lines.append(
                f'<li><strong>{st_pct} das vendas com histórico de ICMS-ST{ctx}:</strong> '
                f'documentos isolados na aba <code class="tag">Excecoes_ST</code> do Excel para apuração comparativa de ICMS 2026–2028 (transição ICMS→IBS inicia em 2029); memória item a item em 31/12/2026 aplica-se ao crédito presumido de CBS (art. 606, Decreto 13.194/2026).</li>'
            )
        factors_html = "".join(factor_lines)
        page2_sections.append(
            f"""
            <div class="section-title">{sec_num}. O Que Falta Conferir Fora dos Arquivos (Cobertura Atual: {calc.reliability_score_pct}%)</div>
            <div class="guardrail-box">
              <div class="guardrail-lead"><strong>Os cálculos deste relatório estão exatos para os dados confirmados.</strong> Para elevar a cobertura automática dos arquivos:</div>
              <ul class="guardrail-list">{factors_html}</ul>
            </div>
            """
        )
        sec_num += 1

    # Plano de Ação em 3 Passos (sempre exibido)
    steps_html = []
    for idx, st in enumerate(ed.action_steps, start=1):
        steps_html.append(
            f"""
            <div class="step-item">
              <div class="step-num">{idx}</div>
              <div class="step-text">
                <strong>{_e(st.title)}</strong> {_e(st.body)}
              </div>
            </div>
            """
        )
    steps_title = (
        f"{sec_num}. Plano de Ação em 3 Passos (Antes de Março/2027)"
        if is_simples
        else f"{sec_num}. Plano de Ação em 3 Passos (Antes da Virada)"
    )
    page2_sections.append(
        f"""
        <div class="section-title">{_e(steps_title)}</div>
        <div class="steps-list">{''.join(steps_html)}</div>
        """
    )

    page2_sub = (
        f"{_e(inp.client_name)} · Plano Prático: Créditos no Extrato, Precificação B2B e Ações"
        if is_simples
        else f"{_e(inp.client_name)} · Alavancas de Economia, Fornecedores e Fluxo de Caixa"
    )
    meta_decision_label = "Decisão:" if is_simples else "Virada:"

    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="UTF-8" />
  <title>Dossiê Tributário — {_e(inp.client_name)}</title>
  <style>
    :root, :host {{
      --primary: {primary};
      --accent: {accent};
      --gain: {gain_color};
      --gain-bg: color-mix(in srgb, {gain_color} 10%, #FFFFFF);
      --accent-soft: color-mix(in srgb, {accent} 9%, #FFFFFF);
      --accent-border: color-mix(in srgb, {accent} 32%, #FFFFFF);
      --warn: #B45309;
      --warn-bg: #FFFBEB;
      --warn-border: #FCD34D;
      --text: #1E293B;
      --text-muted: #475569;
      --text-light: #64748B;
      --bg-neutral: #F8FAFC;
      --border: #E2E8F0;
    }}
    @page {{ size: A4; margin: 0; }}
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    html, body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
      color: var(--text);
      background: #E2E8F0;
      -webkit-print-color-adjust: exact;
      print-color-adjust: exact;
      font-size: 11px;
      line-height: 1.42;
    }}
    .pages-container {{
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 18px;
      padding: 14px;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
      color: var(--text);
      font-size: 11px;
      line-height: 1.42;
    }}
    .page {{
      width: 210mm;
      height: 297mm;
      background: #FFFFFF;
      box-shadow: 0 8px 24px rgba(15, 41, 66, 0.14);
      padding: 13mm 14mm 11mm 14mm;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      overflow: hidden;
      page-break-after: always;
      break-after: page;
    }}
    .page:last-child {{ page-break-after: auto; break-after: auto; }}
    .page-body {{ display: flex; flex-direction: column; flex: 1; }}
    .header {{ border-bottom: 2px solid var(--primary); padding-bottom: 8px; margin-bottom: 10px; }}
    .header-top {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; }}
    .brand-block {{ display: flex; align-items: center; gap: 10px; }}
    .brand-logo {{
      width: 34px; height: 34px; border-radius: 7px; background: var(--primary); color: #FFFFFF;
      display: flex; align-items: center; justify-content: center; font-weight: 800; font-size: 15px; flex-shrink: 0;
    }}
    .brand-name {{ font-size: 15px; font-weight: 800; color: var(--primary); line-height: 1.15; }}
    .brand-sub {{ font-size: 10.5px; color: var(--text-muted); margin-top: 2px; white-space: nowrap; }}
    .header-badges, .badge-row {{ display: flex; flex-direction: column; align-items: flex-end; gap: 4px; }}
    .header-badges .badge-row {{ flex-direction: row; flex-wrap: nowrap; gap: 6px; }}
    .badge {{
      display: inline-flex; align-items: center; gap: 5px; padding: 3px 9px; border-radius: 999px;
      font-size: 9.2px; font-weight: 700; white-space: nowrap;
    }}
    .badge-green {{ background: var(--gain-bg); color: var(--gain); border: 1px solid var(--accent-border); }}
    .badge-amber-green {{ background: #FEFCE8; color: #A16207; border: 1px solid #FDE047; }}
    .badge-lgpd {{ background: #F1F5F9; color: var(--text-muted); border: 1px solid #CBD5E1; }}
    .badge-demo {{ background: #EFF6FF; color: #1D4ED8; border: 1px solid #93C5FD; font-size: 8.4px; letter-spacing: 0.3px; }}
    .sim-notice {{ margin-top: 5px; padding: 4px 7px; border-radius: 4px; background: #FFFBEB; border: 1px solid #FDE68A; color: #92400E; font-size: 9px; line-height: 1.32; }}
    .meta-strip {{
      display: flex; justify-content: space-between; align-items: center; margin-top: 7px; padding-top: 6px;
      border-top: 1px solid var(--border); font-size: 9.7px; color: var(--text-muted); gap: 8px; flex-wrap: nowrap;
    }}
    .meta-strip span {{ white-space: nowrap; }}
    .meta-strip strong {{ color: var(--primary); }}
    .premises-bar {{
      background: var(--bg-neutral); border: 1px solid var(--border); border-left: 3px solid var(--primary);
      border-radius: 5px; padding: 6px 10px; font-size: 9.6px; color: var(--text-muted); margin-bottom: 10px; line-height: 1.38;
    }}
    .premises-bar strong {{ color: var(--primary); }}
    .premises-bar .sep {{ color: #CBD5E1; margin: 0 5px; }}
    .verdict-card {{
      background: var(--accent-soft); border: 1.5px solid var(--gain); border-left: 5px solid var(--gain);
      border-radius: 7px; padding: 10px 13px; margin-bottom: 10px;
    }}
    .verdict-card.indifference {{
      background: var(--warn-bg); border-color: #F59E0B; border-left-color: #D97706;
    }}
    .verdict-card.indifference .verdict-eyebrow {{ color: #B45309; }}
    .verdict-eyebrow {{ font-size: 9px; font-weight: 800; text-transform: uppercase; letter-spacing: 0.7px; color: var(--gain); margin-bottom: 3px; }}
    .verdict-title {{ font-size: 13.5px; font-weight: 800; color: var(--primary); line-height: 1.25; margin-bottom: 4px; }}
    .verdict-desc {{ font-size: 10.3px; color: var(--text); line-height: 1.42; }}
    .kpi-grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 9px; margin-bottom: 11px; }}
    .kpi-card {{ background: var(--bg-neutral); border: 1px solid var(--border); border-radius: 7px; padding: 8px 10px; display: flex; flex-direction: column; justify-content: space-between; }}
    .kpi-card.highlight, .kpi-card.gain {{ background: var(--gain-bg); border-color: var(--gain); }}
    .kpi-card.alert {{ background: var(--warn-bg); border-color: var(--warn-border); }}
    .kpi-label {{ font-size: 9.2px; font-weight: 700; color: var(--text-muted); line-height: 1.25; margin-bottom: 4px; }}
    .kpi-value {{ font-size: 14.5px; font-weight: 800; color: var(--primary); line-height: 1.15; letter-spacing: -0.3px; }}
    .kpi-card.highlight .kpi-value, .kpi-card.gain .kpi-value {{ color: var(--gain); }}
    .kpi-card.alert .kpi-value {{ color: #C2410C; }}
    .kpi-sub {{ font-size: 9px; color: var(--text-light); margin-top: 3px; line-height: 1.25; }}
    .section-title {{
      font-size: 11.2px; font-weight: 800; color: var(--primary); text-transform: uppercase; letter-spacing: 0.35px;
      margin-bottom: 4px; display: flex; align-items: center; gap: 6px;
    }}
    .section-title::before {{ content: ""; display: inline-block; width: 4px; height: 13px; border-radius: 2px; background: var(--accent); }}
    .section-intro {{ font-size: 9.8px; color: var(--text-muted); margin-bottom: 6px; line-height: 1.35; }}
    table {{ width: 100%; border-collapse: collapse; margin-bottom: 7px; font-size: 9.8px; }}
    thead th {{
      background: var(--primary); color: #FFFFFF; font-weight: 700; text-align: left;
      padding: 6px 7px; font-size: 9.2px; border-bottom: 2px solid var(--primary);
    }}
    thead th.num {{ text-align: right; white-space: nowrap; }}
    tbody td {{ padding: 5.5px 7px; border-bottom: 1px solid var(--border); vertical-align: middle; }}
    tbody td.num {{ text-align: right; font-variant-numeric: tabular-nums; font-weight: 600; white-space: nowrap; }}
    tbody tr:nth-child(even) {{ background: #F8FAFC; }}
    tr.row-recommended {{ background: var(--gain-bg) !important; }}
    tr.row-recommended td {{ border-top: 1.5px solid var(--gain); border-bottom: 1.5px solid var(--gain); font-weight: 700; color: var(--primary); }}
    tr.row-ineligible td {{ color: #64748B; font-style: italic; background: #F1F5F9 !important; }}
    tr.row-total td {{ background: var(--accent-soft) !important; font-weight: 800; color: var(--primary); border-top: 1.5px solid var(--accent); border-bottom: 1.5px solid var(--accent); }}
    .pct {{ display: block; font-size: 8.6px; color: var(--text-light); font-weight: 500; }}
    tr.row-recommended .pct {{ color: var(--gain); font-weight: 600; }}
    .pill-rec {{ display: inline-block; background: var(--gain); color: #FFFFFF; font-size: 8px; font-weight: 800; padding: 1.5px 5px; border-radius: 4px; text-transform: uppercase; margin-left: 5px; vertical-align: middle; }}
    .pill-mat {{ display: inline-block; background: #FEF3C7; color: #92400E; border: 1px solid #FCD34D; font-size: 7.8px; font-weight: 700; padding: 1px 5px; border-radius: 4px; margin-left: 5px; vertical-align: middle; }}
    .table-note {{ font-size: 9.1px; color: var(--text-muted); background: var(--bg-neutral); border: 1px solid var(--border); border-radius: 5px; padding: 5px 8px; margin-bottom: 9px; line-height: 1.35; }}
    .chart-box {{ border: 1px solid var(--border); border-radius: 7px; padding: 9px 11px 7px; background: #FFFFFF; }}
    .chart-header {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 5px; }}
    .chart-title {{ font-size: 9.7px; font-weight: 700; color: var(--primary); white-space: nowrap; }}
    .chart-legend {{ display: flex; gap: 8px; font-size: 8.6px; color: var(--text-muted); font-weight: 600; white-space: nowrap; flex-shrink: 0; }}
    .legend-dot {{ display: inline-block; width: 9px; height: 9px; border-radius: 2px; margin-right: 4px; vertical-align: middle; }}
    code.tag {{ background: #F1F5F9; border: 1px solid #CBD5E1; border-radius: 3px; padding: 1px 4px; font-family: "Courier New", monospace; font-size: 8.7px; color: #334155; }}
    .discard-box {{ background: #F8FAFC; border: 1px dashed #94A3B8; border-radius: 5px; padding: 6px 10px; font-size: 9.4px; color: var(--text-muted); margin-bottom: 11px; line-height: 1.35; }}
    .pending-box {{ background: #FFFBEB; border: 1px solid #FCD34D; border-left: 3.5px solid #D97706; border-radius: 5px; padding: 5px 9px; font-size: 9px; color: #78350F; margin-bottom: 9px; line-height: 1.32; }}
    .compare-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-bottom: 11px; }}
    .compare-card {{ border: 1px solid var(--border); border-radius: 7px; padding: 9px 11px; background: var(--bg-neutral); }}
    .compare-card.winner {{ background: var(--gain-bg); border: 1.5px solid var(--gain); }}
    .compare-head {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; margin-bottom: 6px; padding-bottom: 5px; border-bottom: 1px solid var(--border); }}
    .compare-card.winner .compare-head {{ border-bottom-color: var(--accent-border); }}
    .compare-title {{ font-size: 10.4px; font-weight: 800; color: var(--primary); min-width: 0; line-height: 1.25; }}
    .compare-tag {{ font-size: 8.5px; font-weight: 700; padding: 1.5px 6px; border-radius: 999px; background: #E2E8F0; color: var(--text-muted); flex-shrink: 0; white-space: nowrap; }}
    .compare-card.winner .compare-tag {{ background: var(--gain); color: #FFFFFF; }}
    .compare-line {{ display: flex; justify-content: space-between; font-size: 9.7px; padding: 2px 0; color: var(--text); }}
    .compare-line.credit {{ color: var(--gain); font-weight: 700; }}
    .compare-result {{ display: flex; justify-content: space-between; align-items: baseline; margin-top: 5px; padding-top: 5px; border-top: 1.5px solid #CBD5E1; font-weight: 800; font-size: 11px; color: var(--primary); }}
    .compare-card.winner .compare-result {{ border-top-color: var(--gain); color: var(--gain); }}
    .compare-foot {{ font-size: 8.8px; color: var(--text-muted); margin-top: 3px; }}
    .dual-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-bottom: 9px; }}
    .info-card {{ border: 1px solid var(--border); border-radius: 7px; padding: 9px 11px; background: var(--bg-neutral); }}
    .info-card.indigo {{ background: #F8FAFF; border-color: #C7D2FE; border-top: 3px solid var(--accent); }}
    .info-card.amber {{ background: #FFFDF7; border-color: #FDE68A; border-top: 3px solid #D97706; }}
    .info-card-title {{ font-size: 10.4px; font-weight: 800; color: var(--primary); margin-bottom: 5px; line-height: 1.25; }}
    .info-card p {{ font-size: 9.5px; color: var(--text); line-height: 1.38; margin-bottom: 5px; }}
    .info-highlight {{ background: #FFFFFF; border: 1px solid var(--border); border-radius: 5px; padding: 5px 8px; font-size: 9.3px; font-weight: 700; color: var(--primary); line-height: 1.32; }}
    .info-card.indigo .info-highlight {{ border-color: #C7D2FE; color: #3730A3; }}
    .info-card.amber .info-highlight {{ border-color: #FCD34D; color: #B45309; }}
    .guardrail-box {{ background: #FFFBEB; border: 1px solid #F59E0B; border-left: 4px solid #D97706; border-radius: 6px; padding: 6.5px 10px; margin-bottom: 8px; font-size: 9px; color: #78350F; line-height: 1.32; }}
    .guardrail-box strong {{ color: #92400E; }}
    .guardrail-lead {{ margin-bottom: 3px; }}
    .guardrail-list {{ margin: 0; padding-left: 14px; }}
    .guardrail-list li {{ margin-bottom: 2px; }}
    .guardrail-list li:last-child {{ margin-bottom: 0; }}
    .steps-list {{ display: flex; flex-direction: column; gap: 6.5px; }}
    .step-item {{ display: flex; gap: 9px; align-items: flex-start; background: var(--bg-neutral); border: 1px solid var(--border); border-radius: 6px; padding: 6.5px 9px; }}
    .step-num {{ width: 20px; height: 20px; border-radius: 50%; background: var(--primary); color: #FFFFFF; font-size: 10px; font-weight: 800; display: flex; align-items: center; justify-content: center; flex-shrink: 0; margin-top: 1px; }}
    .step-text {{ font-size: 9.7px; line-height: 1.38; color: var(--text); }}
    .step-text strong {{ color: var(--primary); }}
    .footer {{ border-top: 1px solid var(--border); padding-top: 6px; margin-top: 6px; display: flex; justify-content: space-between; align-items: center; font-size: 8.6px; color: var(--text-light); gap: 10px; }}
    @media print {{
      html, body {{ background: #FFFFFF; }}
      .pages-container {{ padding: 0; gap: 0; }}
      .page {{ box-shadow: none; margin: 0; }}
    }}
  </style>
</head>
<body>
  <div class="pages-container">
    <section class="page">
      <div class="page-body">
        <header class="header">
          <div class="header-top">
            <div class="brand-block">
              <div class="brand-logo">{logo_html}</div>
              <div>
                <div class="brand-name">{_e(b.office_name)}</div>
                <div class="brand-sub">{_e(b.header_subtitle)}</div>
              </div>
            </div>
            {badge_container}
          </div>
          <div class="meta-strip">
            <span><strong>Cliente:</strong> {_e(inp.client_name)} ({_e(sector_label)} · {_e(inp.uf)})</span>
            <span><strong>{meta_decision_label}</strong> {_e(inp.decision_window)}</span>
            <span><strong>Base:</strong> {_e(inp.data_base_label)}</span>
          </div>
        </header>

        <div class="premises-bar">{premises_html}</div>

        <div class="verdict-card{' indifference' if calc.materiality.in_indifference_zone else ''}">
          <div class="verdict-eyebrow">{_e(ed.verdict_eyebrow)}</div>
          <div class="verdict-title">{_e(ed.verdict_title)}</div>
          <div class="verdict-desc">{_e(ed.verdict_desc)}</div>
        </div>

        <div class="kpi-grid">{''.join(kpi_cards_html)}</div>

        <div class="section-title">{comp_title}</div>
        <p class="section-intro">{comp_intro}</p>

        <table>
          <thead>{thead_html}</thead>
          <tbody>{''.join(tbody_rows)}</tbody>
        </table>

        <div class="table-note">
          <strong>{note_prefix}</strong> {_e(ed.table_note)}
        </div>

        {chart_html}
      </div>

      <footer class="footer">
        <span>{_e(b.footer_left)}</span>
        <span>Página 1 de 2 · Simulação baseada na LC 214/2025{f" · CBS saída {eff_cbs_str} (redutor -{inp.sector_reduction_pct}%)" if inp.sector_reduction_pct > 0 else f" e CBS {cbs_str}"}</span>
      </footer>
    </section>

    <section class="page">
      <div class="page-body">
        <header class="header" style="margin-bottom: 10px;">
          <div class="header-top">
            <div class="brand-block">
              <div class="brand-logo" style="width: 30px; height: 30px; font-size: 14px;">{logo_html}</div>
              <div>
                <div class="brand-name" style="font-size: 13.5px;">{_e(b.office_name)}</div>
                <div class="brand-sub" style="font-size: 10px;">{page2_sub}</div>
              </div>
            </div>
            <div class="badge-row">
              <span class="badge badge-lgpd">{_e(ed.page2_badge)}</span>
            </div>
          </div>
        </header>

        {''.join(page2_sections)}
      </div>

      <footer class="footer">
        <span><strong>Auditoria Técnica:</strong> {_e(ed.audit_footer)}</span>
        <span style="white-space: nowrap;">Página 2 de 2</span>
      </footer>
    </section>
  </div>
</body>
</html>
"""
