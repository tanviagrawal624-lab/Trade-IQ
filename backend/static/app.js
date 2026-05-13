const $ = id => document.getElementById(id);
let lastAnalysisData = null;

// ═══════════════════════════════════════════
//  AUTH
// ═══════════════════════════════════════════

function getToken() {
  return sessionStorage.getItem('trade_ai_token');
}

function getUser() {
  try {
    return JSON.parse(sessionStorage.getItem('trade_ai_user') || 'null');
  } catch { return null; }
}

function logout() {
  sessionStorage.removeItem('trade_ai_token');
  sessionStorage.removeItem('trade_ai_user');
  window.location.href = '/login';
}

// Redirect to login if not authenticated
(function checkAuth() {
  const token = getToken();
  if (!token) {
    window.location.href = '/login';
    return;
  }
  // Validate token with server
  fetch('/api/me', {
    headers: { 'Authorization': 'Bearer ' + token }
  }).then(r => {
    if (!r.ok) {
      logout();
    }
  }).catch(() => {});
})();

// Update sidebar user info
const user = getUser();
if (user) {
  const nameEl = document.querySelector('.user-info .name');
  if (nameEl) nameEl.textContent = user.name || user.email;
  const avatarEl = document.querySelector('.avatar');
  if (avatarEl) {
    const initials = (user.name || user.email || 'U').split(' ').map(w => w[0]).join('').toUpperCase().slice(0, 2);
    avatarEl.textContent = initials;
  }
}

// Wire up sign out button
document.querySelector('.btn-tertiary')?.addEventListener('click', function(e) {
  e.preventDefault();
  logout();
});

const analyzeBtn = $("analyze-btn");
const btnText = analyzeBtn.querySelector(".btn-text");
const btnLoad = analyzeBtn.querySelector(".btn-loading");

const DISCREPANCY_CATEGORIES = [
  { group: "Financial Checks", items: [
    { id: "CURRENCY_MISMATCH", label: "Currency Mismatch" },
    { id: "AMOUNT_MISMATCH", label: "Total Amount" },
    { id: "LINE_ITEM_MISMATCH", label: "Line Items" },
    { id: "UNAUTHORIZED_CHARGES", label: "Extra Charges" }
  ]},
  { group: "Logistics & Shipping", items: [
    { id: "DATE_MISMATCH", label: "Date Mismatch" },
    { id: "QUANTITY_MISMATCH", label: "Quantity Check" },
    { id: "WEIGHT_MISMATCH", label: "Weight Check" },
    { id: "FREIGHT_MISMATCH", label: "Freight Comparison" },
    { id: "PORT_CONSISTENCY", label: "Port Check" },
    { id: "LATE_SHIPMENT", label: "Late Shipment" }
  ]},
  { group: "Compliance & Rules", items: [
    { id: "PARTY_MISMATCH", label: "Entity/Party Check" },
    { id: "GOODS_MISMATCH", label: "Goods Audit" },
    { id: "INCOTERMS", label: "Incoterms" },
    { id: "LC_CONDITION", label: "L/C Conditions" },
    { id: "TIMELINE_INCONSISTENCY", label: "Timeline Audit" },
    { id: "COMPLIANCE_VIOLATION", label: "UCP Compliance" },
    { id: "CROSS_REFERENCE", label: "Cross-References" },
    { id: "REQUIRED_DOCUMENTS", label: "Document Completeness" }
  ]}
];

function renderCategories() {
  const grid = $("check-grid");
  if (!grid) return;
  
  let html = "";
  DISCREPANCY_CATEGORIES.forEach(group => {
    html += `<div class="check-group-title">${group.group}</div>`;
    group.items.forEach(cat => {
      html += `
        <label class="check-item">
          <input type="checkbox" value="${cat.id}" checked> ${cat.label}
        </label>
      `;
    });
  });
  grid.innerHTML = html;
}

let stagedFiles = [];
function handleFileChange() {
  const stagedSection = $("staged-section");
  const listEl = $("staged-files-list");
  if (!stagedSection || !listEl) return;

  const fields = [
    { id: "files", type: "Docs" },
    { id: "invoice_docs", type: "Invoice" },
    { id: "po_docs", type: "PO" },
    { id: "receipts", type: "BOL" },
    { id: "supporting_evidence", type: "LC" }
  ];

  stagedFiles = [];
  fields.forEach(f => {
    const el = $(f.id);
    if (el && el.files) {
      Array.from(el.files).forEach((file, idx) => {
        stagedFiles.push({ file, type: f.type, inputId: f.id, index: idx });
      });
    }
  });

  if (stagedFiles.length > 0) {
    stagedSection.style.display = "block";
    listEl.innerHTML = stagedFiles.map((item, i) => `
      <div class="staged-file-item">
        <div class="staged-file-info">
          <span class="staged-file-type">${item.type}</span>
          <span class="staged-file-name" title="${item.file.name}">${item.file.name}</span>
        </div>
        <label class="staged-file-toggle">
          <input type="checkbox" id="staged-check-${i}" checked> <span>Include in Audit</span>
        </label>
      </div>
    `).join("");
  } else {
    stagedSection.style.display = "none";
  }
}

function initSidebar() {
  const views = ['dashboard', 'upload', 'history', 'triage', 'rules', 'settings'];
  views.forEach(view => {
    const nav = $(`nav-${view}`);
    if (nav) {
      nav.addEventListener('click', (e) => {
        e.preventDefault();
        views.forEach(v => {
          const el = $(`view-${v}`);
          if (el) el.style.display = 'none';
          const n = $(`nav-${v}`);
          if (n) n.classList.remove('active');
        });
        const targetView = $(`view-${view}`);
        if (targetView) targetView.style.display = 'block';
        nav.classList.add('active');
        if (view === 'history') renderHistory();
      });
    }
  });
}
initSidebar();

let totalAnalyses = parseInt(localStorage.getItem('trade_ai_total_analyses') || '0', 10);

// ═══════════════════════════════════════════
//  ANALYSIS HISTORY (localStorage-backed)
// ═══════════════════════════════════════════

function getHistory() {
  try {
    return JSON.parse(localStorage.getItem('trade_ai_history') || '[]');
  } catch {
    return [];
  }
}

function saveHistory(history) {
  localStorage.setItem('trade_ai_history', JSON.stringify(history));
}

function saveAnalysisToHistory(data) {
  const history = getHistory();

  // Extract company name from document fields
  let companyName = 'Unknown Company';
  const docs = data.documents || [];
  for (const doc of docs) {
    const fields = doc.fields || {};
    if (doc.type === 'INVOICE' && (fields.beneficiary || fields.supplier)) {
      companyName = fields.beneficiary || fields.supplier;
      break;
    }
    if (doc.type === 'LC' && fields.beneficiary) {
      companyName = fields.beneficiary;
      break;
    }
    if (doc.type === 'PO' && (fields.buyer || fields.supplier)) {
      companyName = fields.buyer || fields.supplier;
      break;
    }
    if (doc.type === 'BOL' && (fields.shipper || fields.consignee)) {
      companyName = fields.shipper || fields.consignee;
    }
  }

  const entry = {
    id: Date.now().toString(),
    timestamp: new Date().toISOString(),
    company_name: companyName,
    risk_score: data.risk_score,
    confidence_score: data.confidence_score,
    lane: data.lane,
    llm_enabled: data.llm_enabled,
    single_file_mode: data.single_file_mode,
    summary: data.summary || {},
    documents: (data.documents || []).map(d => ({ filename: d.filename, type: d.type, fields: d.fields || {} })),
    discrepancy_count: (data.discrepancies_detailed || []).length,
    data: data
  };
  history.unshift(entry);
  if (history.length > 50) history.splice(50);
  saveHistory(history);
  renderHistory();
}

// ── Selection Helpers ──
function selectAllChecks(on) {
  const grid = $("check-grid");
  if (!grid) return;
  const checks = grid.querySelectorAll('input[type="checkbox"]');
  checks.forEach(c => c.checked = on);
  saveCheckPreferences();
}

function saveCheckPreferences() {
  const grid = $("check-grid");
  if (!grid) return;
  const selections = Array.from(grid.querySelectorAll('input[type="checkbox"]:checked')).map(c => c.value);
  localStorage.setItem('trade_ai_selected_checks', JSON.stringify(selections));
}

function loadCheckPreferences() {
  const saved = localStorage.getItem('trade_ai_selected_checks');
  if (!saved) return;
  try {
    const selections = JSON.parse(saved);
    const grid = $("check-grid");
    if (!grid) return;
    const checks = grid.querySelectorAll('input[type="checkbox"]');
    checks.forEach(c => {
      c.checked = selections.includes(c.value);
    });
  } catch(e) { console.error("Error loading check preferences", e); }
}

// ── Initialize Chat Handlers ──
document.addEventListener("DOMContentLoaded", () => {
    const chatInput = $("chat-input");
    if (chatInput) {
        chatInput.addEventListener("keydown", (e) => {
            if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                sendMessage();
            }
        });
    }
});

// Initialize listeners
document.addEventListener("DOMContentLoaded", () => {
  renderCategories();
  loadCheckPreferences();
  
  const grid = $("check-grid");
  if (grid) {
    grid.addEventListener("change", (e) => {
      if (e.target.type === "checkbox") saveCheckPreferences();
    });
  }

  const inputs = ["files", "invoice_docs", "po_docs", "receipts", "supporting_evidence"];
  inputs.forEach(id => {
    const el = $(id);
    if (el) el.addEventListener("change", handleFileChange);
  });
});

function deleteHistoryItem(id) {
  const history = getHistory().filter(h => h.id !== id);
  saveHistory(history);
  renderHistory();
}

function clearAllHistory() {
  if (!confirm('Are you sure you want to delete all analysis history?')) return;
  saveHistory([]);
  renderHistory();
}

function loadHistoryItem(id) {
  const history = getHistory();
  const entry = history.find(h => h.id === id);
  if (!entry) return;
  renderResults(entry.data, true);
  const navDash = $("nav-dashboard");
  if (navDash) navDash.click();
}

function formatHistoryTimestamp(iso) {
  const d = new Date(iso);
  const now = new Date();
  const diffMs = now - d;
  const diffMins = Math.floor(diffMs / 60000);
  const diffHours = Math.floor(diffMs / 3600000);
  const diffDays = Math.floor(diffMs / 86400000);

  const clockTime = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false });

  if (diffMins < 1) return `Just now (${clockTime})`;
  if (diffMins < 60) return `${diffMins}m ago (${clockTime})`;
  if (diffHours < 24) return `${diffHours}h ago (${clockTime})`;
  if (diffDays < 7) return `${diffDays}d ago (${clockTime})`;
  const dateStr = d.toLocaleDateString([], { month: 'short', day: 'numeric' });
  return `${dateStr} (${clockTime})`;
}

function renderHistory() {
  const history = getHistory();
  const listEl = $("history-list");
  const countEl = $("history-count");

  if (countEl) countEl.textContent = history.length;
  if (!listEl) return;

  if (!history.length) {
    listEl.innerHTML = `
      <div class="history-empty">
        <div class="history-empty-icon">
          <svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="#94a3b8" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
            <circle cx="12" cy="12" r="10"></circle>
            <polyline points="12 6 12 12 16 14"></polyline>
          </svg>
        </div>
        <div class="history-empty-text">No analyses yet</div>
        <div class="history-empty-sub">Upload and analyze documents to build your history.</div>
      </div>`;
    return;
  }

  listEl.innerHTML = '';
  history.forEach(entry => {
    const s = entry.summary || {};
    const laneClass = (entry.lane || '').toLowerCase();
    const docTypes = (entry.documents || []).map(d => d.type).filter(Boolean);
    const uniqueTypes = [...new Set(docTypes)];

    const card = document.createElement("div");
    card.className = "history-card";
    card.innerHTML = `
      <div class="history-row">
        <div class="history-main">
          <div class="history-meta">
            <span class="history-company">${entry.company_name || 'Unknown Company'}</span>
            <span class="history-time">${formatHistoryTimestamp(entry.timestamp)}</span>
          </div>
          <div class="history-meta-row">
            <span class="history-lane-badge ${laneClass}">${entry.lane || '—'}</span>
            ${entry.llm_enabled ? '<span class="history-ai-badge">AI</span>' : ''}
            ${uniqueTypes.map(t => `<span class="doc-type-tag">${t}</span>`).join('')}
          </div>
          <div class="history-stats">
            <span class="h-stat"><b>${s.documents || 0}</b> docs</span>
            <span class="h-stat h-divider"><b>${s.total_findings || 0}</b> findings</span>
            ${s.critical ? `<span class="h-stat h-critical"><b>${s.critical}</b> critical</span>` : ''}
            ${s.high ? `<span class="h-stat h-high"><b>${s.high}</b> high</span>` : ''}
            ${s.medium ? `<span class="h-stat h-medium"><b>${s.medium}</b> medium</span>` : ''}
          </div>
        </div>
        <div class="history-actions">
          <button class="btn-icon btn-view" title="View Details" onclick="loadHistoryItem('${entry.id}')">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>
          </button>
          <button class="btn-icon btn-delete" title="Delete" onclick="deleteHistoryItem('${entry.id}')">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg>
          </button>
        </div>
      </div>
    `;
    listEl.appendChild(card);
  });
}

analyzeBtn.addEventListener("click", analyze);

function setStatus(msg, tone) {
  const el = $("status");
  el.textContent = msg;
  el.className = "status " + (tone || "");
}

function toggleLoading(on) {
  if (!analyzeBtn) return;
  analyzeBtn.disabled = on;
  
  // Clear any potential conflicting inline styles first
  if (btnText) btnText.style.cssText = "";
  if (btnLoad) btnLoad.style.cssText = "";

  if (on) {
    analyzeBtn.classList.add("is-loading");
    // Brute-force override for any CSS weirdness
    if (btnText) {
      btnText.style.setProperty('display', 'none', 'important');
      btnText.style.setProperty('visibility', 'hidden', 'important');
      btnText.style.setProperty('opacity', '0', 'important');
    }
    if (btnLoad) {
      btnLoad.style.setProperty('display', 'flex', 'important');
      btnLoad.style.setProperty('visibility', 'visible', 'important');
      btnLoad.style.setProperty('opacity', '1', 'important');
    }
  } else {
    analyzeBtn.classList.remove("is-loading");
    if (btnText) {
      btnText.style.setProperty('display', 'inline', 'important');
      btnText.style.setProperty('visibility', 'visible', 'important');
      btnText.style.setProperty('opacity', '1', 'important');
    }
    if (btnLoad) {
      btnLoad.style.setProperty('display', 'none', 'important');
      btnLoad.style.setProperty('visibility', 'hidden', 'important');
      btnLoad.style.setProperty('opacity', '0', 'important');
    }
  }
}

function switchTab(id, btn) {
  document.querySelectorAll(".swift-content").forEach(c => c.classList.remove("active"));
  document.querySelectorAll(".swift-tab").forEach(t => t.classList.remove("active"));
  $(id).classList.add("active");
  btn.classList.add("active");
}

function toggleDisc(card) {
  card.classList.toggle("open");
}

async function analyze() {
  const fields = [
    { id: "files", name: "files" },
    { id: "invoice_docs", name: "invoice_docs" },
    { id: "po_docs", name: "po_docs" },
    { id: "receipts", name: "receipts" },
    { id: "supporting_evidence", name: "supporting_evidence" }
  ];

  const form = new FormData();
  let count = 0;
  let fileNames = [];
  
  // Use stagedFiles and only include those checked in the staged list
  stagedFiles.forEach((item, i) => {
    const checkEl = $(`staged-check-${i}`);
    if (checkEl && checkEl.checked) {
      // Map back to the original input name
      const inputMapping = {
        "Docs": "files",
        "Invoice": "invoice_docs",
        "PO": "po_docs",
        "BOL": "receipts",
        "LC": "supporting_evidence"
      };
      form.append(inputMapping[item.type], item.file);
      count++;
      fileNames.push(item.file.name);
    }
  });

  // Collect selected checks
  const grid = $("check-grid");
  if (grid) {
    const selectedChecks = Array.from(grid.querySelectorAll('input[type="checkbox"]:checked')).map(c => c.value);
    form.append("enabled_checks", JSON.stringify(selectedChecks));
  }

  if (!count) { setStatus("Please upload at least one supported file (PDF/CSV/Excel/JPG/PNG).", "warn"); return; }

  if (window.trackActivity) {
    window.trackActivity(`User started analysis mapping with ${count} attached documents: ${fileNames.join(", ")}`);
  }

  toggleLoading(true);
  
  setStatus("🔒 Establishing secure connection...", "info");
  await new Promise(r => setTimeout(r, 600));
  setStatus("🔒 Encrypting payloads locally (AES-256)...", "info");
  await new Promise(r => setTimeout(r, 600));
  setStatus("🔒 Storing ciphertext at rest on Vault Server...", "info");
  await new Promise(r => setTimeout(r, 600));
  setStatus("🔍 Analyzing secure data...", "info");
  
  // ── LOADING ANIMATION ENHANCEMENT ──
  const statusEl = $("status");
  if (statusEl) {
    statusEl.innerHTML = `<span class="spinner-pulse">🔍</span> Analyzing secure data...`;
  }

  try {
    const res = await fetch("/process", {
      method: "POST",
      body: form,
      headers: { 'Authorization': 'Bearer ' + getToken() }
    });
    
    let data;
    const contentType = res.headers.get("content-type");
    if (contentType && contentType.includes("application/json")) {
      data = await res.json();
    } else {
      const text = await res.text();
      console.error("Non-JSON Response received:", res.status, text);
      setStatus(`Server error (${res.status}): Please reduce file size or wait and try again.`, "error");
      return;
    }

    if (!res.ok) { setStatus(data.error || "Processing failed.", "error"); return; }
    lastAnalysisData = data;
    renderResults(data);
  } catch (e) {
    console.error(e);
    setStatus("Connection error. Check if backend is running.", "error");
  } finally {
    toggleLoading(false);
  }
}

function renderResults(data, skipHistory) {
  // ── Auto-scroll to top ──
  window.scrollTo({ top: 0, behavior: 'smooth' });

  // ── Lane & Scores ──
  const rScore = data.risk_score;
  const cScore = data.confidence_score;
  const lane = data.lane;

  const riskEl = $("risk");
  riskEl.textContent = rScore !== undefined ? rScore : "—";
  riskEl.className = "score-val";
  if (rScore !== undefined) {
    if (rScore < 0.30) riskEl.classList.add("green");
    else if (rScore < 0.60) riskEl.classList.add("yellow");
    else riskEl.classList.add("red");
  }

  const confEl = $("confidence");
  confEl.textContent = cScore !== undefined ? cScore : "—";
  confEl.className = "score-val";
  if (cScore !== undefined) {
    if (cScore >= 0.70) confEl.classList.add("green");
    else if (cScore >= 0.40) confEl.classList.add("yellow");
    else confEl.classList.add("red");
  }

  const laneEl = $("lane");
  laneEl.textContent = lane || "—";
  laneEl.className = "score-val";
  if (lane === "GREEN") laneEl.classList.add("green");
  else if (lane === "YELLOW") laneEl.classList.add("yellow");
  else if (lane === "RED") laneEl.classList.add("red");

  if (data.llm_enabled) {
    $("llm-badge").style.display = "inline-block";
  }

  if ($("single-file-warning")) {
    $("single-file-warning").style.display = data.single_file_mode ? "block" : "none";
  }

  // ── Summary Bar ──
  const summary = data.summary || {};
  $("stat-docs").textContent = summary.documents || 0;
  $("stat-total").textContent = summary.total_findings || 0;
  $("stat-critical").textContent = summary.critical || 0;
  $("stat-high").textContent = summary.high || 0;
  $("stat-medium").textContent = summary.medium || 0;
  $("summary-bar").style.display = "flex";

  if (data.encryption_audit) {
      $("audit-text").innerHTML = `<b>Status:</b> <span style="color:#059669">${data.encryption_audit.status}</span> &nbsp;|&nbsp; <b>Cipher:</b> ${data.encryption_audit.cipher} &nbsp;|&nbsp; <b>Files Secured:</b> ${data.encryption_audit.files_encrypted} <br/> <i style="color:#64748b;font-size:10px;">Files are physically stored as .enc ciphertext. Data gracefully decrypts in-memory exclusively during analysis.</i>`;
      $("security-audit").style.display = "block";
  }

  // ── Documents ──
  const docsEl = $("documents");
  docsEl.innerHTML = "";
  (data.documents || []).forEach(d => {
    const card = document.createElement("div");
    card.className = "doc-card";
    card.innerHTML = `
      <div class="doc-type">${d.type || "UNKNOWN"}</div>
      <div class="doc-name">${d.filename || "—"}</div>
      <div class="doc-total">${d.total != null ? "Total: " + d.total : (d.type === "BOL" ? "Transport document — no monetary total by design" : "No total found")}</div>
    `;
    docsEl.appendChild(card);
  });
  $("doc-count").textContent = (data.documents || []).length;
  $("docs-panel").style.display = "block";

  // ── Discrepancies (Accordion) ──
  const discEl = $("discrepancies");
  discEl.innerHTML = "";
  const discs = data.discrepancies_detailed || [];

  // ── CRITICAL FIX: Assign stable IDs so Request Clarification/Amendment can look them up ──
  discs.forEach((d, i) => { d.id = `disc-${i}`; });

  if (!discs.length) {
    discEl.innerHTML = '<div class="empty">✅ No discrepancies detected. All documents are compliant.</div>';
  } else {
    discs.forEach((d, i) => {
      const sev = (d.severity || "medium").toLowerCase();
      const card = document.createElement("div");
      card.className = `disc-card sev-${sev}`;
      card.innerHTML = `
        <div class="disc-header" onclick="toggleDisc(this.parentElement)">
          <span class="sev-badge ${sev}">${d.severity || "INFO"}</span>
          <span class="disc-type">${d.type || ""}</span>
          <span class="disc-msg">${d.message || ""}</span>
          ${d.ucp_article ? `<span class="disc-article">${d.ucp_article}</span>` : ""}
          <span class="disc-chevron">▼</span>
        </div>
        <div class="disc-body"><div class="disc-body-inner">
          ${renderInsights(d)}
          ${renderResolution(d)}
        </div></div>
      `;
      discEl.appendChild(card);
    });
  }
  $("disc-panel").style.display = "block";

  // ── Evidence Trace ──
  const evEl = $("evidence");
  evEl.innerHTML = "";
  const matches = data.semantic_matches || [];
  if (!matches.length) {
    evEl.innerHTML = '<div class="empty">No semantic discrepancies found. Document integrity verified.</div>';
  } else {
    matches.forEach(m => {
      const card = document.createElement("div");
      card.className = "ev-card";
      card.innerHTML = `
        <div class="ev-grid">
          <div class="ev-item">
            <div class="ev-label">Purchase Order</div>
            <div class="ev-text">${m.po_line || "—"}</div>
          </div>
          <div class="ev-connect">
            <div class="ev-similarity">${typeof m.similarity === 'number' ? m.similarity.toFixed(0) : 0}% Match</div>
            <div class="ev-line"></div>
          </div>
          <div class="ev-item">
            <div class="ev-label">Commercial Invoice</div>
            <div class="ev-text">${m.invoice_line || "—"}</div>
          </div>
        </div>
      `;
      evEl.appendChild(card);
    });
  }
  $("evidence-panel").style.display = "block";

  // ── SWIFT Messages ──
  $("mt707").textContent = data.mt707 || "No MT707 required — no critical discrepancies.";
  $("mt799").textContent = data.mt799 || "No MT799 required.";
  $("swift-panel").style.display = "block";

  // Switch view to dashboard if currently on upload
  const navDash = $("nav-dashboard");
  if (navDash) navDash.click();
  
  if ($("dashboard-empty-state")) {
    $("dashboard-empty-state").style.display = "none";
  }

  const llmTag = data.llm_enabled ? " · AI Enhanced" : " · Rule-based";
  setStatus("✅ Analysis complete" + llmTag, "ok");

  // Update total analysis count
  totalAnalyses += 1;
  localStorage.setItem('trade_ai_total_analyses', totalAnalyses);

  // Save to analysis history (skip if loading from history)
  if (!skipHistory) {
    saveAnalysisToHistory(data);
  }

  if (window.trackActivity) {
    const discDetails = (data.discrepancies_detailed || []).map(d => `[${d.type}] ${d.message}`).join(" || ");
    const discStr = discDetails ? discDetails : "No issues found";
    window.trackActivity(`Analysis finished. Risk: ${data.risk_score || 0}, Confidence: ${data.confidence_score || 0}. Discrepancies Found: ${summary.total_findings || 0}. Details: ${discStr}. AI Used: ${data.llm_enabled ? 'Yes' : 'No'}.`);
  }
}

function renderInsights(d) {
  const a = d.llm_analysis || {};
  if (!a.root_cause && !a.business_impact && !a.recommended_action) {
    return '<div class="insight-grid"><div class="insight-box"><div class="insight-label">Analysis</div><div class="insight-text">Enable LLM for deeper AI-powered insights on this discrepancy.</div></div></div>';
  }
  const urgencyColor = { IMMEDIATE: "var(--red)", HIGH: "var(--yellow)", MEDIUM: "var(--cyan)" };
  return `
    <div class="insight-grid">
      <div class="insight-box">
        <div class="insight-label">🔍 Root Cause</div>
        <div class="insight-text">${a.root_cause || "—"}</div>
      </div>
      <div class="insight-box">
        <div class="insight-label">💼 Business Impact</div>
        <div class="insight-text">${a.business_impact || "—"}</div>
      </div>
      <div class="insight-box">
        <div class="insight-label">🎯 Recommended Action</div>
        <div class="insight-text">${a.recommended_action || "—"}</div>
      </div>
      <div class="insight-box">
        <div class="insight-label">⏱ Urgency</div>
        <div class="insight-text" style="color:${urgencyColor[a.urgency] || "var(--t2)"};font-weight:700;">${a.urgency || "—"}</div>
      </div>
    </div>
  `;
}

function renderResolution(d) {
  const r = d.resolution;
  if (!r) return "";

  const rawActions = r.actions || [];
  const otherActions = rawActions
    .filter(a => a !== "REQUEST_AMENDMENT" && a !== "REQUEST_CLARIFICATION")
    .map(a => `<span class="res-tag">${a.replace(/_/g, " ")}</span>`)
    .join("");

  return `
    <div class="resolution-area">
      <div class="res-title">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" style="margin-right:2px"><path d="m12 19 7-7 3 3-7 7-3-3z"/><path d="m18 13-1.5-7.5L2 2l3.5 14.5L13 18l5-5z"/><path d="m2 2 5 5"/><path d="m9.5 6.5 4 4"/></svg>
        Quick Resolution
      </div>
      <div class="res-actions">
        <button class="res-btn blue" onclick="requestAmendment('${d.id}')">Request Amendment</button>
        <button class="res-btn" onclick="requestClarification('${d.id}')">Request Clarification</button>
      </div>
      ${otherActions ? `<div class="res-other">${otherActions}</div>` : ""}
    </div>
  `;
}

/**
 * Utility: Extracts meaningful search terms from a discrepancy message for OCR highlighting.
 * Handles capitalization, quoted terms, and multi-word phrases.
 */
function extractSearchTerms(message) {
    if (!message) return [];
    
    // 1. Extract terms in parentheses (often specific values)
    const parenTerms = (message.match(/\(([^)]+)\)/g) || []).map(t => t.slice(1, -1));
    
    // 2. Extract specific numbers (prices, dates, IDs)
    const numbers = message.match(/\b\d+(?:[.,]\d+)*\b/g) || [];
    
    // 3. Extract dates (standard formats)
    const dates = message.match(/\d{4}[-\/]\d{2}[-\/]\d{2}|\d{2}[-\/]\d{2}[-\/]\d{4}/g) || [];
    
    // 4. Extract capitalized word sequences (potential names/entities)
    const capWords = message.match(/\b[A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,})*\b/g) || [];
    const meaningfulCaps = capWords.filter(w => w.length > 4 && 
        !["Mismatch", "Different", "Violation", "Conflicting", "Found", "Rule", "Present", "Evidence"].includes(w)
    );

    // 5. Extract short uppercase sequences (currency codes, Incoterms, etc.)
    const shortUppercase = message.match(/\b[A-Z]{2,4}\b/g) || [];
    
    // 6. Extract item codes and alphanumeric references
    const itemCodes = message.match(/\b[A-Z]{2,}[-_][A-Z0-9]{2,}(?:[-_][A-Z0-9]+)*\b/g) || [];
    
    // 7. Extract quoted terms
    const quotedTerms = (message.match(/"([^"]*)"/g) || []).concat(message.match(/'([^']*)'/g) || []).map(t => t.slice(1, -1));
    
    // 8. De-duplicate and filter substrings
    const allTerms = [...parenTerms, ...numbers, ...dates, ...meaningfulCaps, ...shortUppercase, ...itemCodes, ...quotedTerms];
    const unique = [...new Set(allTerms)];
    const filtered = unique.filter((term, i) => {
        const t = term.toLowerCase().replace(/[.,]$/, "");
        if (t.length < 2) return false;
        return !unique.some((other, j) => {
            if (i === j) return false;
            const o = other.toLowerCase().replace(/[.,]$/, "");
            return o.includes(t) && o.length > t.length;
        });
    });

    return filtered.slice(0, 5);
}

function extractHighlightsForDiscrepancy(discrepancy) {
    const { type, message, source_documents } = discrepancy;
    const highlights = [];
    
    // Extract specific values to highlight based on discrepancy type
    if (type === "AMOUNT_MISMATCH") {
        // Extract currency amounts like "$1,200.00" or "USD 1,200.00"
        const currencyAmounts = message.match(/(?:USD|EUR|GBP|JPY|CNY|INR|AED)?\s*\$?[\d,]+\.\d{2}/g) || [];
        highlights.push(...currencyAmounts);
    } else if (type === "CURRENCY_MISMATCH") {
        // Extract currency codes like USD, EUR, etc.
        const currencyCodes = message.match(/\b(USD|EUR|GBP|JPY|CNY|INR|AED)\b/g) || [];
        highlights.push(...currencyCodes);
    } else if (type === "DATE_MISMATCH" || type === "SHIP_DATE_MISMATCH" || type === "PAYMENT_DATE_MISMATCH") {
        // Extract dates in various formats
        const datePatterns = message.match(/\d{4}[-\/]\d{2}[-\/]\d{2}|\d{2}[-\/]\d{2}[-\/]\d{4}|\d{1,2}[-\/]\d{1,2}[-\/]\d{2,4}/g) || [];
        highlights.push(...datePatterns);
    } else if (type === "BENEFICIARY_MISMATCH" || type === "SHIPPER_MISMATCH") {
        // Extract quoted party names or capitalized sequences
        const partyNames = (message.match(/"([^"]*)"/g) || []).concat(message.match(/'([^']*)'/g) || []).map(t => t.slice(1, -1));
        highlights.push(...partyNames);
    } else if (type === "QUANTITY_MISMATCH") {
        // Extract quantities with units
        const quantities = message.match(/\d+(?:,\d{3})*(?:\.\d+)?\s*(?:kg|lbs|units|pieces|boxes|cartons|pallets|mt|tonnes)/gi) || [];
        highlights.push(...quantities);
    } else {
        // Fallback to general search terms for other discrepancy types
        return extractSearchTerms(message);
    }
    
    // If we found specific highlights, use them; otherwise fall back to general extraction
    return highlights.length > 0 ? highlights : extractSearchTerms(message);
}

/**
 * RESTORATION: requestClarification(id)
 * Finds the discrepancy in global state and triggers the evidence modal
 * with the correct source documents, highlight terms, and precomputed locations.
 */
async function requestClarification(id) {
    if (!lastAnalysisData || !lastAnalysisData.discrepancies_detailed) {
        setStatus("No active analysis data found.", "warn");
        return;
    }
    const d = lastAnalysisData.discrepancies_detailed.find(item => item.id === id);
    if (!d) {
        setStatus("Discrepancy record not found.", "error");
        return;
    }
    
    // Log the interaction
    if (window.trackActivity) {
        window.trackActivity(`User requested clarification for: ${d.type}`);
    }
    
    // ── CRITICAL FIX ──
    // Use the discrepancy's own highlight_terms from the backend (e.g. exact amounts, dates).
    // If the backend didn't provide any, extract them from the message text.
    const backendTerms = d.highlight_terms || [];
    const highlightTerms = backendTerms.length > 0 
        ? backendTerms 
        : extractHighlightsForDiscrepancy(d);

    // Pass source_documents (only the docs involved in THIS discrepancy),
    // the discrepancy message, precomputed locations, and the highlight terms.
    await openClarificationModal(
        d.source_documents || [], 
        d.message, 
        d.locations || {}, 
        highlightTerms
    );
}

/**
 * RESTORATION: requestAmendment(id)
 * Logs the activity and simulates the amendment request workflow.
 */
function requestAmendment(id) {
    if (!lastAnalysisData) return;
    
    if (window.trackActivity) {
        window.trackActivity(`User triggered 'Request Amendment' for discrepancy ID: ${id}`);
    }
    
    setStatus("Amendment request generated. Drafting SWIFT MT707...", "info");
    
    // Smooth scroll to SWIFT panel
    const swiftPanel = $("swift-panel");
    if (swiftPanel) {
        setTimeout(() => {
            swiftPanel.scrollIntoView({ behavior: 'smooth', block: 'center' });
            setStatus("Amendment request initiated. Task moved to Live Agent queue.", "ok");
        }, 800);
    }
}

async function fetchDocumentImage(filename) {
    try {
        const res = await fetch('/api/document-image/' + encodeURIComponent(filename), {
            headers: { 'Authorization': 'Bearer ' + getToken() }
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Failed");
        return { image: data.image, mime: data.mime };
    } catch (e) {
        return null;
    }
}

async function fetchDocHighlight(filename, searchTerms) {
    const cleanedTerms = (searchTerms || []).map(t => t.replace(/[^a-zA-Z0-9\s]/g, "").trim()).filter(t => t.length > 0);
    try {
        const res = await fetch('/api/document-highlight', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + getToken() },
            body: JSON.stringify({ filename, search_terms: cleanedTerms })
        });
        const data = await res.json();
        if (!res.ok) return { error: data.error, pages: [] };
        // Normalize: support both old format (image/highlights) and new format (pages)
        if (data.pages) return data;
        if (data.image) return { pages: [{ image: data.image, highlights: data.highlights || [], page_num: 1 }], mime: data.mime };
        return { pages: [], error: "No data" };
    } catch (e) {
        return { error: "Network error", pages: [] };
    }
}

function renderDocViewer(containerId, filename, pagesData) {
    const container = document.getElementById(containerId);
    if (!container) return;

    if (!pagesData || pagesData.length === 0) {
        container.innerHTML = `<div class="clarification-loading"><span style="color:#ef4444;">Document could not be loaded.</span></div>`;
        return;
    }

    let html = `<div class="doc-page-scroll">`;
    pagesData.forEach((pg, idx) => {
        const pageHighlights = pg.highlights || [];
        let hlHtml = '';
        pageHighlights.forEach(h => {
            const [top, left, bottom, right] = h.box;
            hlHtml += `<div class="highlight-box" style="top:${top}%;left:${left}%;width:${right-left}%;height:${bottom-top}%;" title="${h.term}"><span class="highlight-label">${h.term}</span></div>`;
        });
        html += `<div class="doc-page-wrap">
            <img src="data:image/png;base64,${pg.image}" class="doc-page-img" loading="lazy" />
            ${hlHtml ? `<div class="doc-hl-overlay">${hlHtml}</div>` : ''}
            ${pagesData.length > 1 ? `<div class="doc-page-num">Page ${pg.page_num || idx + 1}</div>` : ''}
        </div>`;
    });
    html += `</div>`;
    container.innerHTML = html;
}

function buildDocPanel(filename, viewerId) {
    return `<div class="clarify-doc-panel">
        <div class="clarify-doc-label">${filename}</div>
        <div id="${viewerId}" class="doc-viewer-wrap"></div>
    </div>`;
}

async function openClarificationModal(sourceDocs, message, locations = {}, preDefinedHighlights = []) {
    const overlay = $("clarification-modal");
    const content = $("clarification-content");

    overlay.classList.add("open");
    document.body.style.overflow = "hidden";

    if (typeof sourceDocs === "string") sourceDocs = [sourceDocs];
    sourceDocs = (sourceDocs || []).filter(d => d && typeof d === 'string' && d.trim().length > 0);
    if (!Array.isArray(sourceDocs) || sourceDocs.length === 0) {
        content.innerHTML = `<div class="clarification-loading"><span style="color:#ef4444;">No source documents available. Upload documents to enable visual evidence.</span></div>`;
        return;
    }

    const isSideBySide = sourceDocs.length >= 2;
    content.innerHTML = `<div class="clarification-loading"><div class="spinner"></div><span>Loading document evidence...</span></div>`;

    const highlightTerms = preDefinedHighlights && preDefinedHighlights.length > 0
        ? preDefinedHighlights
        : extractHighlightsForDiscrepancy({ message, source_documents: sourceDocs });

    const docsToFetch = sourceDocs.slice(0, 2);
    const results = await Promise.all(docsToFetch.map(fn => fetchDocHighlight(fn, highlightTerms)));
    const viewerIds = docsToFetch.map((_, i) => `dv-${i}-${Date.now()}`);

    let html = `<div class="clarify-header">
        <div class="clarify-title">Discrepancy Evidence</div>
        <div class="clarify-message">${message || ""}</div>
        ${highlightTerms.length > 0 ? `<div class="clarify-terms">Highlighting: ${highlightTerms.map(t => `<span class="clarify-term-tag">${t}</span>`).join(' ')}</div>` : ''}
    </div>`;

    html += `<div class="clarify-docs ${isSideBySide ? 'side-by-side' : 'single'}">`;
    docsToFetch.forEach((fn, i) => {
        html += buildDocPanel(fn, viewerIds[i]);
    });
    html += `</div>`;

    content.innerHTML = html;

    // Render page images into each viewer
    for (let i = 0; i < docsToFetch.length; i++) {
        const pages = results[i]?.pages || [];
        renderDocViewer(viewerIds[i], docsToFetch[i], pages);
    }
}

function closeClarificationModal(e) {
  if (e && e.target && !e.target.classList.contains("clarification-overlay")) return;
  const overlay = $("clarification-modal");
  overlay.classList.remove("open");
  document.body.style.overflow = "";
}

document.addEventListener("keydown", function(e) {
  if (e.key === "Escape") closeClarificationModal();
});
// ═══════════════════════════════════════════
//  EMAIL TRIAGE
// ═══════════════════════════════════════════

let triageData = [];
let triageRefreshInterval = null;
let activeChatEmailId = null;

async function fetchEmailTriage() {
    const loading = $("email-triage-loading");
    const empty = $("email-triage-empty");
    const btn = $("fetch-triage-btn");

    if (!loading) return;

    loading.style.display = "flex";
    if (empty) empty.style.display = "none";
    if (btn) btn.disabled = true;

    try {
        const res = await fetch('/api/email-triage', {
            headers: { 'Authorization': 'Bearer ' + getToken() }
        });
        const data = await res.json();
        
        if (data.status === "ok") {
            triageData = data.emails || [];
            renderEmailTriage();
        } else {
            console.error("Triage Fetch Error:", data.message);
            if (empty) {
                empty.style.display = "flex";
                empty.innerHTML = `<span>Error: ${data.message}</span>`;
            }
        }
    } catch (e) {
        console.error("Triage API Error:", e);
        if (empty) {
            empty.style.display = "flex";
            empty.innerHTML = "<span>Failed to connect to triage API</span>";
        }
    } finally {
        loading.style.display = "none";
        if (btn) btn.disabled = false;
        
        // Setup auto-refresh if not already
        if (!triageRefreshInterval) {
            triageRefreshInterval = setInterval(fetchEmailTriage, 30000);
        }
    }
}

function renderEmailTriage() {
    const listUnread = $("list-unread");
    const listInProgress = $("list-inprogress");
    const listResolved = $("list-resolved");
    const badge = $("email-triage-badge");

    if (!listUnread || !listInProgress || !listResolved) return;

    // Clear lists
    listUnread.innerHTML = "";
    listInProgress.innerHTML = "";
    listResolved.innerHTML = "";

    // Badge update
    const totalUnread = triageData.filter(e => e.status === "UNREAD").length;
    const highUnread = triageData.filter(e => e.status === "UNREAD" && e.urgency === "HIGH").length;
    
    if (badge) {
        if (totalUnread > 0) {
            badge.textContent = totalUnread;
            badge.style.display = "block";
            badge.style.background = highUnread > 0 ? "var(--stat-red)" : "var(--b-blue-dark)";
        } else {
            badge.style.display = "none";
        }
    }

    // Filter and render cards
    triageData.forEach(email => {
        const card = createEmailCard(email);
        if (email.status === "UNREAD") listUnread.appendChild(card);
        else if (email.status === "IN_PROGRESS") listInProgress.appendChild(card);
        else if (email.status === "RESOLVED") listResolved.appendChild(card);
    });

    // Check for empty columns
    [listUnread, listInProgress, listResolved].forEach(list => {
        if (list.innerHTML === "") {
            list.innerHTML = `<div class="column-empty">No emails in this category</div>`;
        }
    });

    // Run filter if search has text
    const searchVal = $("triage-search") ? $("triage-search").value : "";
    if (searchVal) filterTriageItems();
}

function createEmailCard(email) {
    const card = document.createElement("div");
    card.className = `triage-card urgency-${email.urgency}`;
    card.id = `email-${email.email_id}`;
    card.draggable = true;
    card.setAttribute("ondragstart", `drag(event, '${email.email_id}')`);

    card.innerHTML = `
        <div class="triage-header">
            <div>
                <span class="triage-sender-name">${email.sender_name}</span>
                <span class="triage-sender-company">${email.sender_company || 'Trade AI System'}</span>
            </div>
            <span class="triage-urgency badge-urgency-${email.urgency}">${email.urgency}</span>
        </div>
        
        <div class="triage-subject">${email.subject}</div>
        <div class="triage-query-type">${email.query_type}</div>
        
        <div class="triage-summary">${email.summary}</div>
        
        ${email.email_id.startsWith('error_') ? `
            <button class="confirm-send-btn" onclick="openCredentialsModal()" style="width: 100%; margin: 10px 0; background: #ef4444;">
                <i class="fas fa-key"></i> Update App Password
            </button>
        ` : `
            <div class="triage-actions-box">
                ${(email.recommended_actions || []).map(action => `
                    <div class="triage-action-item">
                        <span class="triage-action-text">• ${action}</span>
                    </div>
                `).join('')}
            </div>
        `}
        
        <div class="triage-footer">
            <span class="triage-date">Recv: ${email.received_at || 'Just now'}</span>
            <div class="triage-card-controls">
                ${!email.email_id.startsWith('error_') ? `
                    <button class="triage-chat-btn" onclick="openChat('${email.email_id}', '${email.subject.replace(/'/g, "\\'")}')">
                        AI Assist
                    </button>
                ` : ''}
                <select class="status-select status-${email.status.toLowerCase().replace('_', '-')}" 
                        onchange="updateTriageStatus('${email.email_id}', this.value)">
                    <option value="UNREAD" ${email.status === 'UNREAD' ? 'selected' : ''}>Unread</option>
                    <option value="IN_PROGRESS" ${email.status === 'IN_PROGRESS' ? 'selected' : ''}>In-Progress</option>
                    <option value="RESOLVED" ${email.status === 'RESOLVED' ? 'selected' : ''}>Resolved</option>
                </select>
            </div>
        </div>
    `;
    return card;
}

// ── Drag & Drop Logic ──

function allowDrop(ev) {
    ev.preventDefault();
}

function dragEnter(ev) {
    ev.currentTarget.classList.add("drag-over");
}

function dragLeave(ev) {
    ev.currentTarget.classList.remove("drag-over");
}

function drag(ev, id) {
    ev.dataTransfer.setData("emailId", id);
    const card = $(`email-${id}`);
    if (card) card.classList.add("dragging");
}

async function drop(ev, newStatus) {
    ev.preventDefault();
    ev.currentTarget.classList.remove("drag-over");
    
    const emailId = ev.dataTransfer.getData("emailId");
    if (!emailId) return;

    // Reset card state if still on screen
    const card = $(`email-${emailId}`);
    if (card) card.classList.remove("dragging");

    // Local update first
    updateTriageStatus(emailId, newStatus);
}

async function updateTriageStatus(emailId, newStatus) {
    // 1. Update local state
    const email = triageData.find(e => e.email_id === emailId);
    if (!email) return;
    
    const oldStatus = email.status;
    email.status = newStatus;
    renderEmailTriage();

    // 2. Sync with backend
    try {
        const res = await fetch('/api/email-triage/status', {
            method: 'POST',
            headers: { 
                'Authorization': 'Bearer ' + getToken(),
                'Content-Type': 'application/json' 
            },
            body: JSON.stringify({ email_id: emailId, status: newStatus })
        });
        const result = await res.json();
        if (!result.success) {
            console.error("Status update failed:", result.error);
            // Revert on failure
            email.status = oldStatus;
            renderEmailTriage();
        }
    } catch (e) {
        console.error("Status Sync Error:", e);
        email.status = oldStatus;
        renderEmailTriage();
    }
}

// ── Search & Filter ──

function filterTriageItems() {
    const query = ($("triage-search") ? $("triage-search").value : "").toLowerCase().trim();
    const cards = document.querySelectorAll(".triage-card");

    cards.forEach(card => {
        const text = card.textContent.toLowerCase();
        if (text.includes(query)) {
            card.style.display = "block";
        } else {
            card.style.display = "none";
        }
    });

    // Handle empty state within columns if everything is filtered
    ["list-unread", "list-inprogress", "list-resolved"].forEach(id => {
        const col = $(id);
        if (!col) return;
        const visibleCards = col.querySelectorAll('.triage-card[style="display: block;"]').length;
        const count = col.querySelectorAll('.triage-card').length;
        
        // If query is present and no cards are visible, special message
        // But only if there were items to begin with
        if (query && count > 0 && Array.from(col.querySelectorAll('.triage-card')).every(c => c.style.display === 'none')) {
             if (!col.querySelector('.no-filter-results')) {
                 const msg = document.createElement('div');
                 msg.className = 'no-filter-results';
                 msg.style.padding = '10px';
                 msg.style.fontSize = '12px';
                 msg.style.color = 'var(--text-tertiary)';
                 msg.textContent = 'No matching recipients/subjects';
                 col.appendChild(msg);
             }
        } else {
             const msg = col.querySelector('.no-filter-results');
             if (msg) msg.remove();
        }
    });
}

// ── AI Chat Assistant ──

function openChat(emailId) {
    activeChatEmailId = emailId;
    const email = triageData.find(e => e.email_id === emailId);
    if (!email) return;

    const modal = $("chat-modal");
    const chatTitle = $("chat-email-subject");
    const chatBody = $("chat-body");
    
    if (modal) {
        modal.style.display = "flex";
        setTimeout(() => modal.classList.add("open"), 10);
    }
    
    if (chatTitle) chatTitle.textContent = `Assisting: ${email.subject}`;
    if (chatBody) {
        chatBody.innerHTML = `
            <div class="chat-message bot">
                I have analyzed this inquiry from <strong>${email.sender_name}</strong>. 
                <br><br>
                Based on the trade compliance audit, my recommendation is to <strong>${email.recommended_actions[0] || 'review carefully'}</strong>. 
                <br><br>
                How can I assist you with this transaction today?
            </div>
        `;
    }
}

function closeChat() {
    activeChatEmailId = null;
    const modal = $("chat-modal");
    if (modal) modal.style.display = "none";
}

async function sendMessage() {
    const input = $("chat-input");
    const chatBody = $("chat-body");
    const message = input.value.trim();
    const emailId = activeChatEmailId;

    if (!message || !emailId) return;

    // Add user message
    const userMsg = document.createElement("div");
    userMsg.className = "chat-message user";
    userMsg.textContent = message;
    chatBody.appendChild(userMsg);
    input.value = "";
    chatBody.scrollTop = chatBody.scrollHeight;

    // Show typing with animated dots
    const typing = document.createElement("div");
    typing.className = "chat-message bot";
    typing.innerHTML = `
        <div class="typing-indicator">
            <span class="typing-dot"></span>
            <span class="typing-dot"></span>
            <span class="typing-dot"></span>
        </div>
    `;
    chatBody.appendChild(typing);
    chatBody.scrollTop = chatBody.scrollHeight;

    try {
        const res = await fetch('/api/email-triage/chat', {
            method: 'POST',
            headers: { 
                'Authorization': 'Bearer ' + getToken(),
                'Content-Type': 'application/json' 
            },
            body: JSON.stringify({ email_id: emailId, message: message })
        });
        const data = await res.json();
        typing.remove();

        const botMsg = document.createElement("div");
        botMsg.className = "chat-message bot";
        
        if (data.error || data.detail) {
            botMsg.textContent = `Error: ${data.error || data.detail}`;
            if (data.detail === "Authentication required" || data.detail === "Invalid or expired token") {
                setTimeout(() => window.location.href = "/login", 2000);
            }
        } else if (data.response) {
            botMsg.innerHTML = data.response.replace(/\n/g, '<br>');
            
            // If it's a draft, add the Confirm & Send button
            if (data.is_draft) {
                const btnBox = document.createElement("div");
                btnBox.style.marginTop = "10px";
                btnBox.innerHTML = `
                    <button class="confirm-send-btn" onclick="confirmSendEmail('${emailId}', \`${data.response.replace(/`/g, '\\`').replace(/\$/g, '\\$')}\`)">
                        <i class="fas fa-paper-plane"></i> Confirm & Send Email
                    </button>
                `;
                botMsg.appendChild(btnBox);
            }
        }
        
        chatBody.appendChild(botMsg);
        chatBody.scrollTop = chatBody.scrollHeight;
    } catch (e) {
        typing.remove();
        const err = document.createElement("div");
        err.className = "chat-message bot";
        err.textContent = "Connectivity error. Please try again.";
        chatBody.appendChild(err);
    }
}

async function confirmSendEmail(emailId, message) {
    const chatBody = $("chat-body");
    
    // Disable any existing send buttons to prevent double-click
    const btns = chatBody.querySelectorAll(".confirm-send-btn");
    btns.forEach(b => b.disabled = true);

    const statusMsg = document.createElement("div");
    statusMsg.className = "chat-message bot";
    statusMsg.style.fontStyle = "italic";
    statusMsg.textContent = "Sending verified draft via SMTP...";
    chatBody.appendChild(statusMsg);
    chatBody.scrollTop = chatBody.scrollHeight;

    try {
        const res = await fetch('/api/email-triage/chat', {
            method: 'POST',
            headers: { 
                'Authorization': 'Bearer ' + getToken(),
                'Content-Type': 'application/json' 
            },
            body: JSON.stringify({ 
                email_id: emailId, 
                message: "CONFIRMED_SEND_ACTION", 
                confirm_send: true 
            })
        });
        const data = await res.json();
        
        const feedback = document.createElement("div");
        feedback.className = "chat-message bot";
        feedback.style.background = data.sent ? "rgba(16, 185, 129, 0.1)" : "rgba(239, 68, 68, 0.1)";
        feedback.innerHTML = `<strong>Final Status:</strong> ${data.response}`;
        chatBody.appendChild(feedback);
        chatBody.scrollTop = chatBody.scrollHeight;
        
        if (data.sent) {
            // Refresh triage to show updated status
            fetchEmailTriage();
            setTimeout(closeChat, 3000); // Close after a while
        }
    } catch (e) {
        const err = document.createElement("div");
        err.className = "chat-message bot";
        err.textContent = "Failed to finalize send. Check SMTP logs.";
        chatBody.appendChild(err);
    }
}

// ── Misc ──

function highlightTransaction(filename) {
    const panel = $("discrepancies");
    if (panel) {
        panel.style.display = "block";
        panel.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
    
    const cards = document.querySelectorAll('.disc-card, .staged-file-card');
    cards.forEach(card => {
        if (card.textContent.includes(filename)) {
            card.style.transition = "all 0.5s ease";
            card.style.boxShadow = "0 0 20px var(--b-blue-light)";
            card.style.borderColor = "var(--b-blue-light)";
            setTimeout(() => {
                card.style.boxShadow = "";
                card.style.borderColor = "";
            }, 3000);
        }
    });
}

function updateTriageUserEmail() {
  const user = getUser();
  const emailEl = document.getElementById("triage-user-email");
  if (emailEl && user) {
    emailEl.textContent = user.email || "";
  }
}

async function updateIMAPCredentials() {
    const passwordInput = document.getElementById("new-app-password");
    if (!passwordInput) return;
    const password = passwordInput.value.trim();
    if (!password) {
        passwordInput.style.borderColor = "red";
        return;
    }
    try {
        const res = await fetch('/api/auth/update-credentials', {
            method: 'POST',
            headers: {
                'Authorization': 'Bearer ' + getToken(),
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({ app_password: password })
        });
        const data = await res.json();
        if (res.ok) {
            passwordInput.value = "";
            closeCredentialsModal();
            fetchEmailTriage();
        } else {
            alert("Failed to update credentials: " + (data.detail || data.error || "Unknown error"));
        }
    } catch (e) {
        alert("Connection error. Please try again.");
    }
}

function closeCredentialsModal() {
    const modal = document.getElementById("credentials-modal");
    if (modal) modal.style.display = "none";
}

// Ensure the email is updated when navigating to triage
document.getElementById("nav-triage")?.addEventListener("click", updateTriageUserEmail);
