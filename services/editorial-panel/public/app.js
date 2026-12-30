const STATE_LABELS = {
  draft_generated: "Borrador generado",
  pending_human_review: "Pendiente de revisión humana",
  approved_for_publish: "Aprobado para publicación",
  discarded: "Bloqueado / Descartado",
  rejected_editorial: "Rechazado editorial",
  published: "Publicado",
  retracted: "Retractado",
};

const DOMAIN_LABELS = {
  ai_tech: "IA y Tecnología",
  medicine_health: "Medicina y Salud",
  ai_medicine: "IA aplicada a Medicina",
  biomedical_research: "Investigación Biomédica",
};

let currentPolicy = null;
let allStories = [];
let selectedStateFilter = "";
let selectedStoryId = null;

function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "className") {
      node.className = String(v);
    } else if (k === "text") {
      node.textContent = String(v);
    } else {
      node.setAttribute(k, v === true ? "" : String(v));
    }
  }
  for (const child of children) {
    if (child !== null && child !== undefined) {
      node.append(typeof child === "string" ? document.createTextNode(child) : child);
    }
  }
  return node;
}

function showStatus(message, isError = false) {
  const banner = document.getElementById("status-banner");
  banner.hidden = false;
  banner.textContent = message;
  banner.style.borderColor = isError ? "var(--danger)" : "var(--brand)";
}

async function apiJson(url, options = {}) {
  const resp = await fetch(url, options);
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.detail || `HTTP ${resp.status}`);
  }
  return data;
}

function renderPolicy() {
  if (!currentPolicy) return;
  const pill = document.getElementById("kill-status-pill");
  const btn = document.getElementById("btn-kill-toggle");
  const active = Boolean(currentPolicy.global_auto_publish_kill_switch);
  pill.textContent = active ? "KILL SWITCH ACTIVO" : "Publicación según políticas";
  pill.className = `pill ${active ? "pill-danger" : "pill-ok"}`;
  btn.textContent = active ? "Desactivar Kill Switch" : "DETENER TODO (Kill Switch)";

  document.getElementById("toggle-tech").checked = Boolean(
    currentPolicy.tech_auto_publish_enabled
  );
  document.getElementById("toggle-med").checked = Boolean(
    currentPolicy.medical_auto_publish_enabled
  );
}

function filteredStories() {
  const q = document.getElementById("search-input").value.trim().toLowerCase();
  const domain = document.getElementById("domain-filter").value;
  return allStories.filter((story) => {
    if (selectedStateFilter && story.editorial_state !== selectedStateFilter) return false;
    if (domain && story.domain !== domain) return false;
    if (q) {
      const hay = [
        story.title,
        story.identifiers?.doi,
        story.identifiers?.pmid,
        story.identifiers?.arxiv_id,
        story.primary_source?.publisher,
      ]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

function statePillClass(state) {
  if (state === "approved_for_publish" || state === "published") return "pill-ok";
  if (state === "discarded" || state === "rejected_editorial" || state === "retracted") {
    return "pill-danger";
  }
  return "pill-warn";
}

function renderStoryList() {
  const list = document.getElementById("story-list");
  const items = filteredStories();
  document.getElementById("story-count").textContent = String(items.length);
  list.replaceChildren();

  if (!items.length) {
    list.append(el("li", { className: "empty-state", text: "Sin noticias para este filtro." }));
    return;
  }

  for (const story of items) {
    const btn = el(
      "button",
      {
        type: "button",
        className: "story-card",
        "aria-current": story.story_id === selectedStoryId ? "true" : "false",
      },
      [
        el("div", { className: "badges-row" }, [
          el("span", {
            className: `pill ${statePillClass(story.editorial_state)}`,
            text: STATE_LABELS[story.editorial_state] || story.editorial_state,
          }),
          el("span", {
            className: `pill ${story.risk_level === "HIGH" ? "pill-danger" : story.risk_level === "MEDIUM" ? "pill-warn" : "pill-ok"}`,
            text: `Riesgo ${story.risk_level}`,
          }),
          story.voiceover
            ? el("span", { className: "pill pill-ok", text: "Audio humano listo" })
            : null,
        ]),
        el("p", { className: "story-card-title", text: story.title }),
        el("div", { className: "score-pair" }, [
          el("div", { className: "score-box" }, [
            document.createTextNode("Rigor científico"),
            el("strong", { text: `${story.scientific_reliability_score} / 100` }),
          ]),
          el("div", { className: "score-box" }, [
            document.createTextNode("Potencial viral"),
            el("strong", { text: `${story.viral_potential_score} / 100` }),
          ]),
        ]),
      ]
    );
    btn.addEventListener("click", () => selectStory(story.story_id));
    list.append(el("li", {}, [btn]));
  }
}

function estimateTeleprompterLocal(text) {
  const words = (text || "").trim().match(/[\p{L}\p{N}]+/gu) || [];
  const wordCount = words.length;
  const duration = Math.round(((wordCount / 145) * 60 + 2.0) * 10) / 10;
  const formats = [];
  if (duration >= 15 && duration <= 58) formats.push("youtube_short");
  if (duration >= 15 && duration <= 75) formats.push("instagram_reel", "tiktok");
  if (duration >= 30 && duration <= 140) formats.push("x_video");
  if (duration >= 180) formats.push("youtube_long");
  if (!formats.length) formats.push("needs_script_length_adjustment");
  return {
    word_count: wordCount,
    estimated_duration_seconds: duration,
    recommended_formats: formats,
  };
}

async function selectStory(storyId) {
  selectedStoryId = storyId;
  renderStoryList();
  const cached = allStories.find((s) => s.story_id === storyId);
  if (cached) {
    document.getElementById("status-banner").hidden = true;
    renderStoryDetail(
      cached,
      estimateTeleprompterLocal(cached.draft_script || cached.title)
    );
    return;
  }
  try {
    const payload = await apiJson(`/v1/stories/${storyId}`);
    document.getElementById("status-banner").hidden = true;
    renderStoryDetail(payload.story, payload.teleprompter);
  } catch (err) {
    showStatus(`Error cargando ficha: ${err.message}`, true);
  }
}

function buildKv(label, value) {
  return el("div", { className: "kv-item" }, [
    el("dt", { text: label }),
    el("dd", { text: value ?? "No disponible" }),
  ]);
}

function renderStoryDetail(story, teleprompter) {
  const host = document.getElementById("story-detail");
  const isBlocked = story.blocked_reasons && story.blocked_reasons.length > 0;
  const meta = story.evidence_metadata || {};
  const ids = story.identifiers || {};

  const header = el("header", { className: "detail-header" }, [
    el("div", { className: "badges-row" }, [
      el("span", {
        className: `pill ${statePillClass(story.editorial_state)}`,
        text: STATE_LABELS[story.editorial_state] || story.editorial_state,
      }),
      el("span", {
        className: "pill pill-warn",
        text: DOMAIN_LABELS[story.domain] || story.domain,
      }),
      el("span", {
        className: `pill ${story.risk_level === "HIGH" ? "pill-danger" : "pill-ok"}`,
        text: `Riesgo ${story.risk_level}`,
      }),
      story.is_sample
        ? el("span", { className: "pill pill-warn", text: "DEMO ILUSTRATIVA" })
        : null,
    ]),
    el("h2", { text: story.title }),
    el("div", { className: "score-pair" }, [
      el("div", { className: "score-box" }, [
        document.createTextNode("Índice de Confiabilidad Científica (independiente)"),
        el("strong", { text: `${story.scientific_reliability_score} / 100` }),
      ]),
      el("div", { className: "score-box" }, [
        document.createTextNode("Índice de Potencial Viral (independiente)"),
        el("strong", { text: `${story.viral_potential_score} / 100` }),
      ]),
    ]),
  ]);

  const evidenceSection = el("section", { className: "detail-section" }, [
    el("h3", { text: "Protocolo de rigor científico y fuente primaria" }),
    isBlocked
      ? el("p", {
          className: "pill pill-danger",
          text: `Bloqueo duro: ${story.blocked_reasons.join(" · ")}`,
        })
      : null,
    story.required_labels?.length
      ? el("div", { className: "badges-row" }, [
          ...story.required_labels.map((lbl) =>
            el("span", { className: "pill pill-warn", text: lbl })
          ),
        ])
      : null,
    el("dl", { className: "kv-grid" }, [
      buildKv("Tipo de publicación", meta.publication_status),
      buildKv("Diseño metodológico", meta.study_type),
      buildKv("Tamaño muestral (n)", meta.sample_size_n ?? "No aplica / No indicado"),
      buildKv("DOI", ids.doi ? `${ids.doi} (${ids.doi_verified_crossref ? "verificado" : "NO verificado"})` : "N/A"),
      buildKv("PMID", ids.pmid ? `${ids.pmid} (${ids.pmid_verified_pubmed ? "verificado" : "NO verificado"})` : "N/A"),
      buildKv("Conflictos de interés", `${meta.conflicts_of_interest?.status || "unavailable"} ${meta.conflicts_of_interest?.details || ""}`.trim()),
    ]),
    el("p", { text: `Resumen metodológico: ${meta.methodology_summary || "—"}` }),
    el("p", {}, [
      document.createTextNode("Fuente primaria: "),
      el("a", {
        href: story.primary_source.canonical_url,
        target: "_blank",
        rel: "noopener noreferrer",
        text: `${story.primary_source.publisher} (HTTP ${story.primary_source.http_status ?? "—"})`,
      }),
    ]),
    ...(meta.key_results || []).map((res) =>
      el("blockquote", {
        className: "span-quote",
        text: `${res.metric}: ${res.value} (IC 95 %: ${res.ci_95 || "—"}, p: ${res.p_value || "—"}) — «${res.evidence_span}»`,
      })
    ),
    el("p", {
      text: `Limitaciones: ${(meta.limitations || []).join(" · ") || "Ninguna registrada"}`,
    }),
  ]);

  const claimsSection = el("section", { className: "detail-section" }, [
    el("h3", { text: "Auditoría de afirmaciones" }),
    ...(story.claims_audit?.length
      ? story.claims_audit.map((c) =>
          el("p", {
            text: `[${c.status}] ${c.claim_text}${c.evidence_span ? ` — «${c.evidence_span}»` : ""}`,
          })
        )
      : [el("p", { className: "empty-state", text: "Sin afirmaciones individuales registradas." })]),
  ]);

  // Human owner voiceover + teleprompter
  const uploadForm = el("form", { className: "actions-row", enctype: "multipart/form-data" }, [
    el("div", { className: "field" }, [
      el("label", { for: "voice-file", text: "Subir grabación con tu voz (.wav, .m4a, .mp3, máx. 25 MB)" }),
      el("input", {
        type: "file",
        id: "voice-file",
        name: "file",
        accept: ".wav,.m4a,.mp3,.ogg,.webm",
        required: true,
      }),
    ]),
    el("button", { type: "submit", className: "btn btn-secondary", text: "Adjuntar voz humana" }),
  ]);

  uploadForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const formData = new FormData(uploadForm);
    formData.append("uploaded_by", document.getElementById("kill-actor").value.trim() || "owner");
    try {
      await apiJson(`/v1/stories/${story.story_id}/voiceover`, {
        method: "POST",
        body: formData,
      });
      showStatus("Grabación de voz humana adjuntada (NO sintética · EU AI Act Art. 50).");
      await refreshAll(story.story_id);
    } catch (err) {
      showStatus(`Error al subir audio: ${err.message}`, true);
    }
  });

  const voiceSection = el("section", { className: "detail-section" }, [
    el("h3", { text: "Teleprompter y voz humana propia (sin TTS)" }),
    el("p", {
      text: `Estimación: ${teleprompter.word_count} palabras · ~${teleprompter.estimated_duration_seconds} s · Formatos: ${teleprompter.recommended_formats.join(", ")}`,
    }),
    el("div", { className: "teleprompter-box", text: story.draft_script || "Sin guion todavía." }),
    story.voiceover
      ? el("p", {
          className: "pill pill-ok",
          text: `Audio adjunto: ${story.voiceover.filename} (${Math.round(story.voiceover.size_bytes / 1024)} KB · SHA-256 ${story.voiceover.sha256.slice(0, 12)}…)`,
        })
      : null,
    uploadForm,
  ]);

  // 3-state transition controls
  const actorInput = el("input", {
    type: "text",
    id: "transition-actor",
    name: "actor",
    value: story.approved_by || "owner_editor",
    required: true,
    minlength: "2",
  });

  async function doTransition(targetState, reason = null) {
    const actor = actorInput.value.trim();
    if (actor.length < 2) {
      actorInput.focus();
      showStatus("Indica el nombre del editor responsable.", true);
      return;
    }
    try {
      await apiJson(`/v1/stories/${story.story_id}/transition`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ target_state: targetState, actor, reason }),
      });
      showStatus(`Estado actualizado a: ${STATE_LABELS[targetState] || targetState}`);
      await refreshAll(story.story_id);
    } catch (err) {
      showStatus(`Transición bloqueada: ${err.message}`, true);
    }
  }

  const controlsSection = el("section", { className: "detail-section" }, [
    el("h3", { text: "Control editorial (3 estados)" }),
    el("div", { className: "field", style: "max-inline-size: 320px;" }, [
      el("label", { for: "transition-actor", text: "Editor responsable (obligatorio en riesgo médico)" }),
      actorInput,
    ]),
    el("div", { className: "actions-row" }, [
      (() => {
        const b = el("button", { type: "button", className: "btn btn-secondary", text: "Borrador generado" });
        b.addEventListener("click", () => doTransition("draft_generated"));
        return b;
      })(),
      (() => {
        const b = el("button", { type: "button", className: "btn btn-secondary", text: "Pendiente de revisión" });
        b.addEventListener("click", () => doTransition("pending_human_review"));
        return b;
      })(),
      (() => {
        const b = el("button", {
          type: "button",
          className: "btn btn-primary",
          disabled: isBlocked,
          text: "Aprobar para publicación",
        });
        b.addEventListener("click", () => doTransition("approved_for_publish"));
        return b;
      })(),
      (() => {
        const b = el("button", { type: "button", className: "btn btn-danger", text: "Rechazar" });
        b.addEventListener("click", () => doTransition("rejected_editorial", "Rechazado en revisión humana"));
        return b;
      })(),
    ]),
    story.approved_by
      ? el("p", { className: "empty-state", text: `Última aprobación registrada por: ${story.approved_by}` })
      : null,
  ]);

  host.replaceChildren(header, evidenceSection, claimsSection, voiceSection, controlsSection);
}

function renderAudit(events) {
  const tbody = document.getElementById("audit-tbody");
  tbody.replaceChildren();
  for (const ev of events) {
    tbody.append(
      el("tr", {}, [
        el("td", { text: ev.event_id }),
        el("td", { text: ev.actor }),
        el("td", { text: ev.action }),
        el("td", { text: `${ev.entity_type}:${ev.entity_id}` }),
        el("td", { text: JSON.stringify(ev.detail) }),
        el("td", { text: ev.created_at }),
      ])
    );
  }
}

async function refreshAll(preserveStoryId = null) {
  const [policy, storiesResp, auditResp] = await Promise.all([
    apiJson("/v1/policies"),
    apiJson("/v1/stories"),
    apiJson("/v1/audit-events?limit=25"),
  ]);
  currentPolicy = policy;
  allStories = storiesResp.stories || [];
  renderPolicy();
  renderAudit(auditResp.events || []);

  const targetId = preserveStoryId || selectedStoryId || allStories[0]?.story_id || null;
  selectedStoryId = targetId;
  renderStoryList();
  if (targetId) {
    const payload = await apiJson(`/v1/stories/${targetId}`);
    renderStoryDetail(payload.story, payload.teleprompter);
  }
}

function setupControls() {
  // Tabs
  const tabs = Array.from(document.querySelectorAll('[role="tab"]'));
  for (const tab of tabs) {
    tab.addEventListener("click", () => {
      for (const t of tabs) t.setAttribute("aria-selected", t === tab ? "true" : "false");
      selectedStateFilter = tab.dataset.state || "";
      renderStoryList();
    });
  }

  // Filters
  document.getElementById("search-input").addEventListener("input", renderStoryList);
  document.getElementById("domain-filter").addEventListener("change", renderStoryList);
  document.getElementById("search-form").addEventListener("submit", (e) => e.preventDefault());

  // Independent vertical policy toggles
  for (const [id, key] of [
    ["toggle-tech", "tech_auto_publish_enabled"],
    ["toggle-med", "medical_auto_publish_enabled"],
  ]) {
    document.getElementById(id).addEventListener("change", async (e) => {
      const checked = e.target.checked;
      try {
        currentPolicy = await apiJson("/v1/policies", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            [key]: checked,
            actor: document.getElementById("kill-actor").value.trim() || "owner_editor",
          }),
        });
        renderPolicy();
        showStatus(`Política actualizada: ${key} = ${checked}`);
        const auditResp = await apiJson("/v1/audit-events?limit=25");
        renderAudit(auditResp.events || []);
      } catch (err) {
        e.target.checked = !checked;
        showStatus(`Error actualizando política: ${err.message}`, true);
      }
    });
  }

  // Native <dialog> Kill Switch confirmation (returnValue reset per modern-web-guidance)
  const dialog = document.getElementById("kill-dialog");
  const copy = document.getElementById("kill-dialog-copy");
  const confirmBtn = document.getElementById("kill-confirm-btn");

  document.getElementById("btn-kill-toggle").addEventListener("click", () => {
    const active = Boolean(currentPolicy?.global_auto_publish_kill_switch);
    copy.textContent = active
      ? "Vas a desactivar el interruptor general. Solo se publicarán automáticamente piezas permitidas por los flags Tech/Med (riesgo médico MEDIUM/HIGH seguirá exigiendo aprobación humana)."
      : "Vas a ACTIVAR el interruptor general. Toda publicación automática se detendrá inmediatamente en todas las redes.";
    confirmBtn.textContent = active ? "Desactivar Kill Switch" : "DETENER TODO ahora";
    dialog.showModal();
  });

  dialog.addEventListener("close", async () => {
    const action = dialog.returnValue;
    dialog.returnValue = "";
    if (action !== "confirm") return;
    const currentlyActive = Boolean(currentPolicy?.global_auto_publish_kill_switch);
    const endpoint = currentlyActive ? "/v1/kill-switch/disable" : "/v1/kill-switch/enable";
    const actor = encodeURIComponent(
      document.getElementById("kill-actor").value.trim() || "owner_editor"
    );
    try {
      await apiJson(`${endpoint}?actor=${actor}`, { method: "POST" });
      showStatus(
        currentlyActive
          ? "Kill Switch desactivado."
          : "KILL SWITCH ACTIVADO. Toda publicación automática detenida."
      );
      await refreshAll(selectedStoryId);
    } catch (err) {
      showStatus(`Error al cambiar Kill Switch: ${err.message}`, true);
    }
  });
}

setupControls();
refreshAll().catch((err) => showStatus(`No se pudo cargar el panel: ${err.message}`, true));
