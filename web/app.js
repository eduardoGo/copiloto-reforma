let currentState = null;
let previewShadowRoot = null;
let currentZoomMode = "fit";
let currentStep = 1;
let currentOfxFilter = "all";
let selectedOfxItemId = null;
let pendingSuggestion = null;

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

function showBetaGate(errorMsg = "") {
  const overlay = el("betaGateOverlay");
  const errEl = el("betaLoginError");
  if (!overlay) return;
  overlay.classList.remove("hidden");
  if (errEl) {
    if (errorMsg) {
      errEl.textContent = errorMsg;
      errEl.classList.remove("hidden");
    } else {
      errEl.textContent = "";
      errEl.classList.add("hidden");
    }
  }
  setTimeout(() => el("betaCodeInput")?.focus(), 40);
}

function hideBetaGate() {
  el("betaGateOverlay")?.classList.add("hidden");
  const errEl = el("betaLoginError");
  if (errEl) {
    errEl.textContent = "";
    errEl.classList.add("hidden");
  }
  const inp = el("betaCodeInput");
  if (inp) inp.value = "";
}

function resetClientSelectToDemos() {
  const sel = el("clientSelect");
  if (!sel) return;
  Array.from(sel.options).forEach((opt) => {
    if (!opt.value.startsWith("demo:")) {
      opt.remove();
    }
  });
  sel.value = "demo:caso1";
}

function applySessionUI(sess) {
  const chip = el("betaSessionChip");
  const btnLogout = el("btnLogout");
  const showAuth = Boolean(sess && sess.auth_required && sess.authenticated);
  if (chip) {
    if (showAuth) {
      const rem = sess.remaining_hours != null ? `${sess.remaining_hours}h restantes` : "Ativo";
      chip.textContent = `Beta · ${rem}`;
      chip.classList.remove("hidden");
    } else {
      chip.textContent = "";
      chip.classList.add("hidden");
    }
  }
  if (btnLogout) {
    btnLogout.classList.toggle("hidden", !showAuth);
  }
}

async function syncSavedDossiersToSelect() {
  try {
    const list = await apiJson("/api/dossiers");
    const sel = el("clientSelect");
    if (!sel || !Array.isArray(list)) return;
    for (const item of list) {
      if (item.id === "demo_caso1_simples" || item.id === "demo_caso2_presumido") continue;
      const optVal = `id:${item.id}`;
      if (!Array.from(sel.options).some((o) => o.value === optVal)) {
        const opt = document.createElement("option");
        opt.value = optVal;
        opt.textContent = item.client_name || item.id;
        sel.appendChild(opt);
      }
    }
  } catch {}
}

async function apiJson(url, options = {}) {
  const resp = await fetch(url, options);
  if (!resp.ok) {
    let detail = `Erro ${resp.status}`;
    try {
      const data = await resp.json();
      detail = data.detail || detail;
    } catch {}
    if (resp.status === 401) {
      showBetaGate(detail);
    }
    throw new Error(detail);
  }
  return resp.json();
}

async function downloadBlob(url, fallbackFilename) {
  try {
    setStatus(`Preparando arquivo ${fallbackFilename}...`);
    const resp = await fetch(url);
    if (!resp.ok) {
      let detail = `Falha ao gerar arquivo (${resp.status})`;
      try {
        const data = await resp.json();
        detail = data.detail || detail;
      } catch {}
      if (resp.status === 401) {
        showBetaGate(detail);
      }
      throw new Error(detail);
    }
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

function goToStep(step) {
  currentStep = Number(step);
  document.querySelectorAll(".step-btn").forEach((b) => {
    b.classList.toggle("active", Number(b.dataset.step) === currentStep);
  });
  document.querySelectorAll(".screen").forEach((s) => {
    s.classList.toggle("active", s.id === `screen-${currentStep}`);
  });
  if (currentStep === 3) {
    requestAnimationFrame(() => applyPreviewScale());
  }
}

function applyPreviewScale() {
  const stage = el("previewStage");
  const wrap = el("previewScaleWrap");
  const host = el("previewShadowHost");
  if (!stage || !wrap || !host || !previewShadowRoot) return;
  if (currentStep !== 3 || stage.clientWidth === 0) return;

  const pagesBox = previewShadowRoot.querySelector(".pages-container");
  if (!pagesBox) return;

  const rawWidth = Math.max(pagesBox.scrollWidth || 822, 822);
  const rawHeight = pagesBox.scrollHeight || 2280;
  wrap.style.width = "0px";
  const measuredStage = Math.min(stage.getBoundingClientRect().width || stage.clientWidth, window.innerWidth);
  const available = Math.max(240, measuredStage - 16);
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

function getDefaultSelectedItemId(state) {
  const items = state.inputs.ofx_items || [];
  if (selectedOfxItemId && items.some((it) => it.id === selectedOfxItemId && it.status !== "conciliado_xml")) {
    return selectedOfxItemId;
  }
  const pendingSorted = items
    .filter((it) => !it.active && it.status === "revisao")
    .sort((a, b) => b.annual_amount - a.annual_amount);
  if (pendingSorted.length) return pendingSorted[0].id;
  const editableSorted = items
    .filter((it) => it.status !== "conciliado_xml")
    .sort((a, b) => b.annual_amount - a.annual_amount);
  return editableSorted.length ? editableSorted[0].id : null;
}

function hideSuggestionCard() {
  pendingSuggestion = null;
  el("suggestionResult").classList.add("hidden");
}

function renderSelectedClassifierItem(state) {
  const box = el("selectedOfxBox");
  const btnAsk = el("btnAskSuggestion");
  const item = (state.inputs.ofx_items || []).find((it) => it.id === selectedOfxItemId);
  if (!item) {
    box.innerHTML = "Nenhuma despesa editável selecionada na lista ao lado.";
    btnAsk.disabled = true;
    return;
  }
  btnAsk.disabled = item.status === "conciliado_xml";

  let statusLabel = "Fora do cálculo (R$ 0)";
  if (item.status === "conciliado_xml") statusLabel = "Já na Nota Fiscal · R$ 0 extra";
  else if (item.active) statusLabel = item.decision_source === "contador" ? "Confirmada pelo contador" : "Elegível (regra geral)";
  else if (item.status === "revisao") statusLabel = "Pendente · R$ 0 no cálculo";

  box.innerHTML = `
    <div style="display:flex;justify-content:space-between;gap:8px;align-items:center;margin-bottom:4px;">
      <strong>${esc(item.group_label)}</strong>
      <strong>${fmtBRL(item.annual_amount)}/ano</strong>
    </div>
    <div style="color:#334155;margin-bottom:4px;">📅 ${esc(item.date)} · ${esc(item.raw_description)}</div>
    <div style="color:#64748b;font-size:11px;"><strong>Status atual:</strong> ${esc(statusLabel)} — ${esc(item.legal_reason)}</div>
  `;
}

function selectOfxItem(itemId, focusInput = false) {
  if (!currentState) return;
  const item = (currentState.inputs.ofx_items || []).find((it) => it.id === itemId);
  if (!item) return;
  if (selectedOfxItemId !== itemId) {
    hideSuggestionCard();
  }
  selectedOfxItemId = itemId;
  document.querySelectorAll(".ofx-item").forEach((card) => {
    card.classList.toggle("selected", card.dataset.ofxCardId === itemId);
  });
  renderSelectedClassifierItem(currentState);
  if (focusInput && item.status !== "conciliado_xml") {
    if (window.innerWidth <= 900) {
      el("classifierPanel").scrollIntoView({ behavior: "smooth", block: "start" });
    }
    el("classifyNoteInput").focus();
  }
}

async function sendOfxDecision(itemId, bodyPayload, onError) {
  setStatus("Recalculando relatório...");
  try {
    const updated = await apiJson(`/api/dossiers/${currentState.id}/ofx/${itemId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(bodyPayload),
    });
    selectedOfxItemId = itemId;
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
  const rate2027 = Number(state.inputs.cbs_rate_2027 || 0.105);

  const waiting = [];
  const included = [];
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

  const byAmountDesc = (a, b) => b.annual_amount - a.annual_amount;
  waiting.sort(byAmountDesc);
  included.sort(byAmountDesc);
  discardedOrUnchecked.sort(byAmountDesc);
  matchedXml.sort(byAmountDesc);

  const showPending = currentOfxFilter === "all" || currentOfxFilter === "pending";
  const showIncluded = currentOfxFilter === "all" || currentOfxFilter === "included";
  const showDiscarded = currentOfxFilter === "all" || currentOfxFilter === "discarded";
  const showMatched = currentOfxFilter === "all";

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
      const isSelected = item.id === selectedOfxItemId;
      card.className = `ofx-item ${item.active ? "" : "discarded"} ${isSelected ? "selected" : ""}`;
      card.dataset.ofxCardId = item.id;
      const showCheckbox = mode === "checkbox";
      const showDecisionButtons = mode === "buttons";
      const canAskAi = item.status !== "conciliado_xml";
      const cred27 = Math.round(item.annual_amount * rate2027);

      card.innerHTML = `
        <div class="ofx-item-top">
          <label class="ofx-item-label">
            ${showCheckbox ? `<input type="checkbox" ${item.active ? "checked" : ""} data-ofx-id="${esc(item.id)}" />` : ""}
            <span>${esc(item.group_label)}</span>
          </label>
          <div class="ofx-amounts-col">
            <span class="ofx-amount">${fmtBRL(item.annual_amount)}/ano</span>
            <span class="ofx-credit-mini ${item.active ? "" : "zero"}">
              ${item.active ? `+${fmtBRL(cred27)}/ano em 27` : "R$ 0 em 27"}
            </span>
          </div>
        </div>
        <div class="ofx-bank-raw">
          <span>📅 ${esc(item.date)} · <strong>Banco:</strong> ${esc(item.raw_description)}</span>
          <code class="ofx-raw-tag">${esc(item.pattern_tag)}</code>
        </div>
        <div class="ofx-meta">
          <span class="ofx-status ${badgeCls}">${esc(badgeText)}</span>
          ${esc(item.legal_reason)}
        </div>
        ${item.accountant_note ? `<div class="ofx-accountant-note">Obs. contador: "${esc(item.accountant_note)}"</div>` : ""}
        ${
          canAskAi
            ? `<div class="ofx-actions">
                 ${
                   showDecisionButtons
                     ? `<button type="button" class="btn-ofx-confirm" data-ofx-action="confirmar">Confirmar c/ NF</button>
                        <button type="button" class="btn-ofx-discard" data-ofx-action="descartar">Descartar (R$ 0)</button>`
                     : ""
                 }
                 <button type="button" class="btn-ofx-ai" data-ofx-action="ask_ai">Pedir sugestão da IA</button>
               </div>`
            : ""
        }
      `;

      card.addEventListener("click", (e) => {
        if (e.target.closest("button") || e.target.tagName === "INPUT") return;
        selectOfxItem(item.id, false);
      });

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

      const btnConfirm = card.querySelector("[data-ofx-action='confirmar']");
      if (btnConfirm) {
        btnConfirm.addEventListener("click", () => sendOfxDecision(item.id, { decision: "confirmar" }));
      }
      const btnDiscard = card.querySelector("[data-ofx-action='descartar']");
      if (btnDiscard) {
        btnDiscard.addEventListener("click", () => sendOfxDecision(item.id, { decision: "descartar" }));
      }
      const btnAsk = card.querySelector("[data-ofx-action='ask_ai']");
      if (btnAsk) {
        btnAsk.addEventListener("click", () => selectOfxItem(item.id, true));
      }

      list.appendChild(card);
    }
  };

  if (showPending) {
    addSection(
      "Aguardando confirmação (R$ 0 no cálculo)",
      "Ainda não entram no total nem no PDF. Escolha confirmar, descartar ou peça sugestão à IA:",
      waiting,
      "buttons",
      () => ["Pendente · R$ 0 no cálculo", "review"]
    );
  }
  if (showIncluded) {
    addSection("Incluídas no cálculo", "", included, "checkbox", (item) =>
      item.decision_source === "contador" || item.status !== "elegivel"
        ? ["Confirmada pelo contador", "manual"]
        : ["Elegível (regra geral)", "included"]
    );
  }
  if (showDiscarded) {
    addSection(
      "Fora do cálculo (R$ 0)",
      "Não geram crédito no relatório (regra geral ou descartadas por você):",
      discardedOrUnchecked,
      "checkbox",
      (item) => (item.status === "elegivel" ? ["Fora do cálculo (R$ 0)", "discarded"] : ["Descartada (R$ 0)", "discarded"])
    );
  }
  if (showMatched) {
    addSection(
      "Já estão em Nota Fiscal",
      "Bloqueadas para não somar duas vezes:",
      matchedXml,
      "none",
      () => ["Já na Nota Fiscal · R$ 0 extra", "matched"]
    );
  }

  if (!list.children.length) {
    list.innerHTML = `<div class="selected-ofx-box">Nenhum lançamento neste filtro.</div>`;
  }
}

function renderStateToControls(state) {
  currentState = state;
  el("toggleLgpd").checked = Boolean(state.inputs.anonymization_active);
  syncClientSelect(state);

  const ofxSum = state.calculated.ofx_summary;
  const kpi0 = state.calculated.kpis[0] || { label: "Economia em 2027", value_formatted: "—", subtext: "" };
  const pendN = ofxSum.pending_item_count || 0;
  const pendTot = fmtBRL(ofxSum.pending_total_annual);
  const pendC27 = fmtBRL(ofxSum.pending_credit_2027_annual);

  // Stepper badge
  const stepBadge = el("step2Badge");
  if (pendN > 0) {
    stepBadge.textContent = `${pendN} pendentes`;
    stepBadge.classList.remove("clear");
  } else {
    stepBadge.textContent = "Tudo revisado";
    stepBadge.classList.add("clear");
  }

  // Screen 1 current analysis summary
  el("s1ClientName").textContent = state.inputs.client_name;
  el("s1DataBase").textContent = state.inputs.data_base_label;
  el("s1Eco27").textContent = kpi0.value_formatted;
  el("s1PendingCount").textContent = pendN > 0 ? `${pendN} itens (${pendTot}/ano)` : "Nenhum item pendente";

  // Screen 2 triage header (progress + confirmed + pending + discrete preview in CTA)
  const allItems = state.inputs.ofx_items || [];
  const contadorReviewed = allItems.filter(
    (it) => it.decision_source === "contador" && it.status !== "conciliado_xml"
  ).length;
  const totalScope = pendN + contadorReviewed;
  const pct = totalScope > 0 ? Math.round((contadorReviewed / totalScope) * 100) : 100;

  el("s2ProgressText").textContent =
    totalScope > 0 ? `${contadorReviewed} de ${totalScope} revisadas` : "Todos os itens classificados";
  el("s2ProgressFill").style.width = `${pct}%`;

  el("ofxTotalDisplay").textContent = `${fmtBRL(ofxSum.eligible_total_annual)}/ano`;
  el("ofxCredit27Display").textContent = `${fmtBRL(ofxSum.credit_2027_annual)}/ano`;
  el("s2PendingPotentialVal").textContent = pendN > 0 ? `até +${pendC27}/ano` : "R$ 0";
  el("s2PendingDisplay").textContent =
    pendN > 0 ? `${pendN} ${pendN === 1 ? "item pendente" : "itens pendentes"}` : "tudo classificado";
  el("s2PreviewHint").textContent = `Prévia: ${kpi0.value_formatted}`;

  const pendingBanner = el("pendingAlertBanner");
  if (pendingBanner) {
    if (pendN > 0) {
      pendingBanner.classList.add("has-pending");
      pendingBanner.classList.remove("all-clear");
      pendingBanner.textContent = `${pendN} pendentes (${pendTot}/ano) contam R$ 0 até você confirmar ou descartar.`;
    } else {
      pendingBanner.classList.remove("has-pending");
      pendingBanner.classList.add("all-clear");
      pendingBanner.textContent = "Nenhuma pendência em aberto — tudo revisado.";
    }
  }

  selectedOfxItemId = getDefaultSelectedItemId(state);
  renderOfxGroups(state);
  renderSelectedClassifierItem(state);

  // Branding & Editorial on Screen 3
  el("inputOfficeName").value = state.branding.office_name;
  el("inputLogoInitials").value = state.branding.logo_initials;
  el("inputPrimaryColor").value = state.branding.primary_color;
  el("inputAccentColor").value = state.branding.accent_color;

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
  renderCoverageControls(state);
  reloadPreview();
}

function updateCoverageToggleLabel(open) {
  const btn = el("btnCoverageToggle");
  if (!btn || !currentState) return;
  const score = currentState.calculated.reliability_score_pct;
  const factors = currentState.calculated.reliability_factors || [];
  const prefix = factors.length > 0 ? "⚠" : "●";
  const cta = factors.length > 0 ? "Como subir" : "Detalhes";
  const arrow = open ? "▴" : "▾";
  btn.textContent = `${prefix} Cobertura dos arquivos: ${score}% · ${cta} ${arrow}`;
  btn.classList.toggle("amber", factors.length > 0);
  btn.classList.toggle("green", factors.length === 0);
  btn.setAttribute("aria-expanded", open ? "true" : "false");
}

function setCoverageDrawerOpen(open) {
  const drawer = el("coverageDrawer");
  if (!drawer) return;
  drawer.classList.toggle("hidden", !open);
  updateCoverageToggleLabel(open);
  if (currentStep === 3) {
    requestAnimationFrame(() => applyPreviewScale());
  }
}

function openPendingInStep2() {
  setCoverageDrawerOpen(false);
  currentOfxFilter = "pending";
  document.querySelectorAll("#ofxFilterBar .filter-pill").forEach((b) => {
    b.classList.toggle("active", b.dataset.filter === "pending");
  });
  if (currentState) renderOfxGroups(currentState);
  goToStep(2);
  if (window.innerWidth <= 900) {
    window.scrollTo({ top: 0, behavior: "smooth" });
  }
}

function renderCoverageControls(state) {
  const drawer = el("coverageDrawer");
  const list = el("coverageFactorsList");
  const sub = el("coverageDrawerSub");
  if (!drawer || !list) return;

  const isOpen = !drawer.classList.contains("hidden");
  updateCoverageToggleLabel(isOpen);

  const factors = state.calculated.reliability_factors || [];
  if (factors.length === 0) {
    if (sub) {
      sub.textContent = "Todos os documentos enviados foram lidos automaticamente sem pendências relevantes.";
    }
    list.innerHTML =
      '<div class="coverage-factor-card clean"><strong>Cobertura consistente (sem descontos):</strong> não há lançamentos pendentes nem operações com ICMS-ST exigindo apuração manual fora dos arquivos.</div>';
    return;
  }

  if (sub) {
    sub.textContent = "Veja o que depende de conferência manual fora dos XMLs/extrato e como subir esse percentual:";
  }

  list.innerHTML = "";
  for (const fac of factors) {
    const card = document.createElement("div");
    card.className = "coverage-factor-card";
    const actionLabel =
      fac.action_type === "go_step2_pending"
        ? "Classificar pendentes na Etapa 2 →"
        : "Baixar Excel (aba Excecoes_ST)";
    const actionClass = fac.action_type === "go_step2_pending" ? "btn-mini primary-soft cov-action-btn" : "btn-mini cov-action-btn";
    card.innerHTML = `
      <div class="coverage-factor-top">
        <strong>${esc(fac.title)}</strong>
        <span class="coverage-pts-pill">-${Number(fac.points_deducted)} pts</span>
      </div>
      <p class="coverage-factor-copy"><strong>Por quê:</strong> ${esc(fac.why_happens)}</p>
      <p class="coverage-factor-copy"><strong>Como subir:</strong> ${esc(fac.how_to_improve)}</p>
      <div class="coverage-factor-actions">
        <button type="button" class="${actionClass}" data-cov-action="${esc(fac.action_type)}">${actionLabel}</button>
      </div>
    `;
    const btn = card.querySelector("[data-cov-action]");
    if (btn) {
      btn.addEventListener("click", () => {
        if (fac.action_type === "go_step2_pending") {
          openPendingInStep2();
        } else if (currentState) {
          downloadBlob(`/api/dossiers/${currentState.id}/export.xlsx`, "Auditoria_Reforma.xlsx");
        }
      });
    }
    list.appendChild(card);
  }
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

function renderSuggestionCard(sug) {
  pendingSuggestion = sug;
  const card = el("suggestionResult");
  card.classList.remove("hidden");

  const pill = el("sugDecisionLabel");
  pill.className = `sug-pill ${sug.suggested_decision}`;
  pill.textContent = sug.suggested_label;

  const confMap = { alta: "Confiança alta", media: "Confiança média", baixa: "Precisa de mais detalhes" };
  const sourceMap = { llm_gemini: "Gemini", llm_openai: "IA", local_assist: "Regras LC 214" };
  const confText = confMap[sug.confidence] || sug.confidence;
  const srcText = sourceMap[sug.ai_source] || sug.ai_source;
  el("sugConfidence").textContent = `${confText} · ${srcText}`;
  el("sugGroupLabel").textContent = sug.suggested_group_label;
  el("sugLegalReason").textContent = sug.legal_reason;
  el("sugCaveat").textContent = sug.caveat;

  const delta = Number(sug.estimated_credit_2027_delta || 0);
  if (delta > 0) {
    el("sugImpact27").textContent = `Se você aplicar: soma +${fmtBRL(delta)}/ano em créditos de 2027 (nada alterado ainda).`;
  } else if (delta < 0) {
    el("sugImpact27").textContent = `Se você aplicar: retira ${fmtBRL(Math.abs(delta))}/ano dos créditos de 2027 (nada alterado ainda).`;
  } else {
    el("sugImpact27").textContent = "Se você aplicar: mantém R$ 0 em créditos de 2027 e registra a justificativa.";
  }

  const applyBtn = el("btnApplySuggestion");
  applyBtn.textContent = "Aplicar sugestão";
  applyBtn.disabled = false;
}

async function loadDemo(caseId, targetStep = null) {
  setStatus("Carregando exemplo...");
  hideSuggestionCard();
  selectedOfxItemId = null;
  const state = await apiJson(`/api/dossiers/demo/${caseId}`, { method: "POST" });
  renderStateToControls(state);
  setStatus(`Pronto · ${state.inputs.client_name}`);
  if (targetStep) goToStep(targetStep);
}

async function loadDossierById(id, targetStep = null) {
  setStatus("Carregando relatório...");
  hideSuggestionCard();
  selectedOfxItemId = null;
  const state = await apiJson(`/api/dossiers/${id}`);
  renderStateToControls(state);
  setStatus(`Pronto · ${state.inputs.client_name}`);
  if (targetStep) goToStep(targetStep);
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
  // Stepper navigation
  document.querySelectorAll(".step-btn").forEach((btn) => {
    btn.addEventListener("click", () => goToStep(Number(btn.dataset.step)));
  });
  el("btnS1GoStep2").addEventListener("click", () => goToStep(2));
  el("btnS1GoStep3").addEventListener("click", () => goToStep(3));
  el("btnGoStep3").addEventListener("click", () => goToStep(3));
  el("btnBackStep2").addEventListener("click", () => goToStep(2));

  // Screen 3 right tabs
  document.querySelectorAll("[data-s3tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-s3tab]").forEach((x) => x.classList.remove("active"));
      document.querySelectorAll("#screen-3 .tab-content").forEach((x) => x.classList.remove("active"));
      btn.classList.add("active");
      el(`s3-tab-${btn.dataset.s3tab}`).classList.add("active");
    });
  });

  // OFX filter pills
  document.querySelectorAll("#ofxFilterBar .filter-pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#ofxFilterBar .filter-pill").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      currentOfxFilter = btn.dataset.filter;
      if (currentState) renderOfxGroups(currentState);
    });
  });

  // Quick client selector & exports
  el("clientSelect").addEventListener("change", (e) => {
    const val = e.target.value;
    if (val.startsWith("demo:")) {
      loadDemo(val.split(":")[1]);
    } else if (val.startsWith("id:")) {
      loadDossierById(val.split(":")[1]);
    }
  });
  el("btnLoadCaso1").addEventListener("click", () => loadDemo("caso1", 2));
  el("btnLoadCaso2").addEventListener("click", () => loadDemo("caso2", 2));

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

  // Screen 2 Classifier Assistant
  document.querySelectorAll(".classify-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      el("classifyNoteInput").value = chip.dataset.desc || "";
      el("classifyNoteInput").focus();
    });
  });

  el("classifyForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!currentState || !selectedOfxItemId) return;
    const desc = el("classifyNoteInput").value.trim();
    if (desc.length < 2) {
      alert("Descreva em poucas palavras do que se trata esta despesa.");
      return;
    }
    setStatus("Gerando sugestão (sem alterar o relatório)...");
    try {
      const sug = await apiJson(`/api/dossiers/${currentState.id}/ofx/${selectedOfxItemId}/suggest`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ accountant_description: desc }),
      });
      renderSuggestionCard(sug);
      setStatus("Sugestão pronta — clique em Aplicar sugestão se concordar.");
    } catch (err) {
      alert(err.message);
      setStatus("Não foi possível gerar sugestão.");
    }
  });

  el("btnApplySuggestion").addEventListener("click", async () => {
    if (!currentState || !pendingSuggestion) return;
    const note = el("classifyNoteInput").value.trim();
    const sug = pendingSuggestion;
    setStatus("Aplicando classificação escolhida...");
    try {
      const updated = await apiJson(`/api/dossiers/${currentState.id}/ofx/${sug.item_id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          decision: sug.suggested_decision,
          group_label: sug.suggested_group_label,
          legal_reason: sug.legal_reason,
          accountant_note: note || null,
        }),
      });
      hideSuggestionCard();
      el("classifyNoteInput").value = "";
      selectedOfxItemId = null; // avança para o próximo pendente automaticamente
      renderStateToControls(updated);
      setStatus(`Classificação aplicada — Crédito 2027: ${fmtBRL(updated.calculated.ofx_summary.credit_2027_annual)}/ano`);
    } catch (err) {
      alert(err.message);
      setStatus("Falha ao aplicar sugestão.");
    }
  });

  el("btnDismissSuggestion").addEventListener("click", () => {
    hideSuggestionCard();
    setStatus("Sugestão ignorada — relatório mantido sem alteração.");
  });

  // Screen 3 Branding & Editorial
  document.querySelectorAll(".brand-preset-chip").forEach((chip) => {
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

  // Screen 3 Chat & Preview Zoom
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

  el("btnCoverageToggle").addEventListener("click", () => {
    const drawer = el("coverageDrawer");
    if (!drawer) return;
    setCoverageDrawerOpen(drawer.classList.contains("hidden"));
  });
  el("btnCloseCoverage").addEventListener("click", () => {
    setCoverageDrawerOpen(false);
  });
  el("btnAskCoverageChat").addEventListener("click", () => {
    const chatTabBtn = document.querySelector('[data-s3tab="chat"]');
    if (chatTabBtn) chatTabBtn.click();
    if (window.innerWidth <= 900) {
      el("s3-tab-chat")?.scrollIntoView({ behavior: "smooth", block: "start" });
    }
    sendChatMessage("Como posso aumentar a cobertura automática dos arquivos deste relatório?");
  });
  window.addEventListener("resize", applyPreviewScale);

  // Screen 1 Upload & Public Samples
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
      hideSuggestionCard();
      selectedOfxItemId = null;
      renderStateToControls(res.state);
      const skipNote = res.skipped_files.length ? ` · ${res.skipped_files.length} evento ignorado` : "";
      setStatus(`Pronto: ${res.processed_xmls.length} XMLs + ${res.processed_ofx.length} extratos${skipNote}`);
      goToStep(2);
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
      hideSuggestionCard();
      selectedOfxItemId = null;
      renderStateToControls(created);
      setStatus(`Relatório gerado para ${created.inputs.client_name}!`);
      goToStep(2);
    } catch (err) {
      alert(err.message);
      setStatus("Falha ao processar arquivos.");
    }
  });

  // Beta Gate, Logout & Purge Session Data
  el("betaLoginForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const code = el("betaCodeInput")?.value.trim() || "";
    if (!code) return;
    const btn = el("btnBetaLogin");
    const errEl = el("betaLoginError");
    if (btn) btn.disabled = true;
    if (errEl) {
      errEl.textContent = "";
      errEl.classList.add("hidden");
    }
    try {
      const sess = await apiJson("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code }),
      });
      applySessionUI(sess);
      hideBetaGate();
      resetClientSelectToDemos();
      await syncSavedDossiersToSelect();
      await loadDemo("caso1");
    } catch (err) {
      if (errEl) {
        errEl.textContent = err.message;
        errEl.classList.remove("hidden");
      }
    } finally {
      if (btn) btn.disabled = false;
    }
  });

  el("btnLogout")?.addEventListener("click", async () => {
    try {
      await fetch("/api/auth/logout", { method: "POST" });
    } catch {}
    currentState = null;
    resetClientSelectToDemos();
    applySessionUI({ auth_required: true, authenticated: false });
    setStatus("Sessão encerrada.");
    showBetaGate("");
  });

  el("btnPurgeData")?.addEventListener("click", async () => {
    if (!confirm("Deseja apagar imediatamente todos os arquivos, relatórios e marca salva desta sessão?")) {
      return;
    }
    setStatus("Apagando dados da sessão...");
    try {
      await apiJson("/api/session/data", { method: "DELETE" });
      resetClientSelectToDemos();
      selectedOfxItemId = null;
      hideSuggestionCard();
      await loadDemo("caso1", 1);
      setStatus("Todos os dados e marca desta sessão foram apagados.");
      alert("Todos os dados e marca desta sessão foram apagados.");
    } catch (err) {
      alert(err.message);
      setStatus("Não foi possível apagar os dados da sessão.");
    }
  });
}

async function refreshSessionAndBoot() {
  const health = await apiJson("/api/health");
  const modeMap = {
    llm_gemini: "IA Conectada (Gemini)",
    llm_openai: "IA Conectada",
    local_deterministic: "Modo Local",
  };
  el("aiModeBadge").textContent = modeMap[health.ai_mode] || "Online";

  const sess = await apiJson("/api/auth/session");
  applySessionUI(sess);
  if (sess.auth_required && !sess.authenticated) {
    setStatus("Aguardando código de acesso...");
    showBetaGate(sess.detail || "");
    return;
  }
  hideBetaGate();
  await syncSavedDossiersToSelect();
  await loadDemo("caso1");
}

async function init() {
  bindEvents();
  goToStep(1);
  try {
    await refreshSessionAndBoot();
  } catch (err) {
    setStatus(`Erro ao iniciar: ${err.message}`);
  }
}

init();
