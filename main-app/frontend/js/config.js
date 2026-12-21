/**
 * config.js – F5 AI Gateway configuration page for Arcadia Finance
 *
 * Settings:
 *  - AI GW URL   : non-secret, saved server-side in app_config (aigw_url).
 *                  The server targets <host>:8483/v1/chat/completions directly.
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

      const masked = _mask(API.getAigwVirtualKey());
      if (keyMasked) {
        keyMasked.textContent = masked
          ? `Current key: ${masked} (stored in browser)`
          : "No virtual key stored in browser";
      }
      if (statusDot) {
        const configured = !!(cfg.aigw_url && masked);
        statusDot.textContent = configured ? "🟢 AI Gateway Configured" : "🔴 Not Configured";
      }
    } catch { /* ignore */ }
  }

  await loadConfig();

  // ── F5 AI Gateway form ────────────────────────────────────────────────────
  form?.addEventListener("submit", async e => {
    e.preventDefault();
    const btn = form.querySelector("button[type=submit]");
    btn.disabled = true;
    btn.textContent = "Saving…";

    // Non-secret setting persisted server-side.
    const payload = {
      aigw_url:          document.getElementById("aigw-url").value.trim(),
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
