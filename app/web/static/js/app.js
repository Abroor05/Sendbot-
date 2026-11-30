const DEFAULT_PERSONALITY =
  "Friendly, polite, warm, and sociable young person. " +
  "Speaks naturally like a real group member—never robotic, formal, or repetitive. " +
  "Uses casual greetings, light humor, occasional emojis (not every message), " +
  "and engaging everyday questions.";

let currentStatus = null;
let settingsLoaded = false;

const el = (id) => document.getElementById(id);

function showAlert(message, type = "success") {
  const banner = el("alertBanner");
  banner.textContent = message;
  banner.className = `alert ${type === "error" ? "alert-error" : "alert-success"}`;
  banner.classList.remove("hidden");
  clearTimeout(showAlert._timer);
  showAlert._timer = setTimeout(() => banner.classList.add("hidden"), 5000);
}

async function apiFetch(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || `Request failed (${res.status})`);
  }
  return data;
}

function formatTime(isoString) {
  if (!isoString) return "—";
  const d = new Date(isoString);
  if (Number.isNaN(d.getTime())) return isoString;
  return d.toLocaleString();
}

function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = text ?? "";
  return div.innerHTML;
}

async function loadStatus() {
  try {
    const data = await apiFetch("/api/status");
    currentStatus = data;

    // Telegram connection card
    const tg = data.telegram;
    if (!tg.configured) {
      el("tgStatusBadge").innerHTML = `<span class="badge badge-err">API Keys Missing</span>`;
      el("tgAccountLabel").textContent = "Set TELEGRAM_API_ID & TELEGRAM_API_HASH in .env";
      el("btnOpenLogin").classList.add("hidden");
    } else if (tg.authorized) {
      el("tgStatusBadge").innerHTML = `<span class="badge badge-ok">Connected</span>`;
      el("tgAccountLabel").textContent = tg.account_label || "Personal Account";
      el("btnOpenLogin").classList.add("hidden");
      el("loginCard").classList.add("hidden");
    } else {
      el("tgStatusBadge").innerHTML = `<span class="badge badge-warn">Login Required</span>`;
      el("tgAccountLabel").textContent = "Not signed in to Telegram";
      el("btnOpenLogin").classList.remove("hidden");
    }

    if (tg.default_phone && !el("authPhone").value) {
      el("authPhone").value = tg.default_phone;
    }

    // Assistant running state
    const asst = data.assistant;
    const btnStartStop = el("btnStartStop");
    if (asst.running) {
      el("assistantStateBadge").innerHTML = `<span class="badge badge-ok">Running</span>`;
      btnStartStop.textContent = "Stop Assistant";
      btnStartStop.className = "btn btn-danger";
      el("nextSendMeta").textContent = asst.next_send_at
        ? `Next send: ${formatTime(asst.next_send_at)}`
        : asst.status_text;
    } else {
      el("assistantStateBadge").innerHTML = `<span class="badge badge-warn">Stopped</span>`;
      btnStartStop.textContent = "Start Assistant";
      btnStartStop.className = "btn btn-primary";
      el("nextSendMeta").textContent = asst.last_error
        ? `Last error: ${asst.last_error}`
        : asst.status_text || "Paused";
    }

    // Group status
    const s = data.settings;
    if (s.selected_group_id && s.group_authorized) {
      el("selectedGroupDisplay").textContent = s.selected_group_title || `Group ${s.selected_group_id}`;
      el("groupAuthMeta").innerHTML = `<span class="badge badge-ok">Authorized</span>`;
    } else {
      el("selectedGroupDisplay").textContent = "Not Selected";
      el("groupAuthMeta").textContent = "Select & authorize a group below";
    }

    // Quota, Templates & AI Engines
    el("dailyQuotaDisplay").textContent = `${asst.today_sent_count} / ${asst.max_daily_messages}`;
    const gemStatus = data.ai.gemini.configured ? `Gemini (${data.ai.gemini.model})` : "Gemini: off";
    const oaiStatus = data.ai.openai.configured ? `OpenAI (${data.ai.openai.model})` : "OpenAI: off";
    el("aiStatusMeta").textContent = `Templates: ${data.templates_count} · ${gemStatus} · ${oaiStatus}`;
    el("templateCountBadge").textContent = `${data.templates_count} saved`;

    if (!settingsLoaded) {
      populateSettingsForm(s);
      settingsLoaded = true;
      if (tg.authorized) {
        loadGroups(s.selected_group_id);
      }
    }
  } catch (err) {
    console.error("Status fetch error:", err);
  }
}

function populateSettingsForm(s) {
  el("messageMode").value = s.message_mode || "templates";
  el("aiProvider").value = s.ai_provider || "gemini";
  el("intervalMinutes").value = s.interval_minutes;
  el("messagesPerInterval").value = String(s.messages_per_interval);
  el("languageSelect").value = s.language;
  el("maxDailyMessages").value = s.max_daily_messages;
  el("autoReplyEnabled").checked = Boolean(s.auto_reply_enabled);
  el("replyCooldown").value = s.reply_cooldown_seconds;
  el("aiPersonality").value = s.ai_personality;
}

async function loadGroups(selectedId = null) {
  const select = el("groupSelect");
  try {
    const data = await apiFetch("/api/groups");
    select.innerHTML = `<option value="">-- Choose a Telegram group --</option>`;
    for (const g of data.groups) {
      const opt = document.createElement("option");
      opt.value = String(g.id);
      opt.dataset.title = g.title;
      const members = g.participants_count ? ` (${g.participants_count} members)` : "";
      opt.textContent = `${g.title}${members}`;
      if (selectedId && Number(selectedId) === Number(g.id)) {
        opt.selected = true;
      }
      select.appendChild(opt);
    }
  } catch (err) {
    showAlert(err.message, "error");
  }
}

async function loadTemplates() {
  try {
    const data = await apiFetch("/api/templates?limit=200");
    el("templateCountBadge").textContent = `${data.total} saved`;
    const list = el("templatesList");
    const items = data.templates || [];
    if (items.length === 0) {
      list.innerHTML = `<p class="muted">No sample templates saved yet.</p>`;
      return;
    }
    list.innerHTML = items
      .slice(0, 50)
      .map(
        (t) => `
        <div class="template-item">
          <span>${escapeHtml(t.text)}</span>
          <button class="btn-link" type="button" onclick="deleteTemplate(${t.id})">Remove</button>
        </div>`
      )
      .join("");
    if (data.total > 50) {
      list.innerHTML += `<p class="muted">Showing latest 50 of ${data.total} templates.</p>`;
    }
  } catch (err) {
    console.error("Failed loading templates:", err);
  }
}

window.deleteTemplate = async function (id) {
  try {
    await apiFetch(`/api/templates/${id}`, { method: "DELETE" });
    await Promise.all([loadTemplates(), loadStatus()]);
  } catch (err) {
    showAlert(err.message, "error");
  }
};

async function importTemplates(replaceExisting) {
  const raw = el("templatesTextarea").value.trim();
  if (!raw) {
    showAlert("Paste at least one message (1 per line) first.", "error");
    return;
  }
  try {
    const res = await apiFetch("/api/templates", {
      method: "POST",
      body: JSON.stringify({ raw_text: raw, replace_existing: replaceExisting }),
    });
    el("templatesTextarea").value = "";
    showAlert(`Saved! Added ${res.added} new template(s). Total: ${res.total}.`);
    await Promise.all([loadTemplates(), loadStatus()]);
  } catch (err) {
    showAlert(err.message, "error");
  }
}

async function loadMessages() {
  try {
    const data = await apiFetch("/api/messages?limit=50");
    const messages = data.messages || [];

    const recentSent = messages.filter((m) => m.status === "sent").slice(0, 5);
    const recentContainer = el("recentGeneratedList");
    if (recentSent.length === 0) {
      recentContainer.innerHTML = `<p class="muted">No sent messages yet.</p>`;
    } else {
      recentContainer.innerHTML = recentSent
        .map(
          (m) => `
          <div class="recent-item">
            <div class="recent-item-meta">
              <span><strong>${escapeHtml(m.message_type)}</strong> · ${escapeHtml(m.language.toUpperCase())}</span>
              <span>${escapeHtml(formatTime(m.created_at))}</span>
            </div>
            <div>${escapeHtml(m.message_text)}</div>
          </div>`
        )
        .join("");
    }

    const tbody = el("historyTableBody");
    if (messages.length === 0) {
      tbody.innerHTML = `<tr><td colspan="5" class="muted center">No message history yet.</td></tr>`;
      return;
    }

    tbody.innerHTML = messages
      .map((m) => {
        const statusBadge =
          m.status === "sent"
            ? `<span class="badge badge-ok">sent</span>`
            : `<span class="badge badge-err" title="${escapeHtml(m.error_message || "")}">failed</span>`;
        const replyQuote = m.reply_to_text
          ? `<div class="reply-quote">Reply to: ${escapeHtml(m.reply_to_text)}</div>`
          : "";
        return `
          <tr>
            <td>${escapeHtml(formatTime(m.created_at))}</td>
            <td><span class="badge badge-info">${escapeHtml(m.message_type)}</span></td>
            <td>${escapeHtml(m.language.toUpperCase())}</td>
            <td>
              <div>${escapeHtml(m.message_text)}</div>
              ${replyQuote}
            </td>
            <td>${statusBadge}</td>
          </tr>`;
      })
      .join("");
  } catch (err) {
    console.error("Failed loading history:", err);
  }
}

// Event Handlers
el("btnStartStop").addEventListener("click", async () => {
  try {
    const isRunning = currentStatus?.assistant?.running;
    if (isRunning) {
      await apiFetch("/api/assistant/stop", { method: "POST" });
      showAlert("Assistant stopped.");
    } else {
      await apiFetch("/api/assistant/start", { method: "POST" });
      showAlert("Assistant started! First message will send shortly.");
    }
    await loadStatus();
  } catch (err) {
    showAlert(err.message, "error");
  }
});

el("btnSendNow").addEventListener("click", async () => {
  try {
    el("btnSendNow").disabled = true;
    const res = await apiFetch("/api/assistant/send-now", { method: "POST" });
    showAlert(`Sent ${res.sent_messages.length} message(s) to group.`);
    await Promise.all([loadStatus(), loadMessages()]);
  } catch (err) {
    showAlert(err.message, "error");
  } finally {
    el("btnSendNow").disabled = false;
  }
});

el("btnPreview").addEventListener("click", async () => {
  try {
    el("btnPreview").disabled = true;
    const res = await apiFetch("/api/assistant/preview", {
      method: "POST",
      body: JSON.stringify({
        message_mode: el("messageMode").value,
        ai_provider: el("aiProvider").value,
        language: el("languageSelect").value,
        ai_personality: el("aiPersonality").value,
      }),
    });
    el("previewText").textContent = res.preview;
    el("previewModeBadge").textContent = res.mode === "templates" ? "Template" : "AI";
    el("previewCard").classList.remove("hidden");
  } catch (err) {
    showAlert(err.message, "error");
  } finally {
    el("btnPreview").disabled = false;
  }
});

el("btnRefreshGroups").addEventListener("click", () => {
  loadGroups(currentStatus?.settings?.selected_group_id);
});

el("btnSaveGroup").addEventListener("click", async () => {
  const select = el("groupSelect");
  const groupId = Number(select.value);
  if (!groupId) {
    showAlert("Please select a group from the dropdown.", "error");
    return;
  }
  const title = select.options[select.selectedIndex]?.dataset?.title || select.options[select.selectedIndex].textContent;
  try {
    await apiFetch("/api/groups/select", {
      method: "POST",
      body: JSON.stringify({ group_id: groupId, group_title: title, authorize: true }),
    });
    showAlert(`Authorized and selected group: ${title}`);
    await loadStatus();
  } catch (err) {
    showAlert(err.message, "error");
  }
});

el("settingsForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await apiFetch("/api/settings", {
      method: "PUT",
      body: JSON.stringify({
        message_mode: el("messageMode").value,
        ai_provider: el("aiProvider").value,
        interval_minutes: Number(el("intervalMinutes").value),
        messages_per_interval: Number(el("messagesPerInterval").value),
        language: el("languageSelect").value,
        max_daily_messages: Number(el("maxDailyMessages").value),
        auto_reply_enabled: el("autoReplyEnabled").checked,
        reply_cooldown_seconds: Number(el("replyCooldown").value),
        ai_personality: el("aiPersonality").value.trim(),
      }),
    });
    showAlert("Settings saved.");
    await loadStatus();
  } catch (err) {
    showAlert(err.message, "error");
  }
});

el("btnResetPersonality").addEventListener("click", () => {
  el("aiPersonality").value = DEFAULT_PERSONALITY;
});

el("templatesFile").addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  if (!file) return;
  const text = await file.text();
  el("templatesTextarea").value = text;
});

el("btnAddTemplates").addEventListener("click", () => importTemplates(false));
el("btnReplaceTemplates").addEventListener("click", () => importTemplates(true));
el("btnClearTemplates").addEventListener("click", async () => {
  if (!confirm("Delete all saved sample templates?")) return;
  try {
    await apiFetch("/api/templates", { method: "DELETE" });
    showAlert("All templates cleared.");
    await Promise.all([loadTemplates(), loadStatus()]);
  } catch (err) {
    showAlert(err.message, "error");
  }
});

el("btnRefreshHistory").addEventListener("click", loadMessages);

el("btnClearHistory").addEventListener("click", async () => {
  if (!confirm("Clear all stored message history?")) return;
  try {
    await apiFetch("/api/messages", { method: "DELETE" });
    showAlert("Message history cleared.");
    await Promise.all([loadMessages(), loadStatus()]);
  } catch (err) {
    showAlert(err.message, "error");
  }
});

el("btnOpenLogin").addEventListener("click", () => {
  el("loginCard").classList.toggle("hidden");
});

el("btnSendCode").addEventListener("click", async () => {
  const phone = el("authPhone").value.trim();
  if (!phone) {
    showAlert("Enter your phone number in international format.", "error");
    return;
  }
  try {
    const res = await apiFetch("/api/telegram/auth/send-code", {
      method: "POST",
      body: JSON.stringify({ phone }),
    });
    el("verifyCodeRow").classList.remove("hidden");
    showAlert(res.message);
  } catch (err) {
    showAlert(err.message, "error");
  }
});

el("btnVerifyCode").addEventListener("click", async () => {
  const phone = el("authPhone").value.trim();
  const code = el("authCode").value.trim();
  const password = el("authPassword").value || null;
  try {
    const res = await apiFetch("/api/telegram/auth/verify", {
      method: "POST",
      body: JSON.stringify({ phone, code, password }),
    });
    showAlert(`Connected as ${res.account_label}`);
    el("loginCard").classList.add("hidden");
    settingsLoaded = false;
    await loadStatus();
  } catch (err) {
    if (err.message === "TWO_FACTOR_REQUIRED") {
      showAlert("2FA password required. Enter your Telegram password and click Verify.", "error");
    } else {
      showAlert(err.message, "error");
    }
  }
});

// Initial load & periodic refresh
loadStatus();
loadTemplates();
loadMessages();
setInterval(() => {
  loadStatus();
  loadMessages();
}, 8000);
