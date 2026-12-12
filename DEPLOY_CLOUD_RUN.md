# Deploy no Google Cloud Run (Beta Fechado 48h)

Guia rápido para colocar a plataforma no ar com custo prático de **R$ 0/mês** no nível gratuito do Cloud Run.

## 1. Gere um segredo único (uma única vez)
```bash
python3 -c "import secrets; print(secrets.token_urlsafe(24))"
```
Guarde esse valor como `BETA_TOKEN_SECRET` (você não precisa fazer novo deploy para criar códigos novos para cada contador).

## 2. Suba para o Google Cloud Run (São Paulo)
Dentro da pasta `copiloto-reforma`, execute com a Google Cloud CLI (`gcloud`):

```bash
gcloud run deploy copiloto-reforma \
  --source . \
  --region southamerica-east1 \
  --memory 2Gi \
  --cpu 1 \
  --min-instances 0 \
  --max-instances 2 \
  --timeout 120 \
  --allow-unauthenticated \
  --set-env-vars "BETA_TOKEN_SECRET=SEU_SEGREDO_AQUI,GEMINI_API_KEY=SUA_CHAVE_GEMINI_OPCIONAL"
```

> **Por que `--memory 2Gi` e `--min-instances 0`?** O exportador de PDF usa Chromium headless (que precisa de 1–2 GB na hora de gerar o PDF), e `min-instances 0` desliga o container quando ninguém está usando para manter dentro da faixa gratuita.

## 3. Gere códigos exclusivos de 48h na hora (sem novo deploy)
Sempre que um contador responder no LinkedIn topando testar, rode localmente:

```bash
BETA_TOKEN_SECRET="SEU_SEGREDO_AQUI" python3 scripts/gerar_codigo_beta.py MARINA --url "https://SEU-SERVICO.run.app"
```

O script valida a assinatura por 48h e imprime o código + a mensagem pronta para colar no chat.

## 4. Revogar um código ou usar domínio próprio (opcional)
- **Revogar algum código específico:** atualize `BETA_REVOKED_CODES="CODIGO1,CODIGO2"` nas variáveis do Cloud Run.
- **Domínio `.com.br` (opcional):** se quiser trocar o endereço `.run.app` depois, basta mapear um domínio no Cloud Run (*Integrations / Custom Domains*).
