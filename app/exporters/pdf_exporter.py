"""Exportador PDF A4 (exatamente 2 páginas sem overflow) usando Playwright Chromium headless."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import re

from playwright.async_api import async_playwright
from playwright.sync_api import sync_playwright

from app.exporters.html_renderer import render_dossier_html
from app.models.dossie_state import DossieState


@dataclass
class PdfPageDiagnostic:
    page_index: int
    scroll_h: int
    client_h: int
    scroll_w: int
    client_w: int


@dataclass
class PdfExportResult:
    pdf_bytes: bytes
    pdf_pages: int
    diagnostics: list[PdfPageDiagnostic]


def count_pdf_pages(pdf_bytes: bytes) -> int:
    counts = re.findall(rb"/Type\s*/Pages\b.*?/Count\s+(\d+)", pdf_bytes, flags=re.DOTALL)
    if counts:
        return max(int(c) for c in counts)
    pages = re.findall(rb"/Type\s*/Page\b(?!s)", pdf_bytes)
    return len(pages)


def _render_sync_worker(html_content: str) -> PdfExportResult:
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
        )
        try:
            context = browser.new_context(viewport={"width": 1240, "height": 1754}, device_scale_factor=1.5)
            page = context.new_page()
            page.set_content(html_content, wait_until="load")
            pdf_bytes = page.pdf(format="A4", print_background=True, prefer_css_page_size=True)
            page.emulate_media(media="print")

            loc_pages = page.locator("section.page")
            count = loc_pages.count()
            diagnostics: list[PdfPageDiagnostic] = []
            for idx in range(count):
                dims = loc_pages.nth(idx).evaluate(
                    "el => ({scrollH: el.scrollHeight, clientH: el.clientHeight, scrollW: el.scrollWidth, clientW: el.clientWidth})"
                )
                diagnostics.append(
                    PdfPageDiagnostic(
                        page_index=idx + 1,
                        scroll_h=int(dims["scrollH"]),
                        client_h=int(dims["clientH"]),
                        scroll_w=int(dims["scrollW"]),
                        client_w=int(dims["clientW"]),
                    )
                )
            context.close()
        finally:
            browser.close()

    pdf_pages = count_pdf_pages(pdf_bytes)
    return PdfExportResult(pdf_bytes=pdf_bytes, pdf_pages=pdf_pages, diagnostics=diagnostics)


def export_dossier_pdf(state: DossieState) -> PdfExportResult:
    """Versão síncrona segura (despacha para thread separada se chamada dentro de loop asyncio)."""
    html_content = render_dossier_html(state)
    try:
        asyncio.get_running_loop()
        in_running_loop = True
    except RuntimeError:
        in_running_loop = False

    if in_running_loop:
        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(_render_sync_worker, html_content).result()
    return _render_sync_worker(html_content)


async def export_dossier_pdf_async(state: DossieState) -> PdfExportResult:
    """Versão assíncrona nativa para rotas FastAPI."""
    html_content = render_dossier_html(state)
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
        )
        try:
            context = await browser.new_context(viewport={"width": 1240, "height": 1754}, device_scale_factor=1.5)
            page = await context.new_page()
            await page.set_content(html_content, wait_until="load")
            pdf_bytes = await page.pdf(format="A4", print_background=True, prefer_css_page_size=True)
            await page.emulate_media(media="print")

            loc_pages = page.locator("section.page")
            count = await loc_pages.count()
            diagnostics: list[PdfPageDiagnostic] = []
            for idx in range(count):
                dims = await loc_pages.nth(idx).evaluate(
                    "el => ({scrollH: el.scrollHeight, clientH: el.clientHeight, scrollW: el.scrollWidth, clientW: el.clientWidth})"
                )
                diagnostics.append(
                    PdfPageDiagnostic(
                        page_index=idx + 1,
                        scroll_h=int(dims["scrollH"]),
                        client_h=int(dims["clientH"]),
                        scroll_w=int(dims["scrollW"]),
                        client_w=int(dims["clientW"]),
                    )
                )
            await context.close()
        finally:
            await browser.close()

    pdf_pages = count_pdf_pages(pdf_bytes)
    return PdfExportResult(pdf_bytes=pdf_bytes, pdf_pages=pdf_pages, diagnostics=diagnostics)
