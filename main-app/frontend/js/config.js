/**
 * config.js – F5 AI Gateway configuration page for Arcadia Finance
 *
 * Settings:
 *  - AI GW URL   : non-secret, saved server-side in app_config (aigw_url).
 *                  The server targets <host>:8483/v1/chat/completions directly.
 *  - Model       : non-secret, saved server-side (aigw_model). Typed in, or picked from the
 *                  list the server fetches from the gateway's /v1/models ("Fetch models").
 *  - Skip TLS    : non-secret toggle, saved server-side (aigw_insecure_tls). When on, the
 *                  server does not validate the gateway's (untrusted) TLS certificate.
 *  - Virtual key : secret, stored exclusively in the browser (localStorage) via
 *                  API.saveAigwVirtualKey(). It is NEVER sent to or persisted on the app server
 *                  except as a per-request header used in-memory for the outbound call.
 */
document.addEventListener("DOMContentLoaded", async () => {
  // Auth guard
  try { const _me = await API.me(); if (!_me) { window.location.href = "/"; return; } } catch { window.location.href = "/"; return; }

  document.getElementById("logout-btn")?.addEventListener("click", async () => {
    await API.logout(); window.location.href = "/";
  });

  const form      = document.getElementById("config-form");
  const resultEl  = document.getElementById("config-result");
  const keyMasked = document.getElementById("key-masked");
  const statusDot = document.getElementById("llm-status");

  /** Return a masked hint string for a key (first 6 + last 4), or "" if absent. */
  function _mask(tok) {
    if (!tok) return "";
    return tok.length > 12 ? tok.slice(0, 6) + "..." + tok.slice(-4) : "****";
  }

  // Load current config — the URL comes from the server; the virtual key is local-only.
  async function loadConfig() {
    try {
      const cfg = await API.getConfig();
      document.getElementById("aigw-url").value = cfg.aigw_url || "";
      document.getElementById("aigw-insecure-tls").checked = !!cfg.aigw_insecure_tls;
      document.getElementById("aigw-model").value = cfg.aigw_model || "";

      const masked = _mask(API.getAigwVirtualKey());
      if (keyMasked) {
        keyMasked.textContent = masked
          ? `Current key: ${masked} (stored in browser)`
          : "No virtual key stored in browser";
      }
      if (statusDot) {
        const configured = !!(cfg.aigw_url && cfg.aigw_model && masked);
        statusDot.textContent = configured ? "🟢 AI Gateway Configured" : "🔴 Not Configured";
      }
    } catch { /* ignore */ }
  }

  await loadConfig();

  // ── Fetch the model list from the AI Gateway ──────────────────────────────
  const fetchBtn    = document.getElementById("fetch-models-btn");
  const modelInput  = document.getElementById("aigw-model");
  const modelSelect = document.getElementById("aigw-model-select");
  const modelsMsg   = document.getElementById("models-result");

  fetchBtn?.addEventListener("click", async () => {
    const url = document.getElementById("aigw-url").value.trim();
    if (!url) {
      modelsMsg.textContent = "❌ Enter the AI GW URL first.";
      modelsMsg.className   = "text-sm text-error mt-sm";
      return;
    }
    fetchBtn.disabled = true;
    fetchBtn.textContent = "Fetching…";
    modelsMsg.textContent = "Contacting the AI Gateway…";
    modelsMsg.className   = "text-sm text-muted mt-sm";
    try {
      // Use the current (possibly unsaved) form values; the key typed in the form wins
      // over the one already stored in the browser.
      const { models = [] } = await API.fetchAigwModels(
        {
          aigw_url:          url,
          aigw_insecure_tls: document.getElementById("aigw-insecure-tls").checked,
        },
        document.getElementById("aigw-virtual-key").value.trim()
      );

      modelSelect.innerHTML = "";
      if (!models.length) {
        modelSelect.classList.add("hidden");
        modelsMsg.textContent = "⚠️ The AI Gateway returned no models. Type the model name manually.";
        modelsMsg.className   = "text-sm text-error mt-sm";
        return;
      }
      const ph = document.createElement("option");
      ph.value = ""; ph.textContent = `Select a model (${models.length} available)…`;
      modelSelect.appendChild(ph);
      models.forEach(m => {
        const o = document.createElement("option");
        o.value = m; o.textContent = m;
        if (m === modelInput.value.trim()) o.selected = true;
        modelSelect.appendChild(o);
      });
      modelSelect.classList.remove("hidden");
      modelsMsg.textContent = `✅ ${models.length} model(s) found. Pick one, then click Save Configuration.`;
      modelsMsg.className   = "text-sm text-success mt-sm";
    } catch (err) {
      modelSelect.classList.add("hidden");
      modelsMsg.textContent = `❌ ${err?.data?.error || "Could not fetch models."} You can still type the model name manually.`;
      modelsMsg.className   = "text-sm text-error mt-sm";
    } finally {
      fetchBtn.disabled = false;
      fetchBtn.textContent = "Fetch models";
    }
  });

  // Picking from the dropdown fills the (editable) model field.
  modelSelect?.addEventListener("change", () => {
    if (modelSelect.value) modelInput.value = modelSelect.value;
  });

  // ── F5 AI Gateway form ────────────────────────────────────────────────────
  form?.addEventListener("submit", async e => {
    e.preventDefault();
    const btn = form.querySelector("button[type=submit]");
    btn.disabled = true;
    btn.textContent = "Saving…";

    // Non-secret setting persisted server-side.
    const payload = {
      aigw_url:          document.getElementById("aigw-url").value.trim(),
      aigw_model:        document.getElementById("aigw-model").value.trim(),
      aigw_insecure_tls: document.getElementById("aigw-insecure-tls").checked,
    };

    // Virtual key — browser localStorage only, never in the server config payload.
    const keyInput = document.getElementById("aigw-virtual-key").value.trim();
    if (keyInput) API.saveAigwVirtualKey(keyInput);

    try {
      await API.saveConfig(payload);
      resultEl.textContent = "✅ Configuration saved successfully!";
      resultEl.className   = "mt-md text-success";
      document.getElementById("aigw-virtual-key").value = "";
      await loadConfig();
    } catch (err) {
      resultEl.textContent = `❌ ${err?.data?.error || "Save failed."}`;
      resultEl.className   = "mt-md text-error";
    } finally {
      btn.disabled = false;
      btn.textContent = "Save Configuration";
    }
  });

  document.querySelectorAll(".user-initials").forEach(async el => {
    try { const u = await API.me(); el.textContent = (u.name[0]+u.surname[0]).toUpperCase(); } catch {}
  });
});
