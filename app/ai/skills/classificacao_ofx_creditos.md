# Skill: Classificação Auditável de Lançamentos Bancários (OFX × XML)

## Regra de Ouro: Evitar Dupla Contagem
- Todo débito bancário no OFX que já possua Nota Fiscal de entrada conciliada (`status = conciliado_xml`, janela ±7 dias e ±R$ 1,50) **não** pode ser somado novamente como "crédito extra do OFX".

## Critérios de Elegibilidade (Potencial Crédito CBS/IBS mediante exigência de NF)
1. **Elegíveis (crédito integral se formalizados com NF-e / CT-e / NFS-e):**
   - Aluguel comercial e condomínio pago a **Pessoa Jurídica / Imobiliária** (atenção: aluguel pago a **Pessoa Física não gera crédito** — se o contador sinalizar que é PF, desativar imediatamente no motor).
   - Softwares, SaaS, infraestrutura Cloud, licenças e ERP essenciais à operação.
   - Anúncios, tráfego pago, agências de marketing B2B.
   - Fretes terceirizados e logística (mediante exigência de **CT-e**).
   - Manutenção de frota, empilhadeiras, peças, equipamentos de TI e prestadores de serviço PJ ligados à atividade.

2. **Descartados Automaticamente por Lei (nunca geram crédito):**
   - Folha CLT, salários, pró-labore, FGTS, INSS.
   - Distribuição de lucros aos sócios e movimentações entre contas de mesma titularidade.
   - Guias tributárias (DAS, DARF, IPTU, IPVA) e tarifas financeiras/IOF.
   - Gastos pessoais, restaurantes, bares e itens de uso/consumo pessoal (art. 57 LC 214/2025).

3. **Itens em Revisão (`status = revisao`):**
   - Começam **desativados (`active = False`)** por segurança conservadora até o contador confirmar a natureza operacional e exigir documento fiscal.
