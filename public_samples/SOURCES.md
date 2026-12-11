# Fontes Públicas de Arquivos Fiscais e Bancários Brasileiros (`public_samples/`)

Todos os arquivos desta pasta foram obtidos de repositórios públicos open-source brasileiros no GitHub (exemplos técnicos, ambientes de homologação SEFAZ e suítes de testes de parsers). Nenhum dado privado foi coletado.

## Documentos Fiscais XML (`public_samples/xml/`)

| Arquivo | Origem Pública | Tipo & Cenário Exercitado |
|---|---|---|
| `akretion_procNFe_v400.xml` | `akretion/nfelib` | NF-e v4.00 real, emitente **Simples Nacional (`CRT=1`)** |
| `spedda_mod55_simples_5itens.xml` | `nfephp-org/sped-da` | NF-e mod. 55 com 5 itens (`CRT=1`), destinatário CNPJ `99999999000191` |
| `spedda_mod55_veiculo_icms_st.xml` | `nfephp-org/sped-da` | NF-e mod. 55 (`CRT=3`), item com **ICMS-ST (`CST=60`)** |
| `nfephp_microline_csosn500_st.xml` | `nfephp-org/nfephp` | NF-e `CRT=1` com **ICMS-ST (`CSOSN=500`)** |
| `spednfe_fimatec_regular.xml` | `nfephp-org/sped-nfe` | NF-e `CRT=3` (Regime Regular) de R$ 19.466,30 |
| `nfephp_cte_frete.xml` | `nfephp-org/nfephp` | **CT-e mod. 57 real** de transporte rodoviário (R$ 1.118,35) |
| `spedda_evento_cce.xml` | `nfephp-org/sped-da` | Evento Carta de Correção (`procEventoNFe`) — valida skip seguro |

## Extratos Bancários OFX (`public_samples/ofx/`)

| Arquivo | Origem Pública | Banco & Cenário Exercitado |
|---|---|---|
| `bb_t2tierp_extrato.ofx` | `alberteije/T2TiERP-1-Delphi` | Banco do Brasil (`CHARSET:1252`), 11 lançamentos com acentuação PT-BR |
| `bb_ofxsharp.ofx` | `afonsof/OfxSharp` | Banco do Brasil SGML (`CHARSET:1252`) |
| `itau_ofxsharp.ofx` | `afonsof/OfxSharp` | Itaú SGML (`RSHOP`, `SISDEB`, `REND PAGO APLIC AUT`) |
| `santander_ofxsharp.ofx` | `afonsof/OfxSharp` | Santander SGML (`DEBITO VISA ELECTRON BRASIL`, cheque) |
