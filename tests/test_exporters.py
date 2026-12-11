"""Testes dos exportadores HTML, PDF (2 páginas exatas A4 via Playwright) e Excel (5 abas)."""

from __future__ import annotations

import io
from openpyxl import load_workbook

from app.engine.demos import build_demo_caso1, build_demo_caso2
from app.exporters.excel_exporter import export_dossier_excel
from app.exporters.html_renderer import render_dossier_html
from app.exporters.pdf_exporter import export_dossier_pdf


def test_html_renderer_aplica_branding_e_escapa_html():
    state = build_demo_caso1()
    state.branding.office_name = "Contábil <Teste> & Co"
    state.branding.primary_color = "#112233"
    html_out = render_dossier_html(state)
    assert "Contábil &lt;Teste&gt; &amp; Co" in html_out
    assert "--primary: #112233;" in html_out


def test_pdf_caso1_e_caso2_tem_2_paginas_e_zero_overflow():
    for builder in (build_demo_caso1, build_demo_caso2):
        state = builder()
        res = export_dossier_pdf(state)
        assert res.pdf_bytes.startswith(b"%PDF-")
        assert res.pdf_pages == 2
        assert len(res.pdf_bytes) > 20_000
        assert len(res.diagnostics) == 2
        for diag in res.diagnostics:
            assert diag.scroll_h == diag.client_h
            assert diag.scroll_w == diag.client_w


def test_pdf_respeita_toggles_de_blocos_pagina2():
    state = build_demo_caso1()
    state.editorial.blocks.show_b2b_pricing = False
    html_out = render_dossier_html(state)
    assert 'Cola Comercial' not in html_out
    res = export_dossier_pdf(state)
    assert res.pdf_pages == 2
    assert all(d.scroll_h == d.client_h for d in res.diagnostics)


def test_excel_5_abas_populadas():
    state = build_demo_caso2()
    xlsx_bytes = export_dossier_excel(state)
    wb = load_workbook(io.BytesIO(xlsx_bytes))
    assert wb.sheetnames == [
        "Resumo_Executivo",
        "Memoria_Calculo",
        "Auditoria_OFX",
        "Fornecedores_Simples",
        "Excecoes_ST",
    ]
    assert wb["Resumo_Executivo"].max_row >= 10
    assert wb["Memoria_Calculo"].max_row >= 5
    assert wb["Auditoria_OFX"].max_row >= 5
    assert wb["Fornecedores_Simples"].max_row == 5
    assert wb["Excecoes_ST"].max_row == 3
