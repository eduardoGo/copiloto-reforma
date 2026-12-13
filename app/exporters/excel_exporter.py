"""Exportador de Planilha Excel Auditável com 5 abas via openpyxl."""

from __future__ import annotations

import io
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.models.dossie_state import DossieState


BRL_FMT = '[$-416]R$ #,##0.00'
PCT_FMT = '[$-416]0.0%'


def _style_header(ws, hex_color: str = "0F2942") -> None:
    clean = hex_color.lstrip("#")
    fill = PatternFill(start_color=clean, end_color=clean, fill_type="solid")
    font = Font(color="FFFFFF", bold=True, size=10)
    for cell in ws[1]:
        cell.fill = fill
        cell.font = font
        cell.alignment = Alignment(vertical="center", horizontal="left", wrap_text=True)
    ws.row_dimensions[1].height = 24


def _autofit(ws, max_width: int = 52) -> None:
    for col in ws.columns:
        max_len = 0
        col_letter = get_column_letter(col[0].column)
        for cell in col:
            val_str = str(cell.value or "")
            max_len = max(max_len, len(val_str))
        ws.column_dimensions[col_letter].width = min(max_width, max(12, max_len + 4))


def export_dossier_excel(state: DossieState) -> bytes:
    """Gera pasta .xlsx auditável com 5 abas e memória completa de cálculo."""
    wb = Workbook()
    primary_hex = state.branding.primary_color
    inp = state.inputs
    calc = state.calculated

    sector_display = {"servicos": "Serviços", "comercio": "Comércio", "industria": "Indústria"}.get(
        inp.sector, inp.sector
    )
    hide_fator_r = inp.sector == "comercio" and inp.annual_revenue > 4_800_000.0
    payroll_obs = (
        "Folha anual (Fator R não aplicável)"
        if hide_fator_r
        else f"Fator R = {calc.fator_r * 100:.1f}%".replace(".", ",")
    )
    cmv_simples_pct = f"{inp.cmv_simples_share * 100:.0f}% Simples Nacional"
    cbs_pct_str = f"{inp.cbs_rate_2027 * 100:.1f}%".replace(".", ",")
    iva_pct_str = f"{inp.iva_rate_2033 * 100:.1f}%".replace(".", ",")

    # 1. Resumo_Executivo
    ws1 = wb.active
    ws1.title = "Resumo_Executivo"
    ws1.append(["Campo", "Valor", "Observação"])
    rows_s1 = [
        ("Escritório (White-Label)", state.branding.office_name, state.branding.header_subtitle),
        ("Cliente", inp.client_name, f"UF: {inp.uf} | Setor: {sector_display}"),
        ("CNPJ", inp.cnpj, "Anonimização ativa (LGPD)" if inp.anonymization_active else "Modo nominal"),
        ("Regime Recomendado (2027)", calc.recommended_regime_label, state.editorial.verdict_title),
        ("Confiabilidade dos Dados", calc.reliability_score_pct / 100.0, calc.reliability_note or "Base consistente"),
        ("Faturamento Anual Base", inp.annual_revenue, inp.data_base_label),
        ("Folha + Pró-labore Anual", inp.annual_payroll, payroll_obs),
        ("CMV / Compras com NF", inp.cmv_total + inp.purchases_with_nf, cmv_simples_pct),
        ("OFX Elegível Ativo (Sem NF)", calc.ofx_summary.eligible_total_annual, "Despesas sem documento vinculado"),
        ("Crédito OFX Estimado (2027)", calc.ofx_summary.credit_2027_annual, f"Alíquota CBS {cbs_pct_str}"),
        ("Crédito OFX Estimado (2033)", calc.ofx_summary.credit_2033_annual, f"Alíquota IVA {iva_pct_str}"),
        ("Capital de Giro Split Payment", calc.split_payment.estimated_working_capital, f"Float médio de {inp.split_payment_float_days} dias (piloto 2027 / obrig. 2028)"),
    ]
    for r in rows_s1:
        ws1.append(list(r))
    _style_header(ws1, primary_hex)
    for idx in range(2, ws1.max_row + 1):
        val = ws1.cell(idx, 2).value
        if isinstance(val, float) and val <= 1.0:
            ws1.cell(idx, 2).number_format = PCT_FMT
        elif isinstance(val, (int, float)):
            ws1.cell(idx, 2).number_format = BRL_FMT
    _autofit(ws1)

    # 2. Memoria_Calculo
    ws2 = wb.create_sheet("Memoria_Calculo")
    ws2.append(["Regime / Cenário", "2026 (Atual)", "2027 (CBS 10,5%)", "2029 (Início IBS)", "2033 (IVA 27%)", "Recomendado", "Observação"])
    for row in calc.regime_rows:
        if row.is_ineligible:
            ws2.append([row.label, None, None, None, None, "Não", row.ineligible_reason])
            continue
        rec_excel = (
            "Sim (Custo-Benefício)"
            if (row.is_recommended and calc.materiality.in_indifference_zone)
            else ("Sim" if row.is_recommended else "Não")
        )
        obs_excel = row.materiality_note or row.credit_to_b2b_label or row.year_2027.sublabel or ""
        ws2.append([
            row.label,
            row.year_2026.amount,
            row.year_2027.amount,
            row.year_2029.amount,
            row.year_2033.amount,
            rec_excel,
            obs_excel,
        ])
    _style_header(ws2, primary_hex)
    for r_idx in range(2, ws2.max_row + 1):
        for c_idx in (2, 3, 4, 5):
            if ws2.cell(r_idx, c_idx).value is not None:
                ws2.cell(r_idx, c_idx).number_format = BRL_FMT
    _autofit(ws2)

    # 3. Auditoria_OFX
    ws3 = wb.create_sheet("Auditoria_OFX")
    ws3.append([
        "ID", "Data", "Descrição no Extrato", "Padrão", "Grupo",
        "Valor Anualizado", "Status", "Ativo no Dossiê", "Crédito 2027", "Crédito 2033", "Justificativa Legal"
    ])
    for item in inp.ofx_items:
        factor = getattr(item, "credit_rate_factor", 1.0)
        c27 = round(item.annual_amount * inp.cbs_rate_2027 * factor, 2) if item.active else 0.0
        c33 = round(item.annual_amount * inp.iva_rate_2033 * factor, 2) if item.active else 0.0
        reason_text = (
            f"{item.legal_reason} | Obs. contador: {item.accountant_note}"
            if item.accountant_note
            else item.legal_reason
        )
        ws3.append([
            item.id,
            item.date,
            item.raw_description,
            item.pattern_tag,
            item.group_label,
            item.annual_amount,
            item.status,
            "Sim" if item.active else "Não",
            c27,
            c33,
            reason_text,
        ])
    _style_header(ws3, primary_hex)
    for r_idx in range(2, ws3.max_row + 1):
        for c_idx in (6, 9, 10):
            ws3.cell(r_idx, c_idx).number_format = BRL_FMT
    _autofit(ws3)

    # 4. Fornecedores_Simples
    ws4 = wb.create_sheet("Fornecedores_Simples")
    ws4.append(["CNPJ (Mascarado)", "Fornecedor (CRT=1)", "Compras Anuais", "Qtd XMLs", "Crédito Simples 2027", "Gap vs Regime Regular (2027)"])
    for sup in inp.simples_suppliers:
        ws4.append([
            sup.cnpj_masked,
            sup.supplier_name,
            sup.annual_purchases,
            sup.xml_count,
            sup.credit_rate_2027,
            sup.credit_gap_2027,
        ])
    _style_header(ws4, primary_hex)
    for r_idx in range(2, ws4.max_row + 1):
        ws4.cell(r_idx, 3).number_format = BRL_FMT
        ws4.cell(r_idx, 5).number_format = PCT_FMT
        ws4.cell(r_idx, 6).number_format = BRL_FMT
    _autofit(ws4)

    # 5. Excecoes_ST
    ws5 = wb.create_sheet("Excecoes_ST")
    ws5.append(["Chave XML", "Data", "NCM", "CFOP", "CST/CSOSN", "Produto / Serviço", "Valor Operação", "ICMS-ST Destacado", "Nota de Conferência"])
    if not inp.icms_st_exceptions:
        ws5.append(["—", "—", "—", "—", "—", "Nenhuma operação com histórico de ICMS-ST sinalizada", 0.0, 0.0, "Confiabilidade sem ressalvas ST."])
    else:
        for exc in inp.icms_st_exceptions:
            ws5.append([
                exc.xml_key,
                exc.issue_date,
                exc.ncm,
                exc.cfop,
                exc.cst,
                exc.product_desc,
                exc.value,
                exc.icms_st_value,
                exc.note,
            ])
    _style_header(ws5, primary_hex)
    for r_idx in range(2, ws5.max_row + 1):
        ws5.cell(r_idx, 7).number_format = BRL_FMT
        ws5.cell(r_idx, 8).number_format = BRL_FMT
    _autofit(ws5)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
