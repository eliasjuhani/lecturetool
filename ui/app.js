// The page: which view is open (the address says which: #/k/CSE.SIG.100, #/k/CSE.SIG.100/kirjoita,
// #/k/CSE.SIG.100/teksti/d1, #/tyo/12, #/asetukset), the course tabs, the banners, and asking app.py
// what has changed every second and a half.
import { ctx, hooks } from "./store.js";
import { $, h } from "./dom.js";
import { api, act } from "./api.js";
import { renderCourse, renderCourseSettings, loadCourse, menu, courseName } from "./course.js";
import { renderWrite } from "./write.js";
import { renderDoc, loadDoc } from "./doc.js";
import { openAdd } from "./add.js";
import { renderJob, liveJob, stopJob } from "./job.js";
import { RUNNING } from "./jobs.js";
import { renderSettings, loadFolders } from "./settings.js";

const view = $("#view");
const PROVIDER_NAME = { deepseek: "DeepSeek", anthropic: "Anthropic", "claude-code": "Claude Code" };
const MAX_TABS = 7;

/* ---------- where we are ---------- */
function readHash() {
  const [path, query] = location.hash.replace(/^#\/?/, "").split("?");
  const parts = path.split("/").map(decodeURIComponent);
  if (parts[0] === "k" && parts[1]) {
    if (parts[2] === "kirjoita") return { name: "write", key: parts[1], what: query || "" };
    if (parts[2] === "teksti" && parts[3]) return { name: "doc", key: parts[1], doc: parts[3] };
    if (parts[2] === "asetukset") return { name: "course-settings", key: parts[1] };
    return { name: "course", key: parts[1] };
  }
  if (parts[0] === "tyo" && parts[1]) return { name: "job", job: Number(parts[1]) || null };
  if (parts[0] === "asetukset") return { name: "settings" };
  return { name: "home" };
}

function route() {
  const r = readHash();
  if (r.name !== (ctx.route || {}).name || r.key !== (ctx.route || {}).key || r.doc !== (ctx.route || {}).doc) {
    stopJob();
    view.replaceChildren();
    delete view.dataset.sig;
    window.scrollTo(0, 0);
  }
  ctx.route = r;
  ctx.courseKey = r.key || ctx.courseKey;
  ctx.jobId = r.job || null;
  render();
  refresh(true);
}

hooks.render = () => render();
hooks.poll = () => poll();
// job.js calls this to go back from a job's details: to its course, or the start
hooks.select = (x) => {
  if (x == null) { location.hash = ctx.courseKey ? `#/k/${encodeURIComponent(ctx.courseKey)}` : "#/"; return; }
  location.hash = `#/tyo/${x}`;
};

/* ---------- painting ---------- */
function render() {
  const s = ctx.state;
  if (!s) return;
  paintTabs();
  paintBanner(s);
  const r = ctx.route || readHash();
  $("#settings-link").classList.toggle("on", r.name === "settings");
  if (r.name === "home") {
    const first = firstCourse();
    if (first) { location.replace(`#/k/${encodeURIComponent(first)}`); return; }
    view.replaceChildren(h("div", { class: "empty" },
      h("h1", { text: "Ei vielä luentoja" }),
      h("p", { style: { marginTop: "8px" }, text: "Lisää ensimmäiset Panopto-linkit oikeasta yläkulmasta. Ne ladataan ja kuunnellaan heti." })));
  } else if (r.name === "course") renderCourse(view, r.key);
  else if (r.name === "course-settings") renderCourseSettings(view, r.key);
  else if (r.name === "write") renderWrite(view, r.key);
  else if (r.name === "doc") renderDoc(view, r.key, r.doc);
  else if (r.name === "job") paintJob();
  else renderSettings(view);
}

function firstCourse() {
  const list = (ctx.courseList || {}).courses || [];
  return (list.find((c) => c.key !== "Muut") || list[0] || {}).key;
}

/** The course tabs: the most recently active first, the rest in a menu, so seven or seventeen both fit. */
function paintTabs() {
  const list = ((ctx.courseList || {}).courses || []).slice();
  const active = (ctx.route || {}).key;
  const sig = JSON.stringify([list.map((c) => [c.key, c.name, c.busy, c.new, c.updated]), active]);
  const nav = $("#tabs");
  if (nav.dataset.sig === sig) return;
  nav.dataset.sig = sig;
  list.sort((a, b) => (a.key === "Muut") - (b.key === "Muut") || (b.updated || "").localeCompare(a.updated || "")
                      || a.key.localeCompare(b.key));
  let shown = list.slice(0, MAX_TABS);
  const rest = list.slice(MAX_TABS);
  // the open course is always a tab, even if it's an old one
  const open = rest.find((c) => c.key === active);
  if (open) { shown = [...shown.slice(0, MAX_TABS - 1), open]; rest.splice(rest.indexOf(open), 1, list[MAX_TABS - 1]); }
  const label = (c) => c.key === "Muut" ? "Muut luennot" : shortName(c);
  nav.replaceChildren(
    ...shown.map((c) => h("a", { href: `#/k/${encodeURIComponent(c.key)}`, class: c.key === active ? "on" : null, title: c.key === "Muut" ? null : courseName(c.key, c.name) || null,
                                 "aria-current": c.key === active ? "page" : null },
      label(c), c.new ? h("span", { class: "new", text: "uusi" }) : null)),
    rest.length ? menu([
      ...rest.map((c) => [[label(c), courseName(c.key, c.name)].filter((x, i, a) => x && a.indexOf(x) === i).join(" · "), () => { location.hash = `#/k/${encodeURIComponent(c.key)}`; }]),
      ["Uusi kurssi…", newCourse],
    ], `Muut kurssit (${rest.length}) ▾`, "tab")
      : h("button", { class: "tab", type: "button", text: "+", title: "Uusi kurssi", "aria-label": "Uusi kurssi", onclick: newCourse }));
}

/** A tab is the course's code ("TBM.010"): short enough that every course fits. Its name is in the tooltip. */
function shortName(c) {
  return c.key;
}

async function newCourse() {
  const key = (window.prompt("Kurssikoodi (esim. CSE.SIG.100)") || "").trim();
  if (!key) return;
  const name = (window.prompt("Kurssin nimi (voi jättää tyhjäksi)") || "").trim();
  const r = await act(api("/api/courses", { method: "POST", body: { key, name } }));
  if (r && r.ok !== false) { await loadCourseList(); location.hash = `#/k/${encodeURIComponent(r.key || key)}`; }
}

function paintBanner(s) {
  const out = [];
  const reason = s.settings.pause_reason || "";
  const paused = s.settings.paused === "1";
  const go = (label, run) => h("button", { class: "btn small", type: "button", text: label, onclick: run });
  if (offline.on)
    out.push(h("div", { class: "banner bad" }, h("span", { class: "grow", text: "Yhteys sovellukseen katkesi. Onko se vielä käynnissä? Yritetään uudelleen…" })));
  // A banner that can be closed stays closed until what it says changes (a new pause, another provider).
  const closable = (id, node) => {
    if (dismissed.has(id)) return null;
    node.append(h("button", { class: "btn small quiet", type: "button", text: "×", title: "Sulje", "aria-label": "Sulje ilmoitus",
                              onclick: () => { dismissed.add(id); saveDismissed(); delete $("#banner").dataset.sig; paintBanner(ctx.state); } }));
    return node;
  };
  if (paused && reason.startsWith("key:")) {
    const p = reason.slice(4);
    const name = PROVIDER_NAME[p] || p;
    out.push(closable(`key:${p}:${s.settings.model}`, h("div", { class: "banner bad" },
      h("span", { class: "grow", text: `Kirjoitus pysäytettiin, koska ${name} ei hyväksynyt avainta. Tallenna uusi avain tai vaihda malli asetuksista`
                                       + (s.cli && p === "anthropic" ? " Claude-tilaukseen (ei API-maksuja)." : ".") }),
      go("Avaa asetukset", () => { location.hash = "#/asetukset"; }),
      go("Jatka silti", () => act(api("/api/settings", { method: "POST", body: { paused: false } }), poll)))));
  }
  else if (paused)
    out.push(h("div", { class: "banner" }, h("span", { class: "grow", text: "Kaikki on pysäytetty: mitään ei ladata eikä kirjoiteta ennen kuin jatkat." }),
      go("Jatka", () => act(api("/api/settings", { method: "POST", body: { paused: false } }), poll))));
  else if (!s.has_key && s.jobs.some((j) => ["writing", "waiting"].includes(j.status) || (j.status === "transcribed" && j.write_ok)))
    out.push(closable(`nokey:${s.provider}`, h("div", { class: "banner bad" }, h("span", { class: "grow", text: `${PROVIDER_NAME[s.provider]}-avain puuttuu, joten mitään ei voi kirjoittaa.` }),
      go("Lisää avain", () => { location.hash = "#/asetukset"; }))));
  for (const [p, until] of Object.entries(s.holds || {}))
    out.push(h("div", { class: "banner" }, h("span", { class: "grow",
      text: `${PROVIDER_NAME[p] || p}-käyttöraja on täynnä. Kirjoitus jatkuu itsestään klo ${new Date(until).toLocaleTimeString("fi-FI", { hour: "2-digit", minute: "2-digit" })}, kunhan sovellus on käynnissä.` })));
  const stuck = s.jobs.filter((j) => j.status === "queued" || (j.status === "error" && j.failed_on === "login")).length;
  if (s.login && s.login.running)
    out.push(h("div", { class: "banner" }, h("span", { class: "grow",
      text: "Kirjaudu Panoptoon avautuvassa selainikkunassa. Ikkuna sulkeutuu itsestään, kun luento aukeaa, ja lataukset jatkuvat." })));
  else if (s.login_bad)
    out.push(h("div", { class: "banner bad" },
      h("span", { class: "grow", text: `Panopto-kirjautuminen on vanhentunut, joten ${stuck === 1 ? "yksi lataus odottaa" : `${stuck} latausta odottaa`}.` }),
      go("Kirjaudu uudelleen", (e) => { e.currentTarget.disabled = true; e.currentTarget.textContent = "Avataan selain…";
                                         act(api("/api/login", { method: "POST" }), poll); })));
  // recordings whose course nobody has said yet, and new ones still on their way without one
  const unsorted = s.jobs.filter((j) => (j.kind || "lecture") === "lecture" && j.status === "needs_course");
  if (unsorted.length) out.push(unsortedBanner(unsorted));
  const shown = out.filter(Boolean);
  const sig = JSON.stringify([shown.length, offline.on, paused, reason, s.settings.model, s.has_key, s.holds, s.login, s.login_bad, stuck,
                              unsorted.map((j) => [j.id, j.title]), [...dismissed]]);
  if ($("#banner").dataset.sig === sig) return;
  $("#banner").dataset.sig = sig;
  $("#banner").replaceChildren(...shown);
}

// banners closed with ×, for this browser tab's session
const dismissed = new Set((() => { try { return JSON.parse(sessionStorage.getItem("lb-dismissed") || "[]"); } catch (e) { return []; } })());
function saveDismissed() {
  try { sessionStorage.setItem("lb-dismissed", JSON.stringify([...dismissed])); } catch (e) { /* private window: closed until reload */ }
}

/** "Mille kurssille tämä kuuluu?" asked once, right where it's seen, for every recording it concerns. */
function unsortedBanner(jobs) {
  const courses = ((ctx.courseList || {}).courses || []).filter((c) => c.key !== "Muut");
  return h("div", { class: "banner warn", style: { flexDirection: "column", alignItems: "stretch" } },
    jobs.map((j) => {
      const pick = h("select", { "aria-label": `Kurssi: ${j.title || "luento"}` },
        h("option", { value: "", text: "Valitse kurssi" }),
        courses.map((c) => h("option", { value: c.key, text: c.name ? `${courseName(c.key, c.name)} (${c.key})` : c.key })),
        h("option", { value: "__new", text: "Uusi kurssi…" }));
      const save = async () => {
        let course = pick.value;
        if (course === "__new") course = (window.prompt("Uuden kurssin koodi (esim. TBM.010)") || "").trim();
        if (!course) return;
        await act(api(`/api/jobs/${j.id}/course`, { method: "POST", body: { course } }), poll);
      };
      return h("div", { class: "formrow" },
        h("span", { class: "grow", style: { flex: "1 1 auto" } }, h("b", { text: j.title || "Luento" }),
          " on kuunneltu, mutta sen Panopto-kansiosta ei selviä kurssi. Valinta muistetaan saman kansion seuraaville tallenteille."),
        pick, h("button", { class: "btn small outline", type: "button", text: "Tallenna", onclick: save }));
    }));
}

/* ---------- a job's details (from a lecture row's menu) ---------- */
let jobSeq = 0;
async function fetchJob() {
  const id = ctx.jobId;
  const seq = ++jobSeq;
  let d;
  try { d = { ...(await api(`/api/jobs/${id}`)), id }; }
  catch (e) { d = { id, gone: true }; }
  if (seq === jobSeq && ctx.jobId === id) ctx.detail = d;
}

function paintJob() {
  const d = ctx.detail;
  if (!d || d.id !== ctx.jobId) { if (!view.firstChild) view.append(h("div", { class: "empty", text: "Ladataan…" })); return; }
  if (d.gone) { view.replaceChildren(h("div", { class: "empty", text: "Tätä työtä ei ole enää." })); return; }
  const fresh = ctx.state.jobs.find((j) => j.id === d.id);
  renderJob(view, { ...d, job: { ...d.job, ...(fresh || {}) } });
}

/* ---------- theme: follows the computer, or what was picked in the settings ---------- */
window.addEventListener("storage", (e) => {
  if (e.key === "lb-theme") document.documentElement.setAttribute("data-theme", e.newValue || "");
});

/* ---------- asking app.py ---------- */
const offline = { on: false, fails: 0 };
let timer = null, inflight = null, again = false;

async function loadCourseList() {
  try { ctx.courseList = await api("/api/course-list"); } catch (e) { /* the next poll tries again */ }
}

/** What the open view shows beyond /api/state, fetched again when the jobs it depends on changed. */
async function refresh(force) {
  if (!ctx.state) return;
  const sig = ctx.state.jobs.map((j) => `${j.id}:${j.status}:${j.page || ""}:${j.course_key || ""}`).join();
  const changed = force || sig !== ctx.jobsSig || Date.now() - (ctx.refreshedAt || 0) > 30000;
  if (changed) {
    ctx.jobsSig = sig;
    ctx.refreshedAt = Date.now();
    await loadCourseList();
  }
  const r = ctx.route || {};
  if (r.key && changed && ["course", "write", "course-settings", "doc"].includes(r.name)) await loadCourse(r.key, true);
  if (r.name === "doc" && changed) await loadDoc(r.key, r.doc);
  if (r.name === "job") await fetchJob();
  if (r.name === "settings") await loadFolders(force);
  render();
}

async function poll() {
  if (inflight) { again = true; return inflight; }
  clearTimeout(timer);
  inflight = (async () => {
    try {
      const r = await api(`/api/state?v=${ctx.v}`);
      const wasOffline = offline.on;
      offline.fails = 0;
      offline.on = false;
      if (!r.unchanged) {
        ctx.state = r;
        ctx.v = r.v;
        await refresh(false);
      } else if (wasOffline) {
        render();
      } else if ((ctx.route || {}).name === "job") {
        const j = ctx.state.jobs.find((x) => x.id === ctx.jobId);
        liveJob(j);
        if (j && RUNNING.includes(j.status)) await refresh(false);
      }
    } catch (e) {
      offline.fails += 1;
      if (offline.fails >= 2 && !offline.on) {
        offline.on = true;
        if (ctx.state) paintBanner(ctx.state);
        else $("#banner").replaceChildren(h("div", { class: "banner bad" }, "Yhteys sovellukseen katkesi. Onko se käynnissä?"));
      }
    } finally {
      inflight = null;
      if (again) { again = false; poll(); } else schedule();
    }
  })();
  return inflight;
}

function schedule() {
  clearTimeout(timer);
  if (document.hidden) return;            // a hidden tab asks nothing; coming back asks at once
  timer = setTimeout(poll, offline.fails ? Math.min(15000, 1500 * 2 ** offline.fails) : 1500);
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });

$("#add").addEventListener("click", () => openAdd());
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && document.querySelector(".modal-backdrop")) document.querySelector(".modal-backdrop").click();
});

window.addEventListener("hashchange", route);
ctx.route = readHash();
ctx.courseKey = ctx.route.key || null;
ctx.jobId = ctx.route.job || null;      // a reload on a job's details shows that job, not "Tätä työtä ei ole enää"
poll();
