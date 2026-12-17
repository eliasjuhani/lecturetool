// Talking to app.py. A failed request throws with the server's own message when it gave one.

export async function api(path, { method = "GET", body } = {}) {
  const init = { method, headers: {} };
  if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  const r = await fetch(path, init);
  if (!r.ok) {
    let msg = `HTTP ${r.status}`;
    try {
      const j = await r.json();
      msg = j.detail || j.error || j.message || msg;
    } catch (e) { /* not json */ }
    throw new Error(msg);
  }
  return (r.headers.get("content-type") || "").includes("json") ? r.json() : r.text();
}

let toastTimer = null;
export function toast(msg) {
  const t = document.getElementById("toast");
  if (!t || !msg) return;
  t.textContent = msg;
  t.classList.add("on");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove("on"), 3200);
}

/** Run an action, show its message, and ask for a fresh state right after. */
export async function act(promise, after) {
  try {
    const r = await promise;
    if (r && (r.message || r.error)) toast(r.message || r.error);
    return r;
  } catch (e) {
    toast("Epäonnistui: " + e.message);
    return null;
  } finally {
    if (after) after();
  }
}
