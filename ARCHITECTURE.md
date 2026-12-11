# Arquitetura Técnica — `copiloto-reforma`

## Princípio Central: IA nunca faz matemática tributária

Toda simulação, soma de créditos OFX, cálculo de Fator R, comparação entre regimes e projeção de fluxo de caixa acontece exclusivamente em funções puras Python (`app/engine/tax_engine.py`). O módulo de IA (`app/ai/`) apenas lê e aciona ferramentas determinísticas (`app/ai/tools.py`) sobre o estado estruturado do dossiê.

## Fluxo de Dados (End-to-End)

```text
  XMLs (NF-e / NFS-e) + Extrato (OFX / CSV) + Premissas
                          │
                          ▼
        [ Parsers: xml_nfe.py + ofx_parser.py ]
                          │
                          ▼
        [ Reconciliador: ofx_reconciler.py ]
         (deduplica XMLs, isola ICMS-ST, classifica OFX)
                          │
                          ▼
        [ Motor Determinístico: tax_engine.py ]
                          │
                          ▼
            ┌─── dossie_state.json (SQLite) ───┐
            │ 1. branding (white-label)        │
            │ 2. inputs   (auditável)          │
            │ 3. calculated (somente leitura)  │
            │ 4. editorial (trava de 2 págs)   │
            └──────┬───────────────┬───────────┘
                   │               │
       ┌───────────▼──┐        ┌───▼─────────────────────────┐
       │ Exportadores │        │ Copiloto + LGPD Anonymizer  │
       │ • HTML/SVG   │        │ • Skills (.md auditáveis)   │
       │ • PDF A4 (2p)│        │ • 6 Tools sobre state/motor │
       │ • Excel (5ab)│        │ • Gemini/OpenAI ou Local    │
       └──────────────┘        └─────────────────────────────┘
```

## As 4 Camadas do `dossie_state.json`

1. **`branding` (`OfficeBranding`)**: configura uma vez por escritório contábil e pode ser salvo como padrão no SQLite (`default_branding`).
2. **`inputs` (`DossieInputs`)**: guarda faturamento, folha, CMV, alíquotas de referência, status individual (`active`) de cada despesa OFX, fornecedores do Simples (`CRT=1`) e itens sinalizados com ICMS-ST.
3. **`calculated` (`CalculatedDossier`)**: recalculado integralmente por `calculate_dossier(inputs)` sempre que há upload, clique em checkbox OFX ou comando *tool calling* no chat. Garante coerência absoluta entre KPIs, tabela comparativa, gráfico SVG, PDF e planilha Excel.
4. **`editorial` (`EditorialConfig`)**: versão 80/20 de customização para o contador editar textos narrativos (com validação `max_length` no Pydantic para jamais vazar para a página 3) e ligar/desligar blocos opcionais na página 2.

## Segurança e LGPD

Antes de enviar qualquer resumo do dossiê para provedores externos (`GEMINI_API_KEY` ou `OPENAI_API_KEY`), `app/core/privacy.py` (`LgpdAnonymizer`) substitui razão social, CNPJ, CPF, nomes de fornecedores e referências de conta bancária por tokens reversíveis (`[CLIENTE_ANON]`, `[CNPJ_CLIENTE]`, `[FORNECEDOR_01]`), restaurando os nomes originais apenas localmente ao exibir a resposta ao contador.
