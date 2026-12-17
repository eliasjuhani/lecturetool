// One job's details, opened from a lecture's menu: what to do with it, how it went, what it cost, and
// its log. Each card repaints only when what it shows has changed, so the log keeps its scroll position
// and any text selected in it while the job runs.
import { ctx, hooks } from "./store.js";
import { h, keyed, fmt, confirmIt } from "./dom.js";
import { api, act, toast } from "./api.js";
import { KIND, RUNNING, chipOf, primaryAction, post, pageUrl } from "./jobs.js";
import { explain } from "./explain.js";

const STATUS_TEXT = {
  queued: "Jonossa", downloading: "Lataus", downloaded: "Ladattu", transcribing: "Litterointi", transcribed: "Odottaa kirjoitusta",
  waiting: "Odottaa halpaa aikaa", writing: "Kirjoitus", done: "Valmis", error: "Virhe",
  duplicate: "Merkitty samaksi luennoksi", needs_course: "Odottaa kurssin valintaa",
  new_course: "Uusi kurssi: odottaa materiaaleja",
};
const STEP_TEXT = {
  page: "sivu", check: "tarkistus, kurssitieto ja lukuteksti", translate: "käännös suomeksi", exam: "kertaussivu",
  rebuild: "kurssitieto luento kerrallaan", publish: "julkaisu", sheet: "tulostettava tiivistelmä",
};
const STAGE_TEXT = {
  page: "Sivu", verify: "Tarkistus", digest: "Kurssitieto", paper: "Lukuteksti", translate: "Käännös",
  exam: "Kertaussivu", sheet: "Tiivistelmä",
};
const WAITING = ["queued", "transcribed", "waiting"];

let logTimer = null;
let live = null;        // the open job's parts that follow each poll: {id, detail, bar, since, took}

/** Paint the job's details. `focus` = "course" puts the cursor in the course field. */
export function renderJob(detail, d, focus) {
  const j = d.job;
  const s = ctx.state;
  let page = detail.querySelector(":scope > .jobpage");
  if (detail.dataset.job !== String(j.id) || !page) {
    stopJob();
    page = h("div", { class: "jobpage" });
    detail.replaceChildren(page);
    detail.dataset.job = String(j.id);
    detail.scrollTop = 0;
  }
  const parts = [
    { key: "back", sig: "", render: () => h("a", { class: "backlink", href: "#", text: "‹ Takaisin",
                                                    onclick: (e) => { e.preventDefault(); hooks.select(null); } }) },
    { key: "head", sig: JSON.stringify([j.title, j.course, j.kind, j.page, j.url, j.course_key]), render: () => head(j) },
    { key: "actions", sig: JSON.stringify([j.status, j.can_regen, j.can_cancel, j.page, j.url, j.course_key, j.kind, j.media_mb,
                                          j.write_now, j.retry_at, j.cost, (primaryAction(j, s) || {}).label]),
      render: () => actionBar(j, s) },
    // what needs you and where it stands across the top; the rest (stages, costs, transcript, log) folded away
    { key: "top", sig: "", render: () => h("div", { class: "stack" }) },
    { key: "more", sig: "", render: () => h("details", { class: "more" },
        h("summary", { text: "Vaiheet, kulut ja loki" }),
        // the steps down the left, costs and the transcript stacked on the right
        h("div", { class: "jobcols" }, h("div", { class: "stack", dataset: { key: "left" } }), h("div", { class: "stack", dataset: { key: "right" } })),
        h("div", { class: "stack", dataset: { key: "bottom" } })) },
  ];
  keyed(page, parts, (x) => x.key, (x) => x.render(), (x) => x.sig);
  const part = (key) => page.querySelector(`:scope > [data-key="${key}"]`) ||
                        page.querySelector(`:scope > [data-key="more"] [data-key="${key}"]`);
  const paint = (box, cards) => keyed(box, cards, (x) => x.key, (x) => x.render(), (x) => x.sig);

  const running = RUNNING.includes(j.status);
  const top = [];
  if (j.status === "needs_course")
    top.push({ key: "course", sig: JSON.stringify([j.course_key, j.folder]), render: () => courseCard(j) });
  if (j.status === "new_course")
    top.push({ key: "newcourse", sig: String(j.course_key), render: () => newCourseCard(j) });
  if (j.status === "error" && j.error)
    top.push({ key: "error", sig: j.error, render: () => errorCard(j) });
  top.push({ key: "status", sig: JSON.stringify([j.status, chipOf(j).text, j.tokens_in, j.tokens_out, j.cost, j.model,
                                                j.created, running ? "" : j.updated]),
             render: () => statusCard(j) });
  if (d.page) top.push({ key: "page", sig: JSON.stringify(d.page), render: () => pageCard(d.page) });
  paint(part("top"), top);
  paint(part("left"), [{ key: "timeline", sig: JSON.stringify([j.status, d.events]), render: () => timelineCard(j, d.events) }]);
  const cards = [];
  if (d.costs.length) cards.push({ key: "costs", sig: JSON.stringify([d.costs, j.price_exact]), render: () => costCard(j, d.costs) });
  if (d.transcript) cards.push({ key: "transcript", sig: JSON.stringify([d.transcript, d.info && d.info.channel]),
                                 render: () => transcriptCard(j, d.transcript, d.info) });
  paint(part("right"), cards);
  paint(part("bottom"), [{ key: "log", sig: String(j.id), render: () => logCard(j) }]);
  liveJob(j);

  if (focus === "course") {
    const inp = detail.querySelector("input.coursein");
    if (inp) inp.focus();
  }
}

/** Every poll: the progress line and the running step's time, without repainting a card. */
export function liveJob(j) {
  if (!live || !j || live.id !== j.id) return;
  if (live.detail) live.detail.textContent = progressText(j);
  if (live.bar) live.bar.style.width = Math.round((j.progress || 0) * 100) + "%";
  if (live.took && live.since) live.took.textContent = fmt.dur((Date.now() - new Date(live.since)) / 1000);
}

/** The worker's progress line while it works. Once a job is done it's a file path and counts, which the page card says better. */
function progressText(j) {
  return RUNNING.includes(j.status) || WAITING.includes(j.status) ? j.detail || "" : "";
}

function head(j) {
  return h("header", { class: "jobhead" },
    h("div", { class: "kick" },
      j.course ? h("span", { text: j.course }) : null,
      j.kind !== "lecture" ? h("span", { class: "kindtag", text: KIND[j.kind] || j.kind }) : null,
      h("span", { class: "id", text: `työ #${j.id}` })),
    h("h1", { text: j.title || KIND[j.kind] || "Luento" }),
    jobLinks(j));
}

function jobLinks(j) {
  const links = [];
  if (j.page) {
    links.push(h("a", { href: pageUrl(j.page), target: "_blank", rel: "noopener", text: j.kind === "exam" ? "Avaa kertaussivu ↗" : "Avaa sivu ↗" }));
    if (j.kind === "lecture") links.push(h("a", { href: pageUrl(j.page, true), target: "_blank", rel: "noopener", text: "Lue tekstinä ↗" }));
  }
  if (j.url && /^https?:/.test(j.url)) links.push(h("a", { href: j.url, target: "_blank", rel: "noopener", text: "Panopto ↗" }));
  if (j.course_key) links.push(h("a", { href: `#/k/${encodeURIComponent(j.course_key)}`, text: `Kurssi ${j.course_key}` }));
  return links.length ? h("div", { class: "links" }, ...links) : null;
}

function actionBar(j, s) {
  const bar = [];
  const p = primaryAction(j, s);
  if (p && p.href) bar.push(h("a", { class: "btn primary", href: p.href, target: "_blank", rel: "noopener", text: p.label + " ↗" }));
  else if (p && j.status !== "needs_course")
    bar.push(h("button", { class: "btn primary", type: "button", text: p.label, title: p.title || null,
                           onclick: (e) => { e.currentTarget.disabled = true; p.run(); } }));
  if (j.kind === "lecture" && j.can_regen && !RUNNING.includes(j.status) && !j.can_cancel)
    bar.push(h("button", { class: "btn", type: "button", text: "Kirjoita uudelleen",
      title: "Kirjoittaa sivun uudelleen levyllä olevasta litteroinnista",
      onclick: () => {
        const last = j.cost ? ` Viimeksi se maksoi ${fmt.money(j.cost, j.price_exact !== false)}.` : "";
        if (confirmIt(`Kirjoitetaanko "${j.title || "luento"}" uudelleen?${last} Peru palauttaa nykyisen sivun.`))
          post(`/api/jobs/${j.id}/regenerate`);
      } }));
  if (j.kind === "lecture" && ["done", "error", "duplicate", "transcribed", "needs_course"].includes(j.status) && j.url)
    bar.push(h("button", { class: "btn", type: "button", text: "Litteroi uudelleen",
      title: "Lataa ja kuuntele luento uudestaan (kieli tunnistetaan), kirjoita sitten sivu",
      onclick: () => confirmIt("Litteroidaanko luento uudelleen? Se ladataan ja kuunnellaan uudestaan, ja sivu kirjoitetaan sitten uudelleen.")
        && post(`/api/jobs/${j.id}/retranscribe`) }));
  if (j.media_mb && j.status === "done")
    bar.push(h("button", { class: "btn", type: "button", text: `Poista video · ${j.media_mb} MB`,
                           title: "Litterointi ja sivu säilyvät; vain ladattu video ja ääni poistetaan",
                           onclick: () => post(`/api/jobs/${j.id}/sweep`) }));

  const items = [];
  // one lecture written with the subscription's Sonnet, whatever model is chosen for the rest: a way to
  // try it on one page first. A spent usage limit makes it wait for the reset and carry on by itself.
  if (j.kind === "lecture" && j.can_regen && !RUNNING.includes(j.status) && !j.can_cancel && s.cli)
    items.push(["Kirjoita uudelleen: Claude · Sonnet", () => {
      if (confirmIt(`Kirjoitetaanko "${j.title || "luento"}" uudelleen Claude Coden Sonnetilla? Muut luennot `
                    + "kirjoitetaan edelleen asetusten mallilla. Jos käyttöraja tulee vastaan, työ odottaa nollautumista "
                    + "ja jatkuu itsestään. Peru palauttaa nykyisen sivun."))
        post(`/api/jobs/${j.id}/regenerate?model=claude-code-sonnet`);
    }]);
  if (WAITING.includes(j.status)) {
    items.push(["Siirrä jonon kärkeen", () => post(`/api/jobs/${j.id}/move`, { to: "top" })]);
    items.push(["Siirrä jonon hännille", () => post(`/api/jobs/${j.id}/move`, { to: "bottom" })]);
  }
  items.push(["Poista jonosta", () => {
    const busy = RUNNING.includes(j.status);
    const text = busy ? "Poistetaanko työ? Se pysäytetään kesken." : "Poistetaanko työ jonosta? Kirjastossa oleva sivu säilyy.";
    if (confirmIt(text)) act(api(`/api/jobs/${j.id}`, { method: "DELETE" }), () => { hooks.select(null); hooks.poll(); });
  }, "danger"]);
  bar.push(menu(items));
  return h("div", { class: "actionbar" }, ...bar);
}

export function menu(items) {
  const box = h("div", { class: "items", hidden: true, role: "menu" },
    items.map(([label, run, cls]) => h("button", { type: "button", role: "menuitem", class: cls || null, text: label,
                                                   onclick: () => { close(); run(); } })));
  const btn = h("button", { class: "btn quiet", type: "button", "aria-haspopup": "menu", "aria-expanded": "false",
                            title: "Lisää toimintoja", "aria-label": "Lisää toimintoja", text: "⋯",
                            onclick: (e) => { e.stopPropagation(); box.hidden ? open() : close(); } });
  const outside = (e) => { if (!box.contains(e.target)) close(); };
  const esc = (e) => { if (e.key === "Escape") { close(); btn.focus(); } };
  // the list is placed against the window, not the card, so no pane edge can cut it off
  function place() {
    const r = btn.getBoundingClientRect(), w = box.offsetWidth, ht = box.offsetHeight;
    let left = r.right - w;
    if (left < 8) left = Math.min(r.left, window.innerWidth - w - 8);
    let top = r.bottom + 6;
    if (top + ht > window.innerHeight - 8) top = Math.max(8, r.top - 6 - ht);
    box.style.left = Math.max(8, left) + "px";
    box.style.top = top + "px";
  }
  function open() {
    box.hidden = false;
    place();
    window.addEventListener("scroll", close, true);
    window.addEventListener("resize", close);
    btn.setAttribute("aria-expanded", "true");
    document.addEventListener("keydown", esc);
    setTimeout(() => document.addEventListener("click", outside), 0);   // not the click that opened it
    const first = box.querySelector("button");
    if (first) first.focus();
  }
  function close() {
    box.hidden = true;
    btn.setAttribute("aria-expanded", "false");
    document.removeEventListener("click", outside);
    document.removeEventListener("keydown", esc);
    window.removeEventListener("scroll", close, true);
    window.removeEventListener("resize", close);
  }
  return h("div", { class: "menu" }, btn, box);
}

function courseCard(j) {
  const input = h("input", { class: "field coursein", list: "coursekeys", value: j.course_key || "", maxlength: 32,
                             placeholder: "esim. CSE.SIG.100", "aria-label": "Kurssikoodi", autocomplete: "off",
                             onkeydown: (e) => { if (e.key === "Enter") save(); } });
  const save = () => {
    const v = input.value.trim().toUpperCase();
    if (!v) { input.focus(); return; }
    post(`/api/jobs/${j.id}/course`, { course: v, remember: true });
  };
  return h("section", { class: "card note" },
    h("h4", { text: "Mille kurssille tämä luento kuuluu?" }),
    h("p", { class: "soft" }, "Nimestä ei löytynyt kurssikoodia (LS104:n kaltainen koodi on luentosali, ei kurssi). ",
      j.folder ? ["Valinta muistetaan Panopto-kansiolle ", h("b", { text: j.folder }), ", joten seuraavia luentoja sieltä ei kysytä."]
               : "Valinta koskee tätä luentoa."),
    h("div", { class: "formrow" }, input,
      h("button", { class: "btn primary", type: "button", text: "Vahvista", onclick: save }),
      h("button", { class: "btn", type: "button", text: "Ei kurssia", title: "Luento ei kuulu millekään kurssille",
                    onclick: () => post(`/api/jobs/${j.id}/course`, { course: "", remember: true }) })));
}

/** The first lecture(s) of a course: what it works in and its materials can be set before anything is written. */
export function newCourseCard(j) {
  const key = j.course_key;
  const waiting = (ctx.state.jobs || []).filter((x) => x.status === "new_course" && x.course_key === key).length;
  const uses = h("input", { class: "field", maxlength: 300, placeholder: "esim. MATLAB; Python: NumPy, SciPy; tentti käsin",
                            "aria-label": "Mitä kurssi käyttää" });
  api(`/api/courses/${encodeURIComponent(key)}`).then((c) => { if (!uses.value) uses.value = c.uses || ""; }).catch(() => {});
  const write = async () => {
    if (uses.value.trim()) await api(`/api/courses/${encodeURIComponent(key)}/uses`, { method: "POST", body: { uses: uses.value } });
    act(api(`/api/courses/${encodeURIComponent(key)}/start`, { method: "POST" }), hooks.poll);
  };
  return h("section", { class: "card note" },
    h("h4", { text: `Uusi kurssi ${key}` }),
    h("p", { class: "soft" }, "Luento on litteroitu, mutta sitä ei ole vielä kirjoitettu. Lisää ensin kurssin ",
      h("a", { href: `#/k/${encodeURIComponent(key)}`, text: "kalvot, kurssikirja ja harjoitukset" }),
      ", niin malli käyttää niistä luentoon sopivat kohdat jo ensimmäisellä kirjoituksella."),
    h("label", { class: "meta", text: "Kurssi käyttää (malli päättelee muuten itse luennosta ja materiaaleista)" }),
    h("div", { class: "formrow" }, uses,
      h("button", { class: "btn primary", type: "button", text: waiting > 1 ? `Kirjoita ${waiting} luentoa` : "Kirjoita", onclick: write })));
}

function errorCard(j) {
  const x = explain(j.error);
  return h("section", { class: "card err" },
    h("h4", { text: x.title }), h("p", { text: x.fix }),
    h("details", { class: "errmore" }, h("summary", { text: "Näytä virheilmoitus" }), h("pre", { class: "errtext", text: j.error })));
}

function statusCard(j) {
  const chip = chipOf(j);
  const busy = RUNNING.includes(j.status);
  const bits = [];
  if (j.tokens_in) bits.push(`${fmt.k(j.tokens_in)} + ${fmt.k(j.tokens_out)} tokenia · ${fmt.money(j.cost, j.price_exact !== false)}`);
  if (j.model) bits.push(j.model);
  const detail = h("span", { class: "soft", text: progressText(j) });
  const bar = busy ? h("i") : null;
  const same = live && live.id === j.id;
  live = { id: j.id, detail, bar, since: same ? live.since : null, took: same ? live.took : null };
  if (j.created) bits.push(busy ? `lisätty ${fmt.when(j.created)}` : `lisätty ${fmt.when(j.created)} · päivitetty ${fmt.when(j.updated)}`);
  return h("section", { class: "card statusline", "aria-label": "Tila" },
    h("span", { class: "chip " + chip.cls, text: chip.text }), detail,
    bits.length ? h("span", { class: "meta end", text: bits.join(" · ") }) : null,
    busy ? h("div", { class: "bar" }, bar) : null);
}

function pageCard(p) {
  const flags = p.flagged || [];
  return h("section", { class: "card" },
    h("h3", { text: "Sivu" }),
    h("div", { class: "facts" },
      fact(p.steps, "askelta"), fact(p.questions, "kysymystä"), fact(p.recalls, "muistista"),
      p.problems ? fact(p.problems, "tehtävää") : null,
      fact(p.paper ? "✓" : "–", "lukuteksti")),
    flags.length ? h("div", { style: { marginTop: "12px" } },
      h("p", { class: "flag", text: `⚑ ${flags.length} kohtaa tarkistettavaksi tallenteesta` }),
      h("ul", { class: "meta", style: { margin: "4px 0 0", paddingLeft: "18px" } },
        flags.slice(0, 6).map((f) => h("li", {}, h("b", { text: f.title || `askel ${f.i + 1}` }), ": ",
                                       (f.flags || []).join(" · "))))) : null);
}

function fact(value, label) {
  return h("div", { class: "fact" }, h("b", { text: value ?? "–" }), h("span", { text: label }));
}

function timelineCard(j, events) {
  const rows = [];
  if (live && live.id === j.id) { live.since = null; live.took = null; }
  let day = new Date().toDateString();    // the date is shown when it is not today, once per day
  events.forEach((e, i) => {
    const next = events[i + 1];
    const on = new Date(e.ts).toDateString();
    const when = on === day ? fmt.hhmm(e.ts) : `${fmt.day(e.ts)} ${fmt.hhmm(e.ts)}`;
    day = on;
    const running = !next && RUNNING.concat(WAITING).includes(j.status);
    const took = (next ? new Date(next.ts) : new Date()) - new Date(e.ts);
    const text = e.status === "writing" && STEP_TEXT[e.detail] ? `Kirjoitus: ${STEP_TEXT[e.detail]}` : (STATUS_TEXT[e.status] || e.status);
    const mark = e.status === "error" ? "✕" : running ? "●" : "✓";
    // "Valmis" lasts until the next rewrite, weeks later: not a duration worth showing
    const ended = e.status === "done" || e.status === "error";
    const d = h("span", { class: "d", text: took > 0 && (next || running) && !ended ? fmt.dur(took / 1000) : "" });
    if (running && live && live.id === j.id) { live.since = e.ts; live.took = d; }
    rows.push(h("li", {},
      h("span", { class: "t", text: when }),
      h("span", { class: "mk" + (e.status === "error" ? " bad" : running ? " now" : ""), text: mark }),
      h("span", { text }), d));
  });
  return h("section", { class: "card" },
    h("h3", { text: "Vaiheet" }),
    rows.length ? h("ol", { class: "timeline" }, rows) : h("p", { class: "meta", text: "Ei vaiheita vielä (vanha työ)." }));
}

function costCard(j, costs) {
  const byStage = new Map();
  for (const c of costs) {
    const k = c.stage || c.kind || "?";
    const x = byStage.get(k) || { n: 0, tin: 0, tout: 0, cost: 0 };
    x.n += 1; x.tin += c.tokens_in; x.tout += c.tokens_out; x.cost += c.cost;
    byStage.set(k, x);
  }
  const exact = j.price_exact !== false;
  const total = [...byStage.values()].reduce((a, x) => a + x.cost, 0);
  return h("section", { class: "card" },
    h("h3", { text: "Kulut" }),
    h("table", { class: "t" },
      h("thead", {}, h("tr", {}, h("th", { text: "Vaihe" }), h("th", { class: "num", text: "Kutsuja" }),
        h("th", { class: "num", text: "Tokenit" }), h("th", { class: "num", text: "Hinta" }))),
      h("tbody", {}, [...byStage].map(([k, x]) => h("tr", {},
        h("td", { text: STAGE_TEXT[k] || k }), h("td", { class: "num", text: x.n }),
        h("td", { class: "num", text: `${fmt.k(x.tin)} + ${fmt.k(x.tout)}` }), h("td", { class: "num", text: fmt.money(x.cost, exact) })))),
      h("tfoot", {}, h("tr", {}, h("td", { text: "Yhteensä" }), h("td", {}), h("td", {}),
        h("td", { class: "num", text: fmt.money(total, exact) })))),
    h("p", { class: "meta", style: { marginTop: "8px" },
             text: "Kaikki kirjoituskerrat, myös uudelleenkirjoitukset." + (exact ? "" : " Malli puuttuu hintataulukosta: hinta on arvio.") }));
}

/** What listening across the recording said, and why the transcript is in the language it is. */
function heardText(hd) {
  const said = `Kuultiin ${hd.language} ${Math.round((hd.share || 0) * 100)} % (ensimmäisenä ${hd.top}/${hd.stretches} kohdassa)`;
  if (hd.fixed) return `${said} · kurssille asetettu kieli ${hd.asked} käytettiin`;
  if (hd.asked && hd.asked !== hd.language) return `${said} · pyydettiin ${hd.asked}`;
  return said;
}

function transcriptCard(j, t, info) {
  const bits = [];
  if (t.language) bits.push(fact(`${t.language}${t.language_prob ? ` ${Math.round(t.language_prob * 100)} %` : ""}`, "kieli"));
  if (t.minutes) bits.push(fact(`${t.minutes} min`, "pituus"));
  if (t.realtime_x) bits.push(fact(`${t.realtime_x}×`, "nopeus"));
  if (t.low_conf_pct != null) bits.push(fact(`${t.low_conf_pct} %`, "epävarmoja sanoja"));
  return h("section", { class: "card" },
    h("h3", { text: "Litterointi" }),
    h("div", { class: "facts" }, bits),
    t.heard && t.heard.language ? h("p", { class: "meta", style: { marginTop: "10px" }, text: heardText(t.heard) }) : null,
    info && info.channel ? h("p", { class: "meta", style: { marginTop: "6px" }, text: `Panopto-kansio: ${info.channel}` }) : null,
    h("div", { class: "formrow", style: { marginTop: "10px" } },
      h("a", { class: "btn small", href: `/api/jobs/${j.id}/transcript`, target: "_blank", rel: "noopener", text: "Näytä litterointi ↗" }),
      h("a", { class: "btn small", href: `/api/jobs/${j.id}/transcript?srt=1`, text: "Lataa .srt" })));
}

function logCard(j) {
  clearInterval(logTimer);
  const pre = h("pre", { class: "log", tabindex: "0", "aria-label": "Loki", text: "…" });
  const follow = h("input", { type: "checkbox", checked: RUNNING.includes(j.status) || WAITING.includes(j.status) });
  const load = async () => {
    try {
      const text = await api(`/api/jobs/${j.id}/log?tail=400`);
      if (pre.dataset.text === text) return;
      // don't pull the text away from under a selection
      const sel = window.getSelection();
      if (sel && !sel.isCollapsed && pre.contains(sel.anchorNode)) return;
      const atEnd = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 8;
      pre.dataset.text = text;
      pre.textContent = text || "Ei lokia vielä.";
      if (atEnd || follow.checked) pre.scrollTop = pre.scrollHeight;
    } catch (e) { pre.textContent = "Lokia ei saatu: " + e.message; }
  };
  load();
  logTimer = setInterval(() => { if (follow.checked && !document.hidden && pre.isConnected) load(); }, 2000);
  return h("section", { class: "card" },
    h("h3", {}, "Loki", h("span", { class: "hact" },
      h("label", { class: "sw", style: { fontSize: "12.5px" }, title: "Hae uudet rivit parin sekunnin välein" }, follow, "seuraa"),
      h("button", { class: "btn small quiet", type: "button", text: "Päivitä", onclick: load }),
      h("button", { class: "btn small quiet", type: "button", text: "Kopioi",
                    onclick: () => navigator.clipboard.writeText(pre.textContent).then(() => toast("Loki kopioitu"), () => toast("Kopiointi ei onnistunut")) }))),
    pre);
}

export function stopJob() {
  clearInterval(logTimer);
  logTimer = null;
  live = null;
}
