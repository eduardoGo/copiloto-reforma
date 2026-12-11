let currentState = null;

const el = (id) => document.getElementById(id);

function fmtBRL(value) {
  const rounded = Math.round(Number(value || 0));
  return "R$ " + rounded.toLocaleString("pt-BR");
}

function setStatus(text) {
  el("statusBar").textContent = text;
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

function esc(value) {
  const div = document.createElement("div");
  div.textContent = String(value ?? "");
  return div.innerHTML;
}

function fitPreviewFrame() {
  const stage = el("previewStage");
  const frame = el("previewFrame");
  if (!stage || !frame) return;
  const available = Math.max(420, stage.clientWidth - 20);
  const scale = Math.min(1.0, available / 840);
  frame.style.transform = `scale(${scale.toFixed(3)})`;
}

function reloadPreview() {
  if (!currentState) return;
  const frame = el("previewFrame");
  frame.src = `/api/dossiers/${currentState.id}/preview.html?t=${Date.now()}`;
  el("btnDownloadPdf").href = `/api/dossiers/${currentState.id}/export.pdf`;
  el("btnDownloadXlsx").href = `/api/dossiers/${currentState.id}/export.xlsx`;
  el("previewMeta").textContent = `${currentState.inputs.client_name} · ${currentState.calculated.recommended_regime_label}`;
  fitPreviewFrame();
}

function updateCharCounter(inputEl, counterId, maxLen) {
  el(counterId).textContent = `${inputEl.value.length}/${maxLen}`;
}

function renderStateToControls(state) {
  currentState = state;
  el("toggleLgpd").checked = Boolean(state.inputs.anonymization_active);

  // Switch active case buttons
  el("btnCaso1").classList.toggle("active", state.id === "demo_caso1_simples");
  el("btnCaso2").classList.toggle("active", state.id === "demo_caso2_presumido");

  // OFX Summary & List
  el("ofxTotalDisplay").textContent = `${fmtBRL(state.calculated.ofx_summary.eligible_total_annual)}/ano`;
  el("ofxCredit27Display").textContent = `${fmtBRL(state.calculated.ofx_summary.credit_2027_annual)}/ano`;

  const list = el("ofxList");
  list.innerHTML = "";
  for (const item of state.inputs.ofx_items) {
    const canToggle = item.status === "elegivel" || item.status === "revisao";
    const card = document.createElement("div");
    card.className = `ofx-item ${canToggle ? "" : "discarded"}`;
    card.innerHTML = `
      <div class="ofx-item-top">
        <label class="ofx-item-label">
          ${canToggle ? `<input type="checkbox" ${item.active ? "checked" : ""} data-ofx-id="${esc(item.id)}" />` : ""}
          <span>${esc(item.group_label)}</span>
        </label>
        <span class="ofx-amount">${fmtBRL(item.annual_amount)}</span>
      </div>
      <div class="ofx-meta">
        <span class="ofx-status ${esc(item.status)}">${esc(item.status)}</span>
        ${esc(item.legal_reason)}
      </div>
    `;
    const chk = card.querySelector("input[type='checkbox']");
    if (chk) {
      chk.addEventListener("change", async (e) => {
        setStatus("Recalculando dossiê no motor determinístico...");
        const updated = await apiJson(`/api/dossiers/${currentState.id}/ofx/${item.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ active: e.target.checked }),
        });
        renderStateToControls(updated);
        reloadPreview();
        setStatus(`OFX atualizado — Crédito 2027: ${fmtBRL(updated.calculated.ofx_summary.credit_2027_annual)}/ano`);
      });
    }
    list.appendChild(card);
  }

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

  // Chat history
  renderChatHistory(state.chat_history || []);
  reloadPreview();
}

function renderChatHistory(history) {
  const feed = el("chatFeed");
  feed.innerHTML = "";
  if (history.length === 0) {
    const welcome = document.createElement("div");
    welcome.className = "msg assistant";
    welcome.innerHTML = `<div class="msg-badges"><span class="tool-pill">Motor determinístico</span></div>Pronto para auditar o dossiê. Clique em um atalho acima ou faça qualquer pergunta sobre o extrato OFX, ICMS-ST ou cenários "e se".`;
    feed.appendChild(welcome);
    return;
  }
  for (const msg of history) {
    const div = document.createElement("div");
    div.className = `msg ${msg.role}`;
    if (msg.role === "assistant") {
      const tools = (msg.tools_used || []).map((t) => `<span class="tool-pill">${esc(t)}</span>`).join("");
      div.innerHTML = `<div class="msg-badges"><span class="tool-pill">Motor determinístico</span>${tools}</div>`;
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
  setStatus(`Carregando ${caseId}...`);
  const state = await apiJson(`/api/dossiers/demo/${caseId}`, { method: "POST" });
  renderStateToControls(state);
  setStatus(`Pronto · ${state.inputs.client_name} (${state.calculated.recommended_regime_label})`);
}

async function sendChatMessage(message) {
  if (!currentState || !message.trim()) return;
  const input = el("chatInput");
  input.value = "";
  setStatus("Consultando Copiloto e ferramentas do motor...");
  try {
    const data = await apiJson(`/api/dossiers/${currentState.id}/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message }),
    });
    renderStateToControls(data.state);
    setStatus(data.state_updated ? "Dossiê recalculado e preview atualizado via Copiloto." : "Resposta auditada pelo motor.");
  } catch (err) {
    alert(err.message);
    setStatus("Erro ao consultar Copiloto.");
  }
}

function bindEvents() {
  // Tabs
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn, .tab-content").forEach((x) => x.classList.remove("active"));
      btn.classList.add("active");
      el(`tab-${btn.dataset.tab}`).classList.add("active");
    });
  });

  // Cases
  el("btnCaso1").addEventListener("click", () => loadDemo("caso1"));
  el("btnCaso2").addEventListener("click", () => loadDemo("caso2"));

  // LGPD Toggle
  el("toggleLgpd").addEventListener("change", async (e) => {
    if (!currentState) return;
    const updated = await apiJson(`/api/dossiers/${currentState.id}/inputs/anonymization`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ anonymization_active: e.target.checked }),
    });
    renderStateToControls(updated);
  });

  // Presets & Branding save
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
      footer_left: `${el("inputOfficeName").value.trim()} · Dossiê Reforma Tributária`,
      save_as_default: el("chkSaveDefaultBranding").checked,
    };
    const updated = await apiJson(`/api/dossiers/${currentState.id}/branding`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    renderStateToControls(updated);
    setStatus("Identidade white-label aplicada.");
  });

  // Char counters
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
      setStatus("Textos e blocos atualizados no preview.");
    } catch (err) {
      alert(err.message);
    }
  });

  // Chat
  document.querySelectorAll(".quick-btn").forEach((btn) => {
    btn.addEventListener("click", () => sendChatMessage(btn.dataset.prompt));
  });
  el("chatForm").addEventListener("submit", (e) => {
    e.preventDefault();
    sendChatMessage(el("chatInput").value);
  });

  // Zoom controls
  el("btnZoomFit").addEventListener("click", fitPreviewFrame);
  el("btnZoom100").addEventListener("click", () => {
    el("previewFrame").style.transform = "scale(1)";
  });
  window.addEventListener("resize", fitPreviewFrame);

  // Upload modal
  el("btnOpenUpload").addEventListener("click", () => el("uploadModal").classList.remove("hidden"));
  el("btnCloseUpload").addEventListener("click", () => el("uploadModal").classList.add("hidden"));
  el("btnCancelUpload").addEventListener("click", () => el("uploadModal").classList.add("hidden"));
  el("btnRunPublicSamples").addEventListener("click", async () => {
    setStatus("Baixando e processando os 11 arquivos públicos (NF-e, CT-e, OFX)...");
    try {
      const lgpd = el("toggleLgpd").checked ? "true" : "false";
      const res = await apiJson(`/api/dossiers/from-public-samples?anonymization_active=${lgpd}`, {
        method: "POST",
      });
      el("uploadModal").classList.add("hidden");
      renderStateToControls(res.state);
      const skipNote = res.skipped_files.length ? ` · ${res.skipped_files.length} evento ignorado` : "";
      setStatus(
        `Amostras públicas carregadas: ${res.processed_xmls.length} XMLs + ${res.processed_ofx.length} OFXs${skipNote}`
      );
    } catch (err) {
      alert(err.message);
      setStatus("Falha ao processar amostras públicas.");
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
    setStatus("Processando XMLs e OFX...");
    try {
      const created = await apiJson("/api/dossiers/upload", { method: "POST", body: formData });
      el("uploadModal").classList.add("hidden");
      renderStateToControls(created);
      setStatus(`Dossiê gerado para ${created.inputs.client_name}!`);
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
    el("aiModeBadge").textContent = health.ai_mode === "local_deterministic" ? "Motor Local" : `IA: ${health.ai_mode}`;
    await loadDemo("caso1");
  } catch (err) {
    setStatus(`Erro ao iniciar workspace: ${err.message}`);
  }
}

init();
