# Skill: Regras da Reforma Tributária (LC 214/2025) e Regimes

## Premissas Legais do Motor
1. **Cronograma de transição simulado no MVP:**
   - **2026:** Ano-teste com PIS/COFINS atuais + ICMS/ISS integrais (Lucro Presumido: 3,65% cumulativo; Lucro Real: 9,25% não cumulativo; Simples Nacional: DAS regular).
   - **2027:** Entra CBS cheia de referência (**10,5%**, estimativa Senado dez/2026) extinguindo PIS/COFINS, mantendo ICMS/ISS a 100%.
   - **2029:** Início da transição estadual/municipal — **10% de redução de ICMS/ISS** e entrada proporcional de **IBS (1,65%)**.
   - **2033:** IVA Dual pleno (**27,0%**) com extinção total de ICMS e ISS.

2. **Simples Nacional Padrão vs. Simples Híbrido (LC 214/2025):**
   - Teto legal do Simples: **R$ 4,80 milhões/ano**. Acima disso, empresa é inelegível.
   - **Simples Padrão ("por dentro"):** mantém DAS único; transfere crédito ao cliente B2B apenas sobre a parcela de PIS/COFINS dentro do DAS (~2,19% em serviços Anexo III; ~2,2% no comércio em 2027).
   - **Simples Híbrido ("por fora"):** CBS/IBS sai do DAS e incide sobre o faturamento líquido dos créditos de insumos com NF. Para empresas de serviços com folha alta (Fator R >= 28%), folha **não gera crédito** de CBS/IBS — migrar no susto pode elevar fortemente a carga.

3. **Lucro Presumido vs. Lucro Real na Reforma:**
   - A partir de 2027, ambos entram na **mesma regra não cumulativa da CBS/IBS**.
   - A vantagem do Lucro Real passa a depender de: (a) margem real ser menor que a margem presumida do IRPJ/CSLL (8%/12% comércio; 32% serviços) e (b) formalização de créditos em compras e despesas operacionais (OFX).

4. **Split Payment e Fluxo de Caixa:**
   - Previsto para ganhar escala no 2º semestre de 2027: a parcela de imposto é retida na liquidação financeira (Pix/TED/boleto), reduzindo o *float* de caixa de ~30 dias.

5. **Guardrail de ICMS-ST:**
   - NCMs sujeitos à Substituição Tributária (CST 10/30/60/70, CSOSN 500, CFOPs 5401-5405/6401-6404) devem ser isolados na aba `Excecoes_ST` para apuração de estoque de abertura em 31/12/2026 antes de decisão definitiva.
