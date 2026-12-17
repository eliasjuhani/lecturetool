// "Kirjoita kurssista": pick what to write, from which lectures, with which material and instructions.
// A revision and a practice exam use the course's existing builders; a learning diary and anything
// else become documents (documents.py).
import { ctx } from "./store.js";
import { h } from "./dom.js";
import { api, act, toast } from "./api.js";
import { course, courseName, loadCourse, KIND_ONE } from "./course.js";

const enc = encodeURIComponent;
const WHAT = [
  ["review", "Kertaus välikokeeseen", "Tiivistelmä, kaavat, tyypilliset virheet ja harjoitustehtävät"],
  ["diary", "Oppimispäiväkirja", "Omalla äänelläsi: mitä opit ja mikä jäi auki"],
  ["practice", "Harjoituskoe", "Kysymyksiä vanhojen tenttien tapaan, vastaukset perässä"],
  ["custom", "Jotain muuta", "Kerro ohjeissa, mitä tarvitset"],
];
// what's chosen, kept while the view is open so a repaint doesn't lose it
const FILE_FORMATS = [["", "Vain sivu"], ["pdf", "PDF"], ["docx", "Word"], ["md", "Markdown"]];
const form = { key: null, what: "", lectures: new Set(), materials: new Set(), instructions: "", attachments: [], title: "", name: "", format: "pdf",
               date: "", scope: "", depth: "normal", length: "normal", types: null, typeChoices: null, busy: false };
const DEPTHS = [["short", "Tiivis", "noin 10 askelta ja kahden sivun tiivistelmä"], ["normal", "Normaali", "20–30 askelta"],
                ["deep", "Laaja", "johdot ja toinen esimerkki jokaisesta menetelmästä"]];
const INSTRUCTIONS_MAX = 16000;        // materials.INSTRUCTIONS_MAX
const ATTACH_MAX = 10;                 // materials.ATTACH_MAX
const fmtSize = (b) => !b ? "" : b < 1024 * 1024 ? `${Math.max(1, Math.round(b / 1024))} kt` : `${(b / 1048576).toFixed(1)} Mt`;
const LENGTHS = [["short", "Lyhyt, noin 45 min"], ["normal", "Normaali, noin 2 h"], ["long", "Pitkä, noin 3 h"]];

function reset(c, what) {
  form.key = c.key;
  form.what = what || "review";
  const next = (c.assessments || []).find((a) => a.date >= new Date().toISOString().slice(0, 10)) || (c.assessments || [])[0];
  form.lectures = new Set(next && form.what === "review" ? next.lectures : c.chapters.map((ch) => ch.stem));
  form.materials = new Set();
  form.instructions = "";
  form.attachments = [];
  form.title = "";
  form.name = next ? next.name : "Välikoe 1";
  form.date = next ? next.date : "";
  form.scope = next ? next.id : "";
  form.depth = next && next.depth ? next.depth : c.exam_depth || "normal";
  form.length = "normal";
  form.types = null;
}

export function renderWrite(view, key) {
  const c = course(key);
  if (!c || c.missing) { if (!view.firstChild) view.append(h("div", { class: "empty", text: "Ladataan…" })); return; }
  const what = ((ctx.route || {}).what || "review").split("&")[0];
  if (form.key !== c.key || (WHAT.some(([k]) => k === what) && what !== form.what && !view.dataset.sig)) reset(c, what);
  if (form.what === "practice" && !form.typeChoices) loadTypes(c);
  const sig = JSON.stringify([c.at, form.what, [...form.lectures], [...form.materials], form.busy, !!form.typeChoices,
                              form.types && [...form.types], form.scope, form.depth, form.format]);
  if (view.dataset.sig === sig) return;
  view.dataset.sig = sig;
  view.replaceChildren(
    h("div", { class: "course-head" },
      h("div", {}, h("h1", { text: "Kirjoita kurssista" }), h("p", { text: c.name ? `${courseName(c.key, c.name)}, ${c.key}.` : `${c.key}.` })),
      h("a", { href: `#/k/${enc(c.key)}`, text: "Takaisin kurssiin" })),
    h("div", { class: "write-grid" }, whatCard(c), form.what === "practice" ? practiceScope(c) : lecturesCard(c), extrasCard(c)),
    bottomBar(c));
}

function repaint() {
  const v = document.getElementById("view");
  delete v.dataset.sig;
  renderWrite(v, form.key);
}

async function loadTypes(c) {
  form.typeChoices = [];
  try {
    const r = await api(`/api/courses/${enc(c.key)}/question-types`);
    form.typeChoices = r.types || [];
    form.types = new Set(form.typeChoices.filter((t) => t.suggested).map((t) => t.id));
  } catch (e) { toast(e.message); }
  repaint();
}

function whatCard(c) {
  return h("fieldset", { class: "card side", style: { margin: 0 } },
    h("legend", { class: "sr-only", text: "Mitä kirjoitetaan" }),
    h("h2", { text: "Mitä kirjoitetaan" }),
    WHAT.map(([k, title, desc]) => h("label", { class: "choice" + (form.what === k ? " on" : "") },
      h("input", { type: "radio", name: "what", value: k, checked: form.what === k, style: { marginTop: "4px" },
                   onchange: () => { form.what = k; if (k === "review" || k === "practice") pickAssessment(c, form.scope); repaint(); } }),
      h("span", {}, h("b", { text: title }), h("span", { class: "d", text: desc })))));
}

function pickAssessment(c, id) {
  const a = (c.assessments || []).find((x) => x.id === id);
  if (!a) return;
  form.scope = a.id;
  form.name = a.name;
  form.date = a.date || "";
  form.depth = a.depth || form.depth;
  if (form.what === "review") form.lectures = new Set(a.lectures);
}

function lecturesCard(c) {
  const chapters = c.chapters;
  const numbers = chapters.map((ch) => ch.n);
  const chosen = chapters.filter((ch) => form.lectures.has(ch.stem)).map((ch) => ch.n);
  const range = (a, b) => { form.lectures = new Set(chapters.filter((ch) => ch.n >= a && ch.n <= b).map((ch) => ch.stem)); repaint(); };
  const from = h("select", { "aria-label": "Ensimmäinen luento" }, numbers.map((n) => h("option", { value: n, text: n })));
  const to = h("select", { "aria-label": "Viimeinen luento" }, numbers.map((n) => h("option", { value: n, text: n })));
  from.value = chosen.length ? Math.min(...chosen) : numbers[0];
  to.value = chosen.length ? Math.max(...chosen) : numbers[numbers.length - 1];
  from.onchange = to.onchange = () => range(+from.value, +to.value);
  const presets = [
    ...(c.assessments || []).map((a) => [`${a.name}: luennot ${a.label || "–"}`, () => { pickAssessment(c, a.id); form.lectures = new Set(a.lectures); repaint(); },
                                         same(form.lectures, a.lectures)]),
    ["Uusin luento", () => range(numbers[numbers.length - 1], numbers[numbers.length - 1]),
     form.lectures.size === 1 && form.lectures.has((chapters[chapters.length - 1] || {}).stem)],
    ["Kaikki luennot", () => range(numbers[0], numbers[numbers.length - 1]), form.lectures.size === chapters.length],
  ];
  return h("section", { class: "card side" },
    h("h2", { text: "Mistä luennoista" }),
    chapters.length ? [
      h("div", { class: "presets" }, presets.map(([label, run, on]) => h("button", { class: "btn small" + (on ? " on" : ""), type: "button", text: label, onclick: run }))),
      h("div", { class: "formrow", style: { margin: "8px 0" } }, "Luennot", from, "–", to, h("span", { class: "hint", text: "tai valitse yksitellen" })),
      h("table", { class: "picklist" }, h("tbody", {}, chapters.map((ch) => h("tr", { class: form.lectures.has(ch.stem) ? "on" : null },
        h("td", { style: { width: "28px" } }, h("input", { type: "checkbox", checked: form.lectures.has(ch.stem), "aria-label": `Luento ${ch.n}`,
          onchange: (e) => { if (e.target.checked) form.lectures.add(ch.stem); else form.lectures.delete(ch.stem); repaint(); } })),
        h("td", { style: { width: "28px" }, class: "muted", text: ch.n }),
        h("td", { text: ch.title }),
        h("td", { class: "meta", style: { textAlign: "right" }, text: ch.date || "" })))))]
      : h("p", { class: "muted", text: "Kurssilla ei ole vielä kirjoitettuja luentoja." }));
}

function choiceSelect(options, value, set, label) {
  const s = h("select", { "aria-label": label, onchange: (e) => set(e.target.value) },
    options.map(([k, text]) => h("option", { value: k, text })));
  s.value = value;
  return s;
}

const same = (set, list) => set.size === (list || []).length && (list || []).every((x) => set.has(x));

function practiceScope(c) {
  const parts = c.assessments || [];
  const types = form.typeChoices || [];
  return h("section", { class: "card side" },
    h("h2", { text: "Mistä harjoituskoe tehdään" }),
    h("label", { class: "choice" + (!form.scope ? " on" : "") },
      h("input", { type: "radio", name: "scope", checked: !form.scope, onchange: () => { form.scope = ""; repaint(); } }),
      h("span", {}, h("b", { text: "Koko kurssi" }))),
    parts.map((a) => h("label", { class: "choice" + (form.scope === a.id ? " on" : "") },
      h("input", { type: "radio", name: "scope", checked: form.scope === a.id, onchange: () => { pickAssessment(c, a.id); repaint(); } }),
      h("span", {}, h("b", { text: a.name }), h("span", { class: "d", text: a.label ? `luennot ${a.label}` : "" })))),
    parts.length ? null : h("p", { class: "hint", text: "Välikokeen voi rajata tekemällä ensin kertauksen välikokeeseen." }),
    h("h3", { text: "Pituus" }),
    choiceSelect(LENGTHS.map(([k, label]) => [k, label]), form.length, (v) => { form.length = v; }, "Pituus"),
    h("h3", { text: "Kysymystyypit" }),
    !form.typeChoices ? h("p", { class: "hint", text: "Ladataan…" }) : types.map((t) => h("label", { class: "formrow", title: t.why || "" },
      h("input", { type: "checkbox", checked: form.types && form.types.has(t.id),
                   onchange: (e) => { if (e.target.checked) form.types.add(t.id); else form.types.delete(t.id); repaint(); } }),
      t.label)));
}

function extrasCard(c) {
  const usable = (c.materials || []).filter((m) => m.kind !== "slides"
    && (form.what !== "review" || ["exam", "exercise", "sheet"].includes(m.kind)));
  const instructions = h("textarea", { class: "instr", rows: 6, value: form.instructions, "aria-label": "Ohjeet tai tehtävänanto",
    placeholder: form.what === "diary" ? "Liitä opettajan ohje. Esim. 1–2 sivua, pohdi omaa oppimistasi, käytä esimerkkiä luennolta."
      : form.what === "review" ? "Mitä tiedät kokeesta: millaisia tehtäviä, saako laskimen, mitä painotetaan."
      : "Kerro, mitä tarvitset. Esim. yhden sivun tiivistelmä tenttiin, tai vastaukset harjoitukseen 4.",
    oninput: (e) => { form.instructions = e.target.value; count(); } });
  instructions.value = form.instructions;
  // Files that belong with the instructions (the assignment, a Word template, the teacher's guidelines) stay
  // files: they're listed under the box and go to the model with it. Pick, drop or paste several at once.
  const status = h("span", { class: "hint" });
  const count = () => {
    const n = form.instructions.length;
    status.textContent = n > INSTRUCTIONS_MAX ? `Liian pitkä: ${n} / ${INSTRUCTIONS_MAX} merkkiä, loppu jää pois.` : "";
  };
  const files = h("div", { class: "files" });
  const paintFiles = () => files.replaceChildren(...form.attachments.map((a) =>
    h("span", { class: "file" + (a.busy ? " busy" : ""), title: a.chars ? `${a.chars} merkkiä tekstiä` : null },
      h("span", { class: "fname", text: a.name }),
      a.busy ? h("span", { class: "fsize", text: "luetaan…" }) : h("span", { class: "fsize", text: fmtSize(a.bytes) }),
      a.busy ? null : h("button", { class: "x", type: "button", text: "×", "aria-label": `Poista ${a.name}`,
        onclick: () => { form.attachments = form.attachments.filter((x) => x !== a); paintFiles(); } }))));
  const attach = async (list) => {
    for (const f of list) {
      if (form.attachments.filter((a) => !a.busy).length >= ATTACH_MAX) { toast(`Enintään ${ATTACH_MAX} tiedostoa.`); break; }
      const slot = { name: f.name, busy: true };
      form.attachments.push(slot);
      paintFiles();
      try {
        const r = await fetch(`/api/courses/${enc(c.key)}/attachments?name=${enc(f.name)}`,
                              { method: "POST", body: f, headers: { "Content-Type": "application/octet-stream" } });
        const j = await r.json().catch(() => ({}));
        if (!j.ok) throw new Error(j.message || `${f.name}: HTTP ${r.status}`);
        const same = form.attachments.find((a) => a.id === j.id);
        if (same) form.attachments = form.attachments.filter((a) => a !== slot);      // attached twice
        else Object.assign(slot, { id: j.id, name: j.name, bytes: j.bytes, chars: j.chars, busy: false });
      } catch (e) {
        form.attachments = form.attachments.filter((a) => a !== slot);
        toast(e.message.startsWith(f.name) ? e.message : `${f.name}: ${e.message}`);
      }
      paintFiles();
    }
  };
  const picker = h("input", { type: "file", multiple: true, hidden: true,
                              accept: ".pdf,.docx,.dotx,.docm,.txt,.md,application/pdf,text/plain,"
                                      + "application/vnd.openxmlformats-officedocument.wordprocessingml.document,"
                                      + "application/vnd.openxmlformats-officedocument.wordprocessingml.template",
                              onchange: (e) => { attach([...e.target.files]); e.target.value = ""; } });
  instructions.ondragover = (e) => { e.preventDefault(); instructions.classList.add("over"); };
  instructions.ondragleave = () => instructions.classList.remove("over");
  instructions.ondrop = (e) => {
    instructions.classList.remove("over");
    if (!e.dataTransfer.files.length) return;         // dropped text goes in as usual
    e.preventDefault();
    attach([...e.dataTransfer.files]);
  };
  instructions.onpaste = (e) => {
    const pasted = [...((e.clipboardData && e.clipboardData.files) || [])];
    if (!pasted.length) return;                        // pasted text goes in as usual
    e.preventDefault();
    attach(pasted);
  };
  const attachRow = h("div", { class: "attachrow" }, files,
    h("div", { class: "formrow" },
      h("button", { class: "btn small", type: "button", text: "Liitä tiedostoja", onclick: () => picker.click() }),
      h("span", { class: "hint", text: "PDF, Word tai teksti. Voit myös vetää tai liittää ne ruutuun." }), status, picker));
  paintFiles();
  count();
  const isDoc = form.what === "diary" || form.what === "custom";
  const title = isDoc ? h("input", { class: "field", value: form.title, placeholder: form.what === "diary" ? "Esim. Viikko 37" : "Nimi",
                                     "aria-label": "Nimi", oninput: (e) => { form.title = e.target.value; } }) : null;
  // which exam this revision is for: an existing midterm (updated) or a new one, chosen explicitly so
  // changing the lectures never quietly rewrites another midterm's list
  const target = form.what === "review" ? choiceSelect(
    [...(c.assessments || []).map((a) => [a.id, a.name]), ["", "Uusi koe…"]], form.scope,
    (v) => { if (v) pickAssessment(c, v); else { form.scope = ""; form.name = ""; form.date = ""; } repaint(); }, "Koe") : null;
  const name = form.what === "review" && !form.scope ? h("input", { class: "field", value: form.name, placeholder: "Kokeen nimi, esim. Välikoe 2",
                                                                      "aria-label": "Kokeen nimi", oninput: (e) => { form.name = e.target.value; } }) : null;
  const date = form.what === "review" ? h("input", { type: "date", value: form.date, "aria-label": "Kokeen päivä",
                                                     oninput: (e) => { form.date = e.target.value; } }) : null;
  // the file to hand in, made as soon as the text is written; a Word template attached above sets the Word file's styles
  const format = isDoc ? h("div", { class: "formrow" },
    h("div", { class: "presets", role: "radiogroup", "aria-label": "Tiedostomuoto" },
      FILE_FORMATS.map(([k, label]) => h("button", { type: "button", role: "radio", class: "btn small" + (form.format === k ? " on" : ""),
        "aria-checked": String(form.format === k), text: label, onclick: () => { form.format = k; repaint(); } }))),
    h("span", { class: "hint", text: form.format === "docx" ? "Liitetyn Word-pohjan tyyleillä, jos liität sellaisen."
                                    : form.format ? "Valmis ladattavaksi heti, kun teksti on kirjoitettu." : "Tiedoston voi ladata myöhemminkin." })) : null;
  return h("section", { class: "card side" },
    isDoc ? [h("h2", { text: "Nimi" }), title, h("h2", { style: { marginTop: "12px" }, text: "Tiedostona" }), format] : null,
    form.what === "review" ? [h("h2", { text: "Koe" }), h("div", { class: "formrow" }, target, name, date),
      h("h2", { style: { marginTop: "12px" }, text: "Laajuus" }),
      DEPTHS.map(([k, label, desc]) => h("label", { class: "choice" + (form.depth === k ? " on" : "") },
        h("input", { type: "radio", name: "depth", checked: form.depth === k, style: { marginTop: "4px" },
                     onchange: () => { form.depth = k; repaint(); } }),
        h("span", {}, h("b", { text: label }), h("span", { class: "d", text: desc }))))] : null,
    h("h2", { style: { marginTop: isDoc || form.what === "review" ? "12px" : 0 },
              text: form.what === "review" ? "Vanhat kokeet ja lunttilappu" : "Aineistoa mukaan" }),
    usable.length ? usable.map((m) => h("label", { class: "formrow" },
      h("input", { type: "checkbox", checked: form.materials.has(m.id),
                   onchange: (e) => { if (e.target.checked) form.materials.add(m.id); else form.materials.delete(m.id); } }),
      `${m.label} (${KIND_ONE[m.kind] || m.kind})`))
      : h("p", { class: "hint", text: form.what === "review" ? "Ei vanhoja kokeita. Ne voi lisätä kurssin aineistoon." : "Kalvot tulevat mukaan luentojen kautta. Muun aineiston voi lisätä kurssin sivulta." }),
    h("h2", { style: { marginTop: "12px" }, text: "Ohjeet tai tehtävänanto" }), instructions, attachRow);
}

function bottomBar(c) {
  const n = form.lectures.size;
  const label = { review: "Kirjoita kertaus", diary: "Kirjoita luonnos", practice: "Kirjoita harjoituskoe", custom: "Kirjoita luonnos" }[form.what];
  const unwritten = (ctx.state.jobs || []).filter((j) => j.course_key === c.key && j.status === "transcribed" && !j.write_ok).length;
  const what = form.what === "practice" ? (form.scope ? `Harjoituskoe: ${form.name}.` : "Harjoituskoe koko kurssista.")
    : `${WHAT.find(([k]) => k === form.what)[1]} ${n === c.chapters.length ? "kaikista luennoista" : n === 1 ? "yhdestä luennosta" : `${n} luennosta`}.`;
  return h("div", { class: "card bottombar" },
    h("p", { class: "muted" }, what, unwritten ? ` Kurssilla on ${unwritten} kirjoittamatonta luentoa; ne eivät ole mukana ennen kuin ne on kirjoitettu.` : ""),
    h("button", { class: "btn primary", type: "button", text: form.busy ? "Lähetetään…" : label,
                  disabled: form.busy || (form.what !== "practice" && !n) || (form.what === "practice" && (!form.types || !form.types.size)),
                  onclick: () => submit(c) }));
}

async function submit(c) {
  if (form.attachments.some((a) => a.busy)) { toast("Odota, tiedostoja luetaan vielä."); return; }
  form.busy = true;
  repaint();
  const base = `/api/courses/${enc(c.key)}`;
  // the files attached here; for a midterm or practice exam that already has some, none attached keeps those
  const files = form.attachments.map((a) => a.id).filter(Boolean);
  try {
    if (form.what === "diary" || form.what === "custom") {
      const r = await act(api(`${base}/documents`, { method: "POST", body: { kind: form.what, title: form.title,
        lectures: [...form.lectures], materials: [...form.materials], instructions: form.instructions, attachments: files,
        format: form.format } }));
      if (r && r.ok) { await loadCourse(c.key, true); location.hash = `#/k/${enc(c.key)}/teksti/${enc(r.id)}`; }
    } else if (form.what === "review") {
      const r = await act(api(`${base}/assessments`, { method: "POST", body: { id: form.scope || null, name: form.name || "Välikoe",
        date: form.date, lectures: [...form.lectures], materials: [...form.materials], depth: form.depth,
        instructions: form.instructions || null, attachments: files.length ? files : null } }));
      if (r && r.ok) {
        await act(api(`${base}/assessments/${enc(r.id)}/build`, { method: "POST" }));
        form.key = null;
        await loadCourse(c.key, true);
        location.hash = `#/k/${enc(c.key)}`;
      }
    } else {
      const r = await act(api(`${base}/practice`, { method: "POST", body: { name: form.scope ? `Harjoituskoe: ${form.name}` : "Harjoituskoe",
        scope: form.scope, types: [...(form.types || [])], length: form.length, instructions: form.instructions || null,
        attachments: files.length ? files : null, build: true } }));
      if (r && r.ok) { await loadCourse(c.key, true); location.hash = `#/k/${enc(c.key)}`; }
    }
  } finally {
    form.busy = false;
    form.key = null;          // a fresh form next time
  }
}
