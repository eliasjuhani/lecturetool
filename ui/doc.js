// One document written from a course: read it, ask for changes in your own words, swap its pictures,
// follow its writing as it happens, and download it as PDF, Word or Markdown.
import { ctx, hooks } from "./store.js";
import { h, confirmIt, fmt } from "./dom.js";
import { api, act, toast } from "./api.js";
import { course, courseName } from "./course.js";
import { pageUrl } from "./jobs.js";

const enc = encodeURIComponent;
const docs = {};                    // "<course>/<id>" -> the last /api/courses/<key>/documents/<id>
const ui = { picking: null, request: "", sending: false };

export async function loadDoc(key, id) {
  try { docs[`${key}/${id}`] = { ...(await api(`/api/courses/${enc(key)}/documents/${enc(id)}`)), at: Date.now() }; }
  catch (e) { docs[`${key}/${id}`] = { missing: true }; }
}

export function renderDoc(view, key, id) {
  const d = docs[`${key}/${id}`];
  if (!d) { if (!view.firstChild) view.append(h("div", { class: "empty", text: "Ladataan…" })); loadDoc(key, id).then(hooks.render); return; }
  if (d.missing) { view.replaceChildren(h("div", { class: "empty", text: "Tätä tekstiä ei löydy." })); return; }
  // the job writing or changing it, if one is running: from the queue, so progress shows without a reload
  const job = (ctx.state.jobs || []).find((j) => j.kind === "doc" && j.course_key === key && j.status !== "done" && j.status !== "error"
                                                && (j.scope || "").includes(`"doc": "${id}"`));
  const sig = JSON.stringify([d.at, job && [job.id, job.status], ui.picking, ui.sending, ctx.state.settings.paused]);
  if (view.dataset.sig === sig) return;
  view.dataset.sig = sig;
  const c = course(key) || {};
  const content = d.content;
  view.replaceChildren(
    h("div", { class: "course-head" },
      h("div", {}, h("h1", { text: d.title || (content && content.title) || d.kind_name }),
        h("p", { text: `${d.kind_name}, ${courseName(key, c.name) || key}. Kirjoitettu ${d.lectures.length === 1 ? "yhdestä luennosta" : `${d.lectures.length} luennosta`}.` })),
      h("a", { href: `#/k/${enc(key)}`, text: "Takaisin kurssiin" })),
    h("div", { class: "doc-grid" },
      h("div", { class: "doc-text" }, content ? body(key, id, d, content) : h("p", { class: "muted", text: job ? "Kirjoitetaan luonnosta…" : "Ei vielä kirjoitettu." })),
      side(key, id, d, job)));
}

function body(key, id, d, content) {
  const pictures = d.pictures || [];
  const out = [h("h1", { text: content.title })];
  content.blocks.forEach((b, i) => {
    if (b.type === "h") out.push(h("h2", { text: b.text }));
    else if (b.type === "p") out.push(withMath(h("p"), b.text));
    else if (b.type === "quote") out.push(withMath(h("blockquote"), b.text));
    else if (b.type === "list") out.push(h("ul", {}, b.items.map((x) => withMath(h("li"), x))));
    else if (b.type === "math") out.push(math(b.tex, true));
    else if (b.type === "picture") {
      const pic = pictures.find((p) => p.id === b.src);
      out.push(h("figure", {},
        pic ? h("img", { src: pic.url, alt: b.caption || "" }) : null,
        h("figcaption", {}, b.caption || "", pic ? ` (${pic.label}, s. ${pic.page})` : ""),
        h("div", { class: "pick" },
          h("button", { class: "linkbtn", type: "button", text: ui.picking === i ? "Sulje" : "Vaihda kuva",
                        onclick: () => { ui.picking = ui.picking === i ? null : i; hooks.render(); } }),
          h("button", { class: "linkbtn", type: "button", text: "Poista kuva", onclick: () => choose(key, id, i, "") })),
        ui.picking === i ? h("div", { class: "strip", role: "listbox", "aria-label": "Kalvon sivut" },
          pictures.map((p) => h("button", { type: "button", class: p.id === b.src ? "on" : null, role: "option",
                                            "aria-selected": String(p.id === b.src), title: `${p.label}, s. ${p.page}`,
                                            onclick: () => choose(key, id, i, p.id) },
            h("img", { src: p.url, alt: "", loading: "lazy" }), h("span", { text: `s. ${p.page}` })))) : null));
    }
  });
  return out;
}

/** One formula through KaTeX, or as plain text if KaTeX hasn't loaded (no network). */
function math(tex, display) {
  const box = h(display ? "div" : "span", { class: display ? "math" : null });
  try { window.katex.render(tex, box, { displayMode: display, throwOnError: false }); }
  catch (e) { box.textContent = tex; }
  return box;
}

/** Text with $...$ in it: the words as text (never HTML), the formulas through KaTeX. */
function withMath(node, text) {
  String(text || "").split(/(\$[^$]+\$)/).forEach((part) => {
    if (/^\$[^$]+\$$/.test(part)) node.append(math(part.slice(1, -1), false));
    else if (part) node.append(document.createTextNode(part));
  });
  return node;
}

async function choose(key, id, block, src) {
  ui.picking = null;
  await act(api(`/api/courses/${enc(key)}/documents/${enc(id)}/picture`, { method: "POST", body: { block, src } }));
  await loadDoc(key, id);
  hooks.render();
}

function side(key, id, d, job) {
  const ask = h("textarea", { rows: 6, value: ui.request, "aria-label": "Mitä muutetaan",
    placeholder: "Esim. lisää oma pohdintani tehtävästä 2, tai lyhennä ensimmäistä kappaletta",
    oninput: (e) => { ui.request = e.target.value; } });
  ask.value = ui.request;
  const send = async () => {
    if (!ui.request.trim()) return;
    ui.sending = true;
    hooks.render();
    const r = await act(api(`/api/courses/${enc(key)}/documents/${enc(id)}/edit`, { method: "POST", body: { request: ui.request } }), hooks.poll);
    ui.sending = false;
    if (r && r.ok) ui.request = "";
    hooks.render();
  };
  const failed = !job && d.build && d.build.ok === false ? `Edellinen yritys ei onnistunut: ${d.build.message}` : "";
  return h("div", { class: "doc-side" },
    job ? meter(job) : null,
    failed ? h("p", { class: "flag", text: failed }) : null,
    d.content && !job ? downloads(key, id, d) : null,
    h("label", { style: { fontWeight: 600 }, text: "Mitä muutetaan?" }), ask,
    h("button", { class: "btn primary", type: "button", text: ui.sending ? "Lähetetään…" : "Muokkaa",
                  disabled: ui.sending || !d.content, onclick: send }),
    d.page ? h("a", { class: "btn", href: pageUrl(d.page), target: "_blank", rel: "noopener", text: "Avaa sivuna" }) : null,
    h("div", { class: "formrow", style: { marginTop: "8px" } },
      d.can_undo ? h("button", { class: "linkbtn", type: "button", text: "Kumoa viimeisin muutos",
        onclick: async () => { await act(api(`/api/courses/${enc(key)}/documents/${enc(id)}/undo`, { method: "POST" })); await loadDoc(key, id); hooks.render(); } }) : null,
      h("button", { class: "linkbtn", type: "button", text: "Kirjoita alusta",
        onclick: () => confirmIt("Kirjoitetaanko teksti kokonaan uudelleen? Nykyinen versio jää talteen ja sen voi palauttaa.")
          && act(api(`/api/courses/${enc(key)}/documents/${enc(id)}/rewrite`, { method: "POST" }), hooks.poll) }),
      h("button", { class: "linkbtn", type: "button", style: { color: "var(--bad)" }, text: "Poista",
        onclick: async () => { if (!confirmIt("Poistetaanko teksti kokonaan?")) return;
                               await act(api(`/api/courses/${enc(key)}/documents/${enc(id)}`, { method: "DELETE" }));
                               location.hash = `#/k/${enc(key)}`; } })),
    h("p", { class: "hint", text: "Avaa sivuna näyttää tekstin sellaisena kuin se on sivustolla." }));
}

/* ---------- while it's being written: what's happening, for how long, and whether it still moves ---------- */
const clock = (sec) => { sec = Math.max(0, Math.round(sec)); return sec < 60 ? `${sec} s` : `${Math.floor(sec / 60)} min ${String(sec % 60).padStart(2, "0")} s`; };
let ticker = null;

function meter(first) {
  const writing = first.status === "writing";
  const edit = (first.scope || "").includes('"action": "edit"');
  const usual = writing ? (ctx.state.typical || {})[edit ? "doc:edit" : "doc"] : null;
  const head = h("b", {});
  const elapsed = h("span", { class: "meta" });
  const fill = h("i");
  const bar = h("div", { class: "bar wide" + (usual ? "" : " sweep") }, fill);
  const detail = h("span", { class: "meta" });
  const facts = h("span", { class: "meta" });
  const quiet = h("p", { class: "flag", hidden: true });
  // painted every second from the latest poll, so the text box beside it is never rebuilt while you type
  const paint = () => {
    const s = ctx.state;
    const job = (s.jobs || []).find((j) => j.id === first.id) || first;
    const hold = (s.holds || {})[(job.model_pin || s.settings.model || "").startsWith("claude-code") ? "claude-code" : s.provider];
    facts.textContent = [job.tokens_in ? `${fmt.k(job.tokens_in)} + ${fmt.k(job.tokens_out)} tokenia` : "",
                         job.cost ? fmt.money(job.cost, job.price_exact !== false) : "", job.model || "",
                         usual ? `yleensä noin ${clock(usual)}` : ""].filter(Boolean).join(" · ");
    if (!writing) {
      head.textContent = s.settings.paused === "1" ? "Jonossa, mutta jono on pysäytetty"
        : hold ? `Odottaa käyttörajan nollautumista (klo ${fmt.hhmm(hold)})` : "Jonossa, alkaa kun kirjoitusvuoro vapautuu";
      detail.textContent = job.detail && job.detail !== "jonossa" ? job.detail : "";
      return;
    }
    const since = job.started ? (Date.now() - new Date(job.started)) / 1000 : null;
    head.textContent = edit ? "Muutetaan tekstiä" : "Kirjoitetaan";
    elapsed.textContent = since != null ? clock(since) : "";
    if (usual && since != null) fill.style.width = `${Math.min(95, Math.round((since / usual) * 100))}%`;
    detail.textContent = job.detail && job.detail !== job.model ? job.detail : "Malli kirjoittaa vastausta…";
    // Claude Code and the streamed API calls say how far they are every 15 s; long silence is worth saying
    const silent = job.updated ? (Date.now() - new Date(job.updated)) / 1000 : 0;
    quiet.hidden = silent < 240;
    quiet.textContent = `Ei uutta tietoa ${clock(silent)}. Pitkä vastaus voi viipyä, mutta 10 minuutin hiljaisuuden `
                        + "jälkeen kutsu katkaistaan itsestään ja työ merkitään epäonnistuneeksi, jolloin sen voi kirjoittaa alusta.";
  };
  paint();
  clearInterval(ticker);
  ticker = setInterval(() => { if (!head.isConnected) { clearInterval(ticker); return; } paint(); }, 1000);
  head.setAttribute("aria-live", "polite");      // the stage is announced, not the clock ticking beside it
  return h("div", { class: "meterbox" },
    h("div", { class: "formrow" }, head, elapsed),
    writing ? bar : null,
    detail,
    facts,
    quiet,
    !writing && ctx.state.settings.paused === "1" ? h("button", { class: "btn small", type: "button", text: "Jatka jonoa",
      onclick: () => act(api("/api/settings", { method: "POST", body: { paused: false } }), hooks.poll) }) : null);
}

/* ---------- the finished text as a file ---------- */
const FORMATS = [["pdf", "PDF"], ["docx", "Word"], ["md", "Markdown"]];
const busyFormat = { now: null };

function downloads(key, id, d) {
  const first = FORMATS.find(([f]) => f === d.format) || FORMATS[0];
  const button = ([f, label], primary) => h("button", { class: primary ? "btn primary" : "btn", type: "button",
    disabled: !!busyFormat.now, text: busyFormat.now === f ? `Tehdään ${label}…` : `Lataa ${label}`,
    onclick: () => download(key, id, f, label) });
  return h("div", { class: "downloads" },
    button(first, true),
    h("div", { class: "formrow" }, FORMATS.filter((x) => x !== first).map((x) => button(x, false))),
    d.template ? h("p", { class: "hint", text: "Word-tiedosto käyttää liittämäsi Word-pohjan tyylejä ja sivuasetuksia." }) : null);
}

async function download(key, id, f, label) {
  busyFormat.now = f;
  delete document.getElementById("view").dataset.sig;
  hooks.render();
  try {
    const r = await fetch(`/api/courses/${enc(key)}/documents/${enc(id)}/export?format=${f}`);
    if (!r.ok) {
      let msg = `HTTP ${r.status}`;
      try { msg = (await r.json()).detail || msg; } catch (e) { /* not json */ }
      throw new Error(msg);
    }
    const cd = r.headers.get("content-disposition") || "";
    const name = /filename\*=utf-8''([^;]+)/i.exec(cd);
    const plain = /filename="([^"]+)"/i.exec(cd);
    const a = h("a", { href: URL.createObjectURL(await r.blob()),
                       download: name ? decodeURIComponent(name[1]) : plain ? plain[1] : `teksti.${f}` });
    document.body.append(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
  } catch (e) {
    toast(`${label}: ${e.message}`);
  } finally {
    busyFormat.now = null;
    delete document.getElementById("view").dataset.sig;
    hooks.render();
  }
}
