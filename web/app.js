let currentState = null;
let previewShadowRoot = null;
let currentZoomMode = "fit";

const el = (id) => document.getElementById(id);

const TOOL_LABELS = {
  consultar_auditoria_ofx: "Extrato conferido",
  consultar_excecoes_st: "ICMS-ST verificado",
  simular_e_se: "Simulação",
  alterar_item_ofx_e_recalcular: "Relatório recalculado",
  atualizar_editorial: "Texto atualizado",
  gerar_resumo_whatsapp: "Mensagem pronta",
};

function fmtBRL(value) {
  const rounded = Math.round(Number(value || 0));
  return "R$ " + rounded.toLocaleString("pt-BR");
}

function setStatus(text) {
  el("statusBar").textContent = text;
}

function esc(value) {
  const div = document.createElement("div");
  div.textContent = String(value ?? "");
  return div.innerHTML;
}

async function apiJson(url, options = {}) {
  const resp = await fetch(url, options);
  if (!resp.ok) {
    let detail = `Erro ${resp.status}`;
    try {
      const data = await resp.json();
      detail = data.detail || detail;
    } catch {}
    throw new Error(detail);
  }
  return resp.json();
}

async function downloadBlob(url, fallbackFilename) {
  try {
    setStatus(`Preparando arquivo ${fallbackFilename}...`);
    const resp = await fetch(url);
    if (!resp.ok) throw new Error(`Falha ao gerar arquivo (${resp.status})`);
    const blob = await resp.blob();
    const disp = resp.headers.get("content-disposition") || "";
    const match = disp.match(/filename="([^"]+)"/i);
    const filename = match ? match[1] : fallbackFilename;
    const objUrl = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = objUrl;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(objUrl), 2500);
    setStatus(`Arquivo ${filename} baixado.`);
  } catch (err) {
    alert(err.message);
    setStatus("Não foi possível baixar o arquivo.");
  }
}

function applyPreviewScale() {
  const stage = el("previewStage");
  const wrap = el("previewScaleWrap");
  const host = el("previewShadowHost");
  if (!stage || !wrap || !host || !previewShadowRoot) return;
  const pagesBox = previewShadowRoot.querySelector(".pages-container");
  if (!pagesBox) return;

  // Mede tamanho natural do relatório antes de aplicar escala
  const rawWidth = Math.max(pagesBox.scrollWidth || 822, 822);
  const rawHeight = pagesBox.scrollHeight || 2280;
  const available = Math.max(360, stage.clientWidth - 28);
  const scale = currentZoomMode === "100" ? 1.0 : Math.min(1.0, available / rawWidth);

  host.style.width = `${rawWidth}px`;
  host.style.transform = `scale(${scale.toFixed(4)})`;
  wrap.style.width = `${Math.round(rawWidth * scale)}px`;
  wrap.style.height = `${Math.round(rawHeight * scale)}px`;
}

async function reloadPreview() {
  if (!currentState) return;
  el("previewMeta").textContent = `${currentState.inputs.client_name} · ${currentState.calculated.recommended_regime_label}`;
  try {
    const resp = await fetch(`/api/dossiers/${currentState.id}/preview.html?t=${Date.now()}`);
    if (!resp.ok) throw new Error(`Erro ao carregar visualização (${resp.status})`);
    const htmlText = await resp.text();
    const doc = new DOMParser().parseFromString(htmlText, "text/html");
    const styleEl = doc.querySelector("style");
    const pagesEl = doc.querySelector(".pages-container");
    const host = el("previewShadowHost");
    if (!previewShadowRoot) {
      previewShadowRoot = host.attachShadow({ mode: "open" });
    }
    previewShadowRoot.innerHTML = "";
    if (styleEl) previewShadowRoot.appendChild(styleEl.cloneNode(true));
    if (pagesEl) previewShadowRoot.appendChild(pagesEl.cloneNode(true));
    requestAnimationFrame(() => applyPreviewScale());
  } catch (err) {
    setStatus(`Erro na visualização: ${err.message}`);
  }
}

function updateCharCounter(inputEl, counterId, maxLen) {
  el(counterId).textContent = `${inputEl.value.length}/${maxLen}`;
}

function syncClientSelect(state) {
  const sel = el("clientSelect");
  if (state.id === "demo_caso1_simples") {
    sel.value = "demo:caso1";
    return;
  }
  if (state.id === "demo_caso2_presumido") {
    sel.value = "demo:caso2";
    return;
  }
  const optVal = `id:${state.id}`;
  let existing = Array.from(sel.options).find((o) => o.value === optVal);
  if (!existing) {
    existing = document.createElement("option");
    existing.value = optVal;
    existing.textContent = `${state.inputs.client_name}`;
    sel.appendChild(existing);
  }
  sel.value = optVal;
}

async function sendOfxDecision(itemId, bodyPayload, onError) {
  setStatus("Recalculando relatório...");
  try {
    const updated = await apiJson(`/api/dossiers/${currentState.id}/ofx/${itemId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(bodyPayload),
    });
    renderStateToControls(updated);
    setStatus(`Relatório atualizado — Crédito 2027: ${fmtBRL(updated.calculated.ofx_summary.credit_2027_annual)}/ano`);
  } catch (err) {
    if (onError) onError();
    alert(err.message);
    setStatus("Não foi possível alterar este item.");
  }
}

function renderOfxGroups(state) {
  const list = el("ofxList");
  list.innerHTML = "";

  const included = [];
  const waiting = [];
  const discardedOrUnchecked = [];
  const matchedXml = [];

  for (const item of state.inputs.ofx_items) {
    if (item.status === "conciliado_xml") {
      matchedXml.push(item);
    } else if (item.active) {
      included.push(item);
    } else if (item.status === "revisao") {
      waiting.push(item);
    } else {
      discardedOrUnchecked.push(item);
    }
  }

  const addSection = (title, note, items, mode, badgeResolver) => {
    if (!items.length) return;
    const h = document.createElement("div");
    h.className = "ofx-group-title";
    h.textContent = `${title} (${items.length})`;
    list.appendChild(h);

    if (note) {
      const p = document.createElement("div");
      p.className = "ofx-group-note";
      p.textContent = note;
      list.appendChild(p);
    }

    for (const item of items) {
      const [badgeText, badgeCls] = badgeResolver(item);
      const card = document.createElement("div");
      card.className = `ofx-item ${item.active ? "" : "discarded"}`;
      const showCheckbox = mode === "checkbox";
      const showDecisionButtons = mode === "buttons";

      card.innerHTML = `
        <div class="ofx-item-top">
          <label class="ofx-item-label">
            ${showCheckbox ? `<input type="checkbox" ${item.active ? "checked" : ""} data-ofx-id="${esc(item.id)}" />` : ""}
            <span>${esc(item.group_label)}</span>
          </label>
          <span class="ofx-amount">${fmtBRL(item.annual_amount)}</span>
        </div>
        <div class="ofx-meta">
          <span class="ofx-status ${badgeCls}">${esc(badgeText)}</span>
          ${esc(item.legal_reason)}
        </div>
        ${
          showDecisionButtons
            ? `<div class="ofx-actions">
                 <button type="button" class="btn-ofx-confirm" data-ofx-action="confirmar">Confirmar c/ NF</button>
                 <button type="button" class="btn-ofx-discard" data-ofx-action="descartar">Descartar (R$ 0)</button>
               </div>`
            : ""
        }
      `;
      const chk = card.querySelector("input[type='checkbox']");
      if (chk) {
        chk.addEventListener("change", async (e) => {
          const checked = e.target.checked;
          const payload = checked ? { decision: "confirmar" } : { active: false };
          await sendOfxDecision(item.id, payload, () => {
            e.target.checked = !checked;
          });
        });
      }
      if (showDecisionButtons) {
        const btnConfirm = card.querySelector("[data-ofx-action='confirmar']");
        const btnDiscard = card.querySelector("[data-ofx-action='descartar']");
        if (btnConfirm) {
          btnConfirm.addEventListener("click", () => sendOfxDecision(item.id, { decision: "confirmar" }));
        }
        if (btnDiscard) {
          btnDiscard.addEventListener("click", () => sendOfxDecision(item.id, { decision: "descartar" }));
        }
      }
      list.appendChild(card);
    }
  };

  addSection("Incluídas no cálculo", "", included, "checkbox", (item) =>
    item.decision_source === "contador" || item.status !== "elegivel"
      ? ["Confirmada pelo contador", "manual"]
      : ["Elegível (regra geral)", "included"]
  );
  addSection(
    "Aguardando confirmação (R$ 0 no cálculo)",
    "Ainda não entram no total nem no PDF. Escolha confirmar ou descartar:",
    waiting,
    "buttons",
    () => ["Pendente · R$ 0 no cálculo", "review"]
  );
  addSection(
    "Fora do cálculo (R$ 0)",
    "Não geram crédito no relatório (regra geral ou descartadas por você):",
    discardedOrUnchecked,
    "checkbox",
    (item) => (item.status === "elegivel" ? ["Fora do cálculo (R$ 0)", "discarded"] : ["Descartada (R$ 0)", "discarded"])
  );
  addSection(
    "Já estão em Nota Fiscal",
    "Bloqueadas para não somar duas vezes:",
    matchedXml,
    "none",
    () => ["Já na Nota Fiscal · R$ 0 extra", "matched"]
  );
}

function renderStateToControls(state) {
  currentState = state;
  el("toggleLgpd").checked = Boolean(state.inputs.anonymization_active);
  syncClientSelect(state);

  el("ofxTotalDisplay").textContent = `${fmtBRL(state.calculated.ofx_summary.eligible_total_annual)}/ano`;
  el("ofxCredit27Display").textContent = `${fmtBRL(state.calculated.ofx_summary.credit_2027_annual)}/ano`;
  const pendingBanner = el("pendingAlertBanner");
  if (pendingBanner) {
    const pendN = state.calculated.ofx_summary.pending_item_count || 0;
    if (pendN > 0) {
      const pendTot = fmtBRL(state.calculated.ofx_summary.pending_total_annual);
      const pendC27 = fmtBRL(state.calculated.ofx_summary.pending_credit_2027_annual);
      pendingBanner.classList.remove("hidden");
      pendingBanner.innerHTML = `<strong>${pendN} itens pendentes (${pendTot}/ano) contam R$ 0 no relatório hoje.</strong> Confirmar com NF pode somar até <strong>+${pendC27}/ano</strong> em 2027.`;
    } else {
      pendingBanner.classList.add("hidden");
      pendingBanner.innerHTML = "";
    }
  }
  renderOfxGroups(state);

  // Branding
  el("inputOfficeName").value = state.branding.office_name;
  el("inputLogoInitials").value = state.branding.logo_initials;
  el("inputPrimaryColor").value = state.branding.primary_color;
  el("inputAccentColor").value = state.branding.accent_color;

  // Editorial & toggles
  el("inputVerdictTitle").value = state.editorial.verdict_title;
  el("inputVerdictDesc").value = state.editorial.verdict_desc;
  el("inputStep1Title").value = state.editorial.action_steps[0].title;
  el("inputStep1Body").value = state.editorial.action_steps[0].body;
  updateCharCounter(el("inputVerdictTitle"), "cntVerdictTitle", 110);
  updateCharCounter(el("inputVerdictDesc"), "cntVerdictDesc", 420);
  updateCharCounter(el("inputStep1Title"), "cntStep1Title", 95);
  updateCharCounter(el("inputStep1Body"), "cntStep1Body", 260);

  el("chkBlockOfx").checked = state.editorial.blocks.show_ofx_table;
  el("chkBlockB2B").checked = state.editorial.blocks.show_b2b_pricing;
  el("chkBlockSuppliers").checked = state.editorial.blocks.show_suppliers_and_split;
  el("chkBlockSt").checked = state.editorial.blocks.show_icms_st_guardrail;

  renderChatHistory(state.chat_history || []);
  reloadPreview();
}

function renderChatHistory(history) {
  const feed = el("chatFeed");
  feed.innerHTML = "";
  if (history.length === 0) {
    const welcome = document.createElement("div");
    welcome.className = "msg assistant";
    welcome.innerHTML = `<div class="msg-badges"><span class="tool-pill">Cálculo verificado</span></div>Oi! Posso explicar de onde veio cada número deste relatório, simular mudanças (como aluguel para pessoa física) ou criar o resumo de WhatsApp para você enviar ao cliente.`;
    feed.appendChild(welcome);
    return;
  }
  for (const msg of history) {
    const div = document.createElement("div");
    div.className = `msg ${msg.role}`;
    if (msg.role === "assistant") {
      const tools = (msg.tools_used || [])
        .map((t) => `<span class="tool-pill action">${esc(TOOL_LABELS[t] || t)}</span>`)
        .join("");
      div.innerHTML = `<div class="msg-badges"><span class="tool-pill">Cálculo verificado</span>${tools}</div>`;
      const txt = document.createElement("div");
      txt.innerHTML = esc(msg.content)
        .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
        .replace(/`([^`]+)`/g, '<code style="background:#e2e8f0;padding:1px 4px;border-radius:3px;font-size:11px;">$1</code>');
      div.appendChild(txt);
    } else {
      div.textContent = msg.content;
    }
    feed.appendChild(div);
  }
  feed.scrollTop = feed.scrollHeight;
}

async function loadDemo(caseId) {
  setStatus("Carregando exemplo...");
  const state = await apiJson(`/api/dossiers/demo/${caseId}`, { method: "POST" });
  renderStateToControls(state);
  setStatus(`Pronto · ${state.inputs.client_name}`);
}

async function loadDossierById(id) {
  setStatus("Carregando relatório...");
  const state = await apiJson(`/api/dossiers/${id}`);
  renderStateToControls(state);
  setStatus(`Pronto · ${state.inputs.client_name}`);
}

async function sendChatMessage(message) {
  if (!currentState || !message.trim()) return;
  const input = el("chatInput");
  input.value = "";
  setStatus("Consultando chat do relatório...");
  try {
    const data = await apiJson(`/api/dossiers/${currentState.id}/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message }),
    });
    renderStateToControls(data.state);
    setStatus(data.state_updated ? "Relatório recalculado e atualizado." : "Resposta pronta no chat.");
  } catch (err) {
    alert(err.message);
    setStatus("Erro ao enviar mensagem.");
  }
}

function bindEvents() {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn, .tab-content").forEach((x) => x.classList.remove("active"));
      btn.classList.add("active");
      el(`tab-${btn.dataset.tab}`).classList.add("active");
    });
  });

  el("clientSelect").addEventListener("change", (e) => {
    const val = e.target.value;
    if (val.startsWith("demo:")) {
      loadDemo(val.split(":")[1]);
    } else if (val.startsWith("id:")) {
      loadDossierById(val.split(":")[1]);
    }
  });

  el("btnDownloadPdf").addEventListener("click", () => {
    if (currentState) downloadBlob(`/api/dossiers/${currentState.id}/export.pdf`, "Relatorio_Reforma.pdf");
  });
  el("btnDownloadXlsx").addEventListener("click", () => {
    if (currentState) downloadBlob(`/api/dossiers/${currentState.id}/export.xlsx`, "Auditoria_Reforma.xlsx");
  });

  el("toggleLgpd").addEventListener("change", async (e) => {
    if (!currentState) return;
    const updated = await apiJson(`/api/dossiers/${currentState.id}/inputs/anonymization`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ anonymization_active: e.target.checked }),
    });
    renderStateToControls(updated);
  });

  document.querySelectorAll(".preset-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      el("inputPrimaryColor").value = chip.dataset.primary;
      el("inputAccentColor").value = chip.dataset.accent;
    });
  });

  el("btnSaveBranding").addEventListener("click", async () => {
    if (!currentState) return;
    const payload = {
      ...currentState.branding,
      office_name: el("inputOfficeName").value.trim(),
      logo_initials: el("inputLogoInitials").value.trim().toUpperCase(),
      primary_color: el("inputPrimaryColor").value,
      accent_color: el("inputAccentColor").value,
      footer_left: `${el("inputOfficeName").value.trim()} · Relatório Reforma Tributária`,
      save_as_default: el("chkSaveDefaultBranding").checked,
    };
    const updated = await apiJson(`/api/dossiers/${currentState.id}/branding`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    renderStateToControls(updated);
    setStatus("Marca do escritório aplicada.");
  });

  el("inputVerdictTitle").addEventListener("input", () => updateCharCounter(el("inputVerdictTitle"), "cntVerdictTitle", 110));
  el("inputVerdictDesc").addEventListener("input", () => updateCharCounter(el("inputVerdictDesc"), "cntVerdictDesc", 420));
  el("inputStep1Title").addEventListener("input", () => updateCharCounter(el("inputStep1Title"), "cntStep1Title", 95));
  el("inputStep1Body").addEventListener("input", () => updateCharCounter(el("inputStep1Body"), "cntStep1Body", 260));

  el("btnSaveEditorial").addEventListener("click", async () => {
    if (!currentState) return;
    const steps = [...currentState.editorial.action_steps];
    steps[0] = {
      title: el("inputStep1Title").value.trim(),
      body: el("inputStep1Body").value.trim(),
    };
    const patch = {
      verdict_title: el("inputVerdictTitle").value.trim(),
      verdict_desc: el("inputVerdictDesc").value.trim(),
      action_steps: steps,
      blocks: {
        show_ofx_table: el("chkBlockOfx").checked,
        show_b2b_pricing: el("chkBlockB2B").checked,
        show_suppliers_and_split: el("chkBlockSuppliers").checked,
        show_icms_st_guardrail: el("chkBlockSt").checked,
      },
    };
    try {
      const updated = await apiJson(`/api/dossiers/${currentState.id}/editorial`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      });
      renderStateToControls(updated);
      setStatus("Textos e blocos atualizados.");
    } catch (err) {
      alert(err.message);
    }
  });

  document.querySelectorAll(".quick-btn").forEach((btn) => {
    btn.addEventListener("click", () => sendChatMessage(btn.dataset.prompt));
  });
  el("chatForm").addEventListener("submit", (e) => {
    e.preventDefault();
    sendChatMessage(el("chatInput").value);
  });

  el("btnZoomFit").addEventListener("click", () => {
    currentZoomMode = "fit";
    applyPreviewScale();
  });
  el("btnZoom100").addEventListener("click", () => {
    currentZoomMode = "100";
    applyPreviewScale();
  });
  window.addEventListener("resize", applyPreviewScale);

  // Upload Modal
  el("btnOpenUpload").addEventListener("click", () => el("uploadModal").classList.remove("hidden"));
  el("btnCloseUpload").addEventListener("click", () => el("uploadModal").classList.add("hidden"));
  el("btnCancelUpload").addEventListener("click", () => el("uploadModal").classList.add("hidden"));
  el("btnDownloadSamplesZip").addEventListener("click", () => {
    downloadBlob("/api/public-samples/download.zip", "pacote_arquivos_publicos_br.zip");
  });
  el("btnRunPublicSamples").addEventListener("click", async () => {
    setStatus("Processando os 11 arquivos públicos...");
    try {
      const lgpd = el("toggleLgpd").checked ? "true" : "false";
      const res = await apiJson(`/api/dossiers/from-public-samples?anonymization_active=${lgpd}`, {
        method: "POST",
      });
      el("uploadModal").classList.add("hidden");
      renderStateToControls(res.state);
      const skipNote = res.skipped_files.length ? ` · ${res.skipped_files.length} evento ignorado` : "";
      setStatus(
        `Pronto: ${res.processed_xmls.length} XMLs + ${res.processed_ofx.length} extratos${skipNote}`
      );
    } catch (err) {
      alert(err.message);
      setStatus("Falha ao processar arquivos públicos.");
    }
  });
  el("uploadForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const formData = new FormData();
    const meta = {
      client_name: el("upClientName").value.trim(),
      cnpj: el("upCnpj").value.trim(),
      sector: el("upSector").value,
      uf: el("upUf").value.trim().toUpperCase(),
      current_regime: el("upRegime").value,
      annual_revenue: Number(el("upRevenue").value),
      annual_payroll: Number(el("upPayroll").value),
      lair_annual: Number(el("upLair").value),
      annualize_ofx_factor: Number(el("upFactor").value),
      anonymization_active: el("toggleLgpd").checked,
    };
    formData.append("metadata_json", JSON.stringify(meta));
    for (const file of el("upFiles").files) {
      formData.append("files", file);
    }
    setStatus("Processando arquivos...");
    try {
      const created = await apiJson("/api/dossiers/upload", { method: "POST", body: formData });
      el("uploadModal").classList.add("hidden");
      renderStateToControls(created);
      setStatus(`Relatório gerado para ${created.inputs.client_name}!`);
    } catch (err) {
      alert(err.message);
      setStatus("Falha ao processar arquivos.");
    }
  });
}

async function init() {
  bindEvents();
  try {
    const health = await apiJson("/api/health");
    el("aiModeBadge").textContent = health.ai_mode === "local_deterministic" ? "Online" : "IA Conectada";
    await loadDemo("caso1");
  } catch (err) {
    setStatus(`Erro ao iniciar: ${err.message}`);
  }
}

init();
