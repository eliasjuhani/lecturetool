// A course's page: its lectures (written ones and those on their way), what's been written from it,
// and its material. Plus the course's own settings on a page of their own.
import { ctx, hooks } from "./store.js";
import { h, confirmIt } from "./dom.js";
import { api, act, toast } from "./api.js";
import { pageUrl, post } from "./jobs.js";

const enc = encodeURIComponent;
export const KIND_ONE = { slides: "kalvot", book: "kurssikirja", exam: "vanha tentti", exercise: "harjoitukset",
                          sheet: "lunttilappu", other: "muu" };
const LANG_NAME = { fi: "suomi", en: "englanti", sv: "ruotsi" };
const ui = { upload: null };

/* ---------- fetching ---------- */
export async function loadCourse(key, force) {
  ctx.courses = ctx.courses || {};
  const have = ctx.courses[key];
  if (have && !force && Date.now() - have.at < 10000) return have;
  try {
    const [c, docs] = await Promise.all([api(`/api/courses/${enc(key)}`), api(`/api/courses/${enc(key)}/documents`)
      .catch(() => ({ items: [] }))]);
    ctx.courses[key] = { ...c, documents: docs.items || [], at: Date.now() };
  } catch (e) {
    ctx.courses[key] = { missing: true, error: e.message, at: Date.now() };
  }
  return ctx.courses[key];
}

export const course = (key) => (ctx.courses || {})[key];

/** A course's name without its code in front: "CSE SIG 100 Signaalinkäsittelyn perusteet" → "Signaalinkäsittelyn perusteet". */
export function courseName(key, name) {
  const n = String(name || "").trim();
  const code = String(key || "").split(/[.\-\s]+/).filter(Boolean).map((p) => p.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("[.\\-\\s]*");
  const rest = code ? n.replace(new RegExp(`^${code}[\\s:,–-]*`, "i"), "").trim() : n;
  return rest || n;
}

function change(key, path, body, method = "POST") {
  return act(api(path, { method, body }), async () => { await loadCourse(key, true); hooks.render(); hooks.poll(); });
}

/* ---------- small pieces ---------- */
/** A "…" menu: items are [label, run, "danger"?]. */
export function menu(items, label = "⋯", cls = "") {
  const box = h("div", { class: "items", hidden: true, role: "menu" },
    items.filter(Boolean).map(([text, run, kind]) => h("button", { type: "button", role: "menuitem", class: kind || null, text,
      onclick: (e) => { e.stopPropagation(); close(); run(); } })));
  const btn = h("button", { type: "button", class: cls || null, "aria-haspopup": "menu", "aria-expanded": "false",
                            "aria-label": label === "⋯" ? "Lisää toimintoja" : null, text: label,
                            onclick: (e) => { e.stopPropagation(); box.hidden ? open() : close(); } });
  const wrap = h("div", { class: "menu" }, btn, box);
  const outside = (e) => { if (!wrap.contains(e.target)) close(); };
  function open() {
    document.querySelectorAll(".menu .items:not([hidden])").forEach((b) => { b.hidden = true; });
    box.hidden = false; btn.setAttribute("aria-expanded", "true"); document.addEventListener("click", outside);
  }
  function close() { box.hidden = true; btn.setAttribute("aria-expanded", "false"); document.removeEventListener("click", outside); }
  return wrap;
}

export function modal(title, body, actions) {
  const close = () => back.remove();
  const back = h("div", { class: "modal-backdrop", onclick: (e) => { if (e.target === back) close(); } },
    h("section", { class: "modal", role: "dialog", "aria-modal": "true", "aria-label": title },
      h("div", { class: "head" }, h("h2", { text: title }),
        h("button", { class: "btn quiet small", type: "button", "aria-label": "Sulje", text: "✕", onclick: close })),
      h("div", { class: "body" }, body),
      actions ? h("div", { class: "foot" }, actions(close)) : null));
  document.body.append(back);
  const first = back.querySelector("textarea, input, select, button.primary");
  if (first) first.focus();
  return close;
}

const percent = (p) => Math.round((p || 0) * 100);
const progress = (text, p) => h("span", { class: "progress" }, h("span", { text }),
  h("span", { class: "bar", "aria-hidden": "true" }, h("span", { style: { width: `${percent(p)}%` } })), h("span", { text: `${percent(p)} %` }));

/** What a lecture that isn't written yet is doing, in words. */
function stateOf(j) {
  switch (j.status) {
    case "queued": return "Odottaa latausta";
    case "downloading": return j.detail === "odottaa latausvuoroa" ? "Odottaa latausvuoroa" : progress("Ladataan", j.progress);
    case "downloaded": return "Odottaa kuuntelua";
    case "transcribing": return j.detail && j.detail !== "kuunnellaan" ? `Kuunnellaan: ${j.detail}` : progress("Kuunnellaan", j.progress);
    case "transcribed": return j.write_ok ? "Kirjoitusjonossa" : "Kirjoittamatta";
    case "waiting": return "Odottaa halpaa aikaa";
    case "writing": return j.detail || "Kirjoitetaan";
    case "needs_course": return "Odottaa kurssin valintaa";
    case "new_course": return "Odottaa kurssin asetuksia";
    case "duplicate": return "Sama luento on jo kirjastossa";
    case "error": return "Ei onnistunut";
    default: return j.status;
  }
}

/* ---------- the course page ---------- */
export function renderCourse(view, key) {
  const c = course(key);
  const s = ctx.state;
  if (!c) { if (!view.firstChild) view.append(h("div", { class: "empty", text: "Ladataan…" })); return; }
  if (c.missing) { view.replaceChildren(h("div", { class: "empty", text: `Kurssia ${key} ei löytynyt.` })); return; }
  const jobs = s.jobs.filter((j) => (j.kind || "lecture") === "lecture" && (j.course_key || "") === (c.key === "Muut" ? "" : c.key));
  const sig = JSON.stringify([c.at, jobs.map((j) => [j.id, j.status, j.write_ok, percent(j.progress), j.detail, j.error, j.title, j.page]),
                              s.jobs.filter((j) => j.kind && j.kind !== "lecture" && j.course_key === c.key).map((j) => [j.id, j.status]),
                              ui.upload]);
  if (view.dataset.sig === sig) return;
  view.dataset.sig = sig;

  const written = c.chapters.length;
  const title = c.key === "Muut" ? "Muut luennot" : courseName(c.key, c.name) || c.key;
  const about = c.key === "Muut" ? "Luennot, joiden kurssi ei ole tiedossa."
    : [c.name ? `${c.key}.` : "", written ? `${written} ${written === 1 ? "luento" : "luentoa"} kirjoitettu.` : "Ei vielä kirjoitettuja luentoja.",
       examLine(c)].filter(Boolean).join(" ");
  view.replaceChildren(
    h("div", { class: "course-head" },
      h("div", {}, h("h1", { text: title }), h("p", { text: about })),
      c.key === "Muut" ? null : h("a", { href: `#/k/${enc(c.key)}/asetukset`, text: "Kurssin asetukset" })),
    ...(c.waiting ? [newCourseCard(c)] : []),
    h("div", { class: "course-grid" },
      h("div", { class: "main" }, lecturesCard(c, jobs)),
      c.key === "Muut" ? h("aside") : h("aside", {}, writeCard(c), materialsCard(c))));
}

function examLine(c) {
  const next = (c.assessments || []).filter((a) => a.date).sort((a, b) => a.date.localeCompare(b.date))
    .find((a) => a.date >= new Date().toISOString().slice(0, 10));
  if (!next) return "";
  const [y, m, d] = next.date.split("-").map(Number);
  return `${next.name} on ${d}.${m}.${next.label ? ` ja kattaa luennot ${next.label}` : ""}.`;
}

/** A course seen for the first time: its lectures wait until it has been set up. */
function newCourseCard(c) {
  const uses = h("input", { class: "field", style: { flex: "1 1 320px" }, value: c.uses || "", maxlength: 300,
                            placeholder: "esim. MATLAB, Python ja NumPy, tentti kynällä ja paperilla", "aria-label": "Mitä kurssi käyttää" });
  return h("section", { class: "card note", style: { marginBottom: "24px", display: "flex", flexDirection: "column", gap: "10px" } },
    h("h2", { style: { fontSize: "21px" }, text: "Uusi kurssi: lisää sen aineisto ennen ensimmäistä kirjoitusta" }),
    h("p", { text: `${c.waiting === 1 ? "Ensimmäinen luento on" : `${c.waiting} luentoa on`} kuunneltu. Ensimmäiset sivut onnistuvat paljon paremmin, `
      + "kun kalvot, kurssikirja ja tehtävänannot ovat mukana. Lisää ne oikealta, ja kerro mitä kurssi käyttää." }),
    h("div", { class: "formrow" }, uses,
      h("button", { class: "btn", type: "button", text: "Tallenna", onclick: () => change(c.key, `/api/courses/${enc(c.key)}/uses`, { uses: uses.value }) }),
      h("button", { class: "btn primary", type: "button", text: c.waiting === 1 ? "Kirjoita luento" : `Kirjoita ${c.waiting} luentoa`,
                    onclick: () => change(c.key, `/api/courses/${enc(c.key)}/start`) })));
}

function lecturesCard(c, jobs) {
  const byPage = new Map(jobs.filter((j) => j.page).map((j) => [j.page, j]));
  const pending = jobs.filter((j) => j.status !== "done" && (!j.page || !c.chapters.some((ch) => ch.href === j.page)));
  const unwritten = pending.filter((j) => j.status === "transcribed" && !j.write_ok);
  const rows = [
    ...c.chapters.map((ch) => writtenRow(c, ch, byPage.get(ch.href))),
    ...pending.map((j) => pendingRow(c, j)),
  ];
  return h("section", { class: "card" },
    h("div", { class: "head" }, h("h2", { text: "Luennot" }),
      unwritten.length ? h("button", { class: "btn outline small", type: "button",
        text: unwritten.length === 1 ? "Kirjoita luento" : `Kirjoita ${unwritten.length} luentoa`,
        onclick: () => change(c.key, `/api/courses/${enc(c.key)}/write`, {}) }) : null),
    rows.length ? h("table", { class: "lectures" },
      h("thead", {}, h("tr", {}, h("th", { text: "Nro" }), h("th", { text: "Aihe" }), h("th", { text: "Päivä" }),
        h("th", { text: "Sivu" }), h("th", {}, h("span", { class: "sr-only", text: "Toiminnot" })))),
      h("tbody", {}, rows))
      : h("div", { class: "body muted", text: "Ei vielä luentoja. Lisää Panopto-linkit oikeasta yläkulmasta." }),
    unwritten.length ? h("div", { class: "foot", text: `${unwritten.length === 1 ? "Yksi luento odottaa" : `${unwritten.length} luentoa odottaa`} `
      + "kirjoitusta. Jos sen kalvot tai tehtävänannot ovat tulossa, lisää ne ensin, niin ne ovat sivulla mukana." }) : null);
}

function writtenRow(c, ch, job) {
  const busy = job && job.status !== "done" && job.status !== "error";
  const href = enc(ch.href);
  const items = [
    ["Avaa sivu", () => window.open(pageUrl(ch.href), "_blank", "noopener")],
    ch.paper ? ["Avaa lukuteksti", () => window.open(pageUrl(ch.href, true), "_blank", "noopener")]
      : ["Kirjoita lukuteksti", () => post(`/api/pages/${href}/paper`)],
    ch.language && ch.language !== "fi" && !ch.translated ? ["Käännä suomeksi", () => post(`/api/pages/${href}/translate`)] : null,
    ["Kirjoita uudelleen", () => post(`/api/courses/${enc(c.key)}/regenerate?only=${href}`)],
    ["Kuuntele uudelleen", () => confirmIt("Ladataanko ja kuunnellaanko luento uudelleen? Sivu kirjoitetaan sen jälkeen uudelleen.")
      && post(`/api/courses/${enc(c.key)}/regenerate?transcribe=true&only=${href}`)],
    job ? ["Näytä tiedot ja loki", () => { location.hash = `#/tyo/${job.id}`; }] : null,
  ];
  const bad = job && job.status === "error";
  return h("tr", { class: bad ? "bad" : null },
    h("td", { text: ch.n }),
    h("td", { class: "title" }, h("a", { href: pageUrl(ch.href), target: "_blank", rel: "noopener", text: ch.title }),
      bad ? h("span", { class: "err", text: firstLine(job.error) }) : null),
    h("td", { class: "when", text: ch.date || "" }),
    h("td", { class: "state" }, busy ? stateOf(job) : bad ? h("button", { class: "linkbtn", type: "button", text: "Yritä uudelleen",
                                                                          onclick: () => post(`/api/jobs/${job.id}/retry`) })
      : h("a", { href: pageUrl(ch.href), target: "_blank", rel: "noopener", text: "Avaa" })),
    h("td", {}, busy ? null : menu(items)));
}

function pendingRow(c, j) {
  const wait = j.status === "transcribed" && !j.write_ok;
  const bad = j.status === "error";
  const items = [
    wait ? ["Kirjoita tämä nyt", () => post(`/api/jobs/${j.id}/now`)] : null,
    j.status === "duplicate" ? ["Kirjoita silti", () => post(`/api/jobs/${j.id}/keep`)] : null,
    ["Näytä tiedot ja loki", () => { location.hash = `#/tyo/${j.id}`; }],
    ["Poista", () => confirmIt(`Poistetaanko "${j.title || "luento"}"?`) && act(api(`/api/jobs/${j.id}`, { method: "DELETE" }), hooks.poll), "danger"],
  ];
  return h("tr", { class: bad ? "bad" : wait ? "wait" : null },
    h("td", {}),
    h("td", { class: "title" }, h("span", { class: j.title ? null : "muted", text: j.title || "Haetaan tietoja…" }),
      bad ? h("span", { class: "err", text: firstLine(j.error) }) : null),
    h("td", { class: "when", text: dayOf(j) }),
    h("td", { class: "state" }, bad ? h("button", { class: "linkbtn", type: "button", text: "Yritä uudelleen",
                                                     onclick: () => post(`/api/jobs/${j.id}/retry`) }) : stateOf(j)),
    h("td", {}, menu(items)));
}

const firstLine = (t) => String(t || "").split("\n").find((l) => l.trim()) || "";
function dayOf(j) {
  const m = /(\d{1,2})\.(\d{1,2})\.(\d{4})/.exec(j.title || "");
  return m ? `${+m[1]}.${+m[2]}.` : "";
}

/* ---------- what's been written from the course ---------- */
function writeCard(c) {
  const done = outputs(c);
  return h("section", { class: "card side outputs" },
    h("h2", { text: "Kirjoita kurssista" }),
    h("a", { href: `#/k/${enc(c.key)}/kirjoita?diary`, text: "Oppimispäiväkirja" }),
    h("a", { href: `#/k/${enc(c.key)}/kirjoita?review`, text: "Kertaus välikokeeseen" }),
    h("a", { href: `#/k/${enc(c.key)}/kirjoita?practice`, text: "Harjoituskoe" }),
    h("a", { href: `#/k/${enc(c.key)}/kirjoita?custom`, text: "Jotain muuta" }),
    done.length ? h("h3", { text: "Kirjoitetut" }) : null,
    done.map((o) => h("div", { class: "row done" },
      o.href ? h("a", { href: o.href, target: o.external ? "_blank" : null, rel: o.external ? "noopener" : null, text: o.title })
        : h("span", { text: o.title }),
      o.state ? h("span", { class: "meta", text: o.state }) : null)));
}

/** Everything written from the course, newest kind of thing first: documents, revisions, practice exams. */
function outputs(c) {
  const state = (b) => b && b.building ? "kirjoitetaan" : b && b.ok === false ? "ei onnistunut" : "";
  const list = [];
  for (const d of c.documents || [])
    list.push({ title: d.title || d.kind_name, href: `#/k/${enc(c.key)}/teksti/${enc(d.id)}`, state: state(d.build) || (d.page ? "" : "kesken") });
  for (const a of c.assessments || [])
    if (a.page || (a.build || {}).building)
      list.push({ title: `Kertaus: ${a.name}`, href: a.page ? pageUrl(a.page) : "", external: true, state: state(a.build) || (a.stale ? "vanhentunut" : "") });
  for (const p of c.practice || [])
    if (p.page || (p.build || {}).building)
      list.push({ title: `Harjoituskoe: ${p.name}`, href: p.page ? pageUrl(p.page) : "", external: true, state: state(p.build) });
  if (c.exam) list.push({ title: "Koko kurssin kertaus", href: pageUrl(c.exam), external: true, state: state(c.exam_build) });
  if (c.glossary) list.push({ title: "Käsitteet", href: pageUrl(c.glossary), external: true });
  return list;
}

/* ---------- the course's material ---------- */
function materialsCard(c) {
  const items = c.materials || [];
  const input = h("input", { type: "file", accept: "application/pdf,.pdf", multiple: true, hidden: true,
                             onchange: (e) => upload(c, [...e.target.files]) });
  const zone = h("div", { class: "drop",
    ondragover: (e) => { e.preventDefault(); zone.classList.add("over"); },
    ondragleave: () => zone.classList.remove("over"),
    ondrop: (e) => { e.preventDefault(); zone.classList.remove("over"); if (!ui.upload) upload(c, [...e.dataTransfer.files]); } },
    ui.upload ? `Luetaan ${ui.upload}…`
      : ["Pudota PDF tähän tai ", h("button", { class: "linkbtn", type: "button", text: "valitse tiedosto", onclick: () => input.click() }),
         ". Kalvot, kurssikirja, tehtävänannot ja vanhat tentit. Niiden teksti ja kuvat ovat sen jälkeen mukana kaikessa, mitä kurssista kirjoitetaan."],
    input);
  return h("section", { class: "card side materials" },
    h("h2", { text: "Kurssin aineisto" }),
    items.length ? h("table", {}, h("tbody", {}, items.map((m) => materialRow(c, m)))) : null,
    zone);
}

function materialRow(c, m) {
  const base = `/api/courses/${enc(c.key)}/materials/${enc(m.id)}`;
  const kinds = Object.entries(KIND_ONE).filter(([k]) => k !== m.kind)
    .map(([k, label]) => [`Tämä on: ${label}`, () => change(c.key, base, { kind: k })]);
  const linked = m.kind === "slides" ? (m.links.length ? `luennot ${[...new Set(m.links.map((l) => l.n).filter(Boolean))].join(", ")}` : "ei linkitetty") : "";
  return h("tr", {},
    h("td", {}, h("a", { href: m.url, target: "_blank", rel: "noopener", text: m.label, title: m.name }),
      linked ? h("div", { class: "meta", text: linked }) : null),
    h("td", {}, `${KIND_ONE[m.kind] || m.kind}, ${m.pages} s.`,
      menu([
        m.kind === "slides" && c.chapters.length ? ["Mihin luentoihin kalvot kuuluvat…", () => linkEditor(c, m)] : null,
        ...kinds,
        ["Nimeä uudelleen…", () => { const v = window.prompt("Nimi", m.label); if (v && v.trim()) change(c.key, base, { label: v.trim() }); }],
        ["Poista…", () => confirmIt(`Poistetaanko ${m.label}?`) && change(c.key, base, undefined, "DELETE"), "danger"],
      ])));
}

async function upload(c, files) {
  const pdfs = files.filter((f) => /\.pdf$/i.test(f.name) || f.type === "application/pdf");
  if (!pdfs.length) { toast("Vain PDF-tiedostot käyvät."); return; }
  const said = [];
  for (const f of pdfs) {
    ui.upload = f.name;
    hooks.render();
    try {
      const r = await fetch(`/api/courses/${enc(c.key)}/materials?name=${enc(f.name)}`,
                            { method: "POST", body: f, headers: { "Content-Type": "application/pdf" } });
      const j = await r.json().catch(() => ({}));
      said.push(j.message || (r.ok ? `${f.name} lisätty` : `${f.name}: HTTP ${r.status}`));
    } catch (e) {
      said.push(`${f.name}: ${e.message}`);
    }
  }
  ui.upload = null;
  toast(said.join(" · "));
  await loadCourse(c.key, true);
  hooks.render();
}

/** Which lectures a slide deck belongs to, page range by page range. Used to pick its pictures and text. */
function linkEditor(c, m) {
  const rows = m.links.length ? m.links.map((l) => ({ lecture: l.lecture, a: l.pages[0], b: l.pages[1] }))
    : [{ lecture: (c.chapters[0] || {}).stem || "", a: 1, b: m.pages }];
  const list = h("div", { class: "stack" });
  const paint = () => list.replaceChildren(...rows.map((row, k) => {
    const lecture = h("select", { "aria-label": "Luento", onchange: (e) => { row.lecture = e.target.value; } },
      c.chapters.map((ch) => h("option", { value: ch.stem, text: `${ch.n}. ${ch.title}` })));
    lecture.value = row.lecture;
    const num = (key, label) => h("input", { type: "number", min: 1, max: m.pages, value: row[key], "aria-label": label,
                                             style: { width: "80px" }, oninput: (e) => { row[key] = +e.target.value || 1; } });
    return h("div", { class: "formrow" }, "Sivut", num("a", "Ensimmäinen sivu"), "–", num("b", "Viimeinen sivu"), "kuuluvat luentoon", lecture,
      h("button", { class: "btn quiet small", type: "button", text: "Poista", onclick: () => { rows.splice(k, 1); paint(); } }));
  }));
  paint();
  modal(`${m.label}: mihin luentoihin kalvot kuuluvat`, [list,
    h("button", { class: "linkbtn", type: "button", text: "Lisää väli", style: { alignSelf: "flex-start" },
                  onclick: () => { const last = rows[rows.length - 1];
                                   rows.push({ lecture: last ? last.lecture : "", a: last ? Math.min(last.b + 1, m.pages) : 1, b: m.pages }); paint(); } }),
    h("p", { class: "hint", text: "Luennon kalvot menevät mallille, kun luento kirjoitetaan, ja niistä voi valita kuvia teksteihin." })],
  (close) => [h("span"), h("div", { class: "formrow" },
    h("button", { class: "btn", type: "button", text: "Peru", onclick: close }),
    h("button", { class: "btn primary", type: "button", text: "Tallenna", onclick: () => {
      const links = rows.filter((r) => r.lecture).map((r) => ({ lecture: r.lecture, pages: [r.a, r.b] }));
      close(); change(c.key, `/api/courses/${enc(c.key)}/materials/${enc(m.id)}`, { links });
    } }))]);
}

/* ---------- the course's own settings ---------- */
export function renderCourseSettings(view, key) {
  const c = course(key);
  if (!c || c.missing) { if (!view.firstChild) view.append(h("div", { class: "empty", text: "Ladataan…" })); return; }
  const sig = JSON.stringify([c.at, (c.rebuild || {}).building]);
  if (view.dataset.sig === sig) return;
  view.dataset.sig = sig;
  const name = h("input", { class: "field", value: c.name || "", style: { width: "100%" }, "aria-label": "Kurssin nimi" });
  const uses = h("input", { class: "field", value: c.uses || "", style: { width: "100%" }, maxlength: 300, "aria-label": "Mitä kurssi käyttää",
                            placeholder: "esim. Python: NumPy, scikit-learn; tentti kynällä ja paperilla" });
  const sp = c.spoken || {};
  const lang = h("select", { "aria-label": "Luentojen kieli" },
    h("option", { value: "", text: sp.learned ? `Tunnista (kuultu: ${LANG_NAME[sp.learned] || sp.learned})` : "Tunnista jokaisesta tallenteesta" }),
    Object.entries(LANG_NAME).map(([k, v]) => h("option", { value: k, text: v })));
  lang.value = sp.set || "";
  const row = (title, desc, ...ctrl) => h("div", { class: "srow2" },
    h("div", { class: "row-meta" }, h("p", { class: "row-title", text: title }), desc ? h("p", { class: "row-desc", text: desc }) : null),
    h("div", { class: "row-ctrl", style: { flex: "0 1 420px" } }, ...ctrl));
  const r = c.rebuild || {};
  view.replaceChildren(h("div", { class: "setpage" },
    h("div", { class: "sethead" }, h("h1", { text: `${courseName(c.key, c.name) || c.key}: asetukset` }),
      h("a", { href: `#/k/${enc(c.key)}`, text: "Takaisin kurssiin" })),
    h("div", { class: "scard" },
      row("Nimi", `Kurssikoodi ${c.key}.`, name,
        h("button", { class: "btn small", type: "button", text: "Tallenna",
                      onclick: () => change(c.key, "/api/courses", { key: c.key, name: name.value }) })),
      row("Mitä kurssi käyttää", "Menee mallille jokaisen sivun mukana ja voittaa sen, mitä luennoilta on päätelty.", uses,
        h("button", { class: "btn small", type: "button", text: "Tallenna",
                      onclick: () => change(c.key, `/api/courses/${enc(c.key)}/uses`, { uses: uses.value }) })),
      row("Luentojen kieli", "Asetettu kieli voittaa aina, ellei tallenne ole selvästi muulla kielellä.", lang,
        h("button", { class: "btn small", type: "button", text: "Tallenna",
                      onclick: () => change(c.key, `/api/courses/${enc(c.key)}/spoken`, { language: lang.value }) }))),
    h("div", { class: "section-head" }, h("h2", { text: "Panopto-kansiot" }),
      h("p", { text: "Näiden kansioiden tallenteet kuuluvat tälle kurssille ilman kysymistä." })),
    h("div", { class: "scard" }, (c.folders || []).length ? c.folders.map((f) => row(f.name, f.auto ? "tunnistettu kansion nimestä" : "valittu käsin",
      h("button", { class: "btn small quiet", type: "button", text: "Unohda",
                    onclick: () => confirmIt(`Unohdetaanko, että kansio "${f.name}" kuuluu tälle kurssille?`)
                      && change(c.key, "/api/folders", { folder: f.name, remove: true }) })))
      : h("p", { class: "row-desc pad", text: "Ei yhtään: kurssi tunnistetaan luentojen nimistä." })),
    h("div", { class: "section-head" }, h("h2", { text: "Kaikki luennot kerralla" })),
    h("div", { class: "scard" },
      row("Kirjoita kaikki luennot uudelleen", `${c.chapters.length} luentoa, yksi kirjoitus kustakin. Hyödyllinen, jos aineistoa on tullut lisää.`,
        h("button", { class: "btn small", type: "button", text: "Kirjoita uudelleen", disabled: !c.chapters.length,
                      onclick: () => confirmIt(`Kirjoitetaanko kaikki ${c.chapters.length} luentoa uudelleen?`)
                        && change(c.key, `/api/courses/${enc(c.key)}/regenerate`) })),
      row("Etsi kalvoille niiden luennot", "Käsin tallennetut linkit säilyvät.",
        h("button", { class: "btn small", type: "button", text: "Etsi", onclick: () => change(c.key, `/api/courses/${enc(c.key)}/relink`) })),
      row("Rakenna kurssitieto uudelleen", "Jos kurssin käsitteet ovat sekoittuneet. Yksi kutsu luentoa kohden; nykyinen tallennetaan varmuuskopioksi.",
        h("button", { class: "btn small", type: "button", text: r.building ? "Rakennetaan…" : "Rakenna", disabled: !!r.building || !c.chapters.length,
                      onclick: () => confirmIt("Rakennetaanko kurssitieto uudelleen?") && change(c.key, `/api/courses/${enc(c.key)}/rebuild`) })))));
}
