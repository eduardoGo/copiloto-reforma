# Copiloto Contábil — Reforma Tributária (MVP v0)

Plataforma consultiva *white-label* para escritórios contábeis simularem o impacto da Reforma Tributária (**LC 214/2025**) em empresas brasileiras, cruzarem extratos bancários (**OFX/CSV**) contra notas fiscais (**XML NF-e/NFS-e**) e entregarem **dossiês executivos de 2 páginas A4** + **Planilha Excel Auditável** sem jargão contábil.

## O que está pronto nesta base técnica (v0)

- **Contrato único auditável (`dossie_state.json`)** em 4 camadas separadas:
  1. `branding`: logo, nome, paleta e rodapé do escritório (*white-label*).
  2. `inputs`: dados da empresa, lista auditável de lançamentos OFX e exceções ICMS-ST.
  3. `calculated`: saída **100% determinística** do motor Python (somente leitura pela UI e pela IA).
  4. `editorial`: textos-chave com limites rígidos de caracteres e toggles liga/desliga que garantem layout fixo em 2 páginas A4.
- **Motor Tributário Determinístico (`app/engine/tax_engine.py`)**: simula Simples Padrão, Simples Híbrido (só XMLs e c/ OFX), Lucro Presumido e Lucro Real de **2026 a 2033**, incluindo Fator R (Anexo III vs. V), teto de R$ 4,8M, Cola Comercial de *Preço Líquido B2B*, impacto de fornecedores no Simples e alerta de caixa do *Split Payment*.
- **Parsers e Reconciliação (`app/parsers/`, `app/engine/ofx_reconciler.py`)**: lê XMLs NF-e/NFS-e e extratos OFX 1.x/2.x/CSV, casa pagamentos já cobertos por NF-e (evitando dupla contagem), isola automaticamente NCMs com ICMS-ST para revisão e classifica créditos elegíveis vs. descartes legais.
- **Exportadores (`app/exporters/`)**:
  - **PDF A4 (2 páginas exatas)** renderizado via Playwright Chromium headless.
  - **Excel Auditável (5 abas)** via `openpyxl`: `Resumo_Executivo`, `Memoria_Calculo`, `Auditoria_OFX`, `Fornecedores_Simples`, `Excecoes_ST`.
- **Copiloto do Dossiê com *Tool Calling* + LGPD (`app/ai/`)**:
  - Skills versionadas em Markdown (`app/ai/skills/`) para revisão com contador QA.
  - Camada reversível `LgpdAnonymizer` antes de chamar provedor externo.
  - Funciona 100% offline com **Motor Local Determinístico** ou conectado via `GEMINI_API_KEY` / `OPENAI_API_KEY`.

## Como rodar localmente

```bash
cd /home/antigravity/copiloto-reforma
.venv/bin/python -m uvicorn app.main:app --reload --port 8000
```

Depois abra `http://localhost:8000` no navegador.

### Opcional: ativar LLM externo no Copiloto

```bash
export GEMINI_API_KEY="sua-chave"
# ou
export OPENAI_API_KEY="sua-chave"
```

Sem nenhuma chave configurada, o Copiloto usa automaticamente o **Motor Local Determinístico** com as mesmas 6 ferramentas de auditoria e recálculo em `app/ai/tools.py`.

## Rodar a suíte de testes

```bash
cd /home/antigravity/copiloto-reforma
.venv/bin/pytest -v
```
