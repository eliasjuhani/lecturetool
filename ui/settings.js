// Asetukset: a header with what has been spent, a short list of sections on the left and the chosen
// section on the right (Tekoäly & avaimet, Julkaisu & tallennus, Panopto-kansiot, Aloita alusta).
// A section repaints only when what it shows changed, and never while you are typing in it.
import { ctx, hooks } from "./store.js";
import { h, keyed, fmt, confirmIt } from "./dom.js";
import { api, act, toast } from "./api.js";

const MODELS = [
  ["DeepSeek", [["deepseek-v4-pro", "deepseek-v4-pro"], ["deepseek-flash", "deepseek-flash"]]],
  ["Claude-tilaus (ei API-maksuja)", [["claude-code-sonnet", "Claude Code · Sonnet"], ["claude-code-opus", "Claude Code · Opus"]]],
  ["Anthropic API", [["claude-sonnet-5-5", "claude-sonnet-5-5"], ["claude-opus-5-5", "claude-opus-5-5"],
                      ["claude-fable-5-2", "claude-fable-5-2"], ["claude-haiku-5-5", "claude-haiku-5-5"]]],
];
const PROVIDER_NAME = { deepseek: "DeepSeek", anthropic: "Anthropic", "claude-code": "Claude-tilaus" };
const KEY_FIELD = { deepseek: "api_key", anthropic: "anthropic_key" };
const KEY_HINT = { deepseek: "sk-…", anthropic: "sk-ant-…" };

const SECTIONS = [["ai", "Tekoäly & avaimet"], ["pub", "Julkaisu & tallennus"], ["panopto", "Panopto-kansiot"],
                  ["reset", "Aloita alusta"]];
const ui = { editKey: null, keyError: {}, savingKey: null, folders: null, foldersAt: 0, resetting: false, resetMaterials: false,
             sec: (() => { try { return localStorage.getItem("lj-setsec") || "ai"; } catch (e) { return "ai"; } })() };

function save(body) {
  return act(api("/api/settings", { method: "POST", body }), hooks.poll);
}

export async function loadFolders(force) {
  if (!force && ui.folders && Date.now() - ui.foldersAt < 5000) return;
  ui.foldersAt = Date.now();
  try { ui.folders = (await api("/api/folders")).folders || []; } catch (e) { /* the next poll tries again */ }
}

export function renderSettings(detail) {
  const s = ctx.state;
  if (!s) return;
  let page = detail.querySelector(".setpage");
  if (!page) {
    page = h("div", { class: "setpage" },
      h("div", { class: "sethead" }, h("h1", { text: "Asetukset" }), h("div", { class: "spendpill" })),
      h("div", { class: "setlayout" }, h("nav", { class: "setnav", "aria-label": "Asetusten osiot" }), h("div", { class: "setbody" })));
    detail.replaceChildren(page);
  }
  // spend, at the top of every section
  const exact = s.price_known !== false;
  const pill = page.querySelector(".spendpill");
  pill.title = s.provider === "claude-code" ? "Claude-tilaus ei maksa kutsukohtaisesti; luvut ovat API-malleilla kirjoitetuista." : "";
  pill.replaceChildren(h("span", {}, "Tässä kuussa: ", h("strong", { text: fmt.money(s.spent_month, true) })),
    h("span", { text: "·" }), h("span", {}, "Yhteensä: ", h("strong", { text: fmt.money(s.spent, true) + (exact ? "" : " ≈") })));
  // the section list
  const nav = page.querySelector(".setnav");
  const navSig = JSON.stringify([ui.sec, (ui.folders || []).length]);
  if (nav.dataset.sig !== navSig) {
    nav.dataset.sig = navSig;
    nav.replaceChildren(...SECTIONS.map(([k, label]) => h("button", {
      type: "button", class: "side-btn" + (k === ui.sec ? " active" : "") + (k === "reset" ? " danger-tab" : ""),
      "aria-current": k === ui.sec ? "page" : null,
      onclick: () => { ui.sec = k; try { localStorage.setItem("lj-setsec", k); } catch (e) { /* private window */ }
                       hooks.render(); } },
      h("span", { text: label }), k === "panopto" && ui.folders && ui.folders.length ? h("span", { class: "n", text: ui.folders.length }) : null)));
  }
  const set = s.settings;
  const all = {
    ai: { sig: [set.model, set.offpeak_only, set.api_lanes, set.fact_check, set.reading_text, set.auto_write, set.paused, s.offpeak, s.next_offpeak, s.provider, s.per_lecture, s.keys,
                s.key_tails, s.cli, ui.editKey, ui.keyError, ui.savingKey], render: () => aiSection(s) },
    pub: { sig: [s.can_publish, s.site_url, s.pages, set.autopublish, set.prune_next, s.publish, set.keep_video, diskMb(s)],
           render: () => pubSection(s) },
    panopto: { sig: [ui.folders], render: () => foldersSection() },
    reset: { sig: [ui.resetting, ui.resetMaterials], render: () => resetSection() },
  };
  const body = page.querySelector(".setbody");
  const typing = document.activeElement;
  // something being typed into is not redrawn under the cursor (a switch that was just flipped is not typing)
  const busy = typing && body.contains(typing) && /^(INPUT|SELECT|TEXTAREA)$/.test(typing.tagName)
    && typing.type !== "checkbox" ? typing : null;
  keyed(body, [ui.sec], (k) => k, (k) => all[k].render(), (k) => {
    const node = body.querySelector(`:scope > [data-key="${k}"]`);
    return busy && node && node.contains(busy) ? node.dataset.sig : JSON.stringify(all[k].sig);
  });
}

/* ---------- building blocks ---------- */
function sectionHead(title, about, danger) {
  return h("div", { class: "section-head" }, h("h2", { text: title, class: danger ? "danger" : null }), about ? h("span", { text: about }) : null);
}

function scard(...rows) {
  return h("div", { class: "scard" }, ...rows);
}

/** One setting: its name and a line on what it does on the left, its control on the right. */
function row(title, desc, ...ctrl) {
  return h("div", { class: "srow2" },
    h("div", { class: "row-meta" }, h("p", { class: "row-title", text: title }),
      desc ? h("p", { class: "row-desc" }, ...[].concat(desc)) : null),
    h("div", { class: "row-ctrl" }, ...ctrl));
}

/** An on/off switch, labelled by its row. */
function toggle(label, on, change, disabled) {
  return h("label", { class: "toggle", title: label },
    h("input", { type: "checkbox", role: "switch", checked: !!on, disabled: !!disabled, "aria-label": label,
                 onchange: (e) => change(e.target.checked) }),
    h("span", { "aria-hidden": "true" }));
}

const statusPill = (ok, text) => h("span", { class: "status-pill" + (ok ? " ok" : "") }, h("span", { class: "sdot", "aria-hidden": "true" }), text);

/* ---------- Tekoäly & avaimet ---------- */
function priceText(model, s) {
  if (model.startsWith("claude-code")) return "Claude-tilauksen kautta: ei API-maksuja, mutta käyttöraja rajoittaa, montako luentoa menee kerralla.";
  const r = s.rates && s.rates[model];
  if (!r) return "Mallia ei ole hintataulukossa: kulut arvioidaan kalleimman mukaan (≈).";
  const [pi, po] = r.peak, [oi, oo] = r.offpeak;
  const next = (s.rate_changes || {})[model];
  const later = next ? ` ${new Date(next.from).toLocaleDateString("fi-FI")} alkaen $${next.rate[0]} / $${next.rate[1]}.` : "";
  if (pi === oi && po === oo) return `$${pi} / $${po} miljoonalta tokenilta (sisään / ulos).${later}`;
  return `Halpaan aikaan $${oi} / $${oo}, ruuhkassa $${pi} / $${po} miljoonalta tokenilta.`;
}

function peakText(s) {
  const local = (utcHour) => {
    const d = new Date();
    d.setUTCHours(utcHour, 0, 0, 0);
    return d.getHours();
  };
  const w = (s.peak_windows || []).map(([a, b]) => `${local(a)}–${local(b)}`);
  return w.length ? `Ruuhka ma–pe klo ${w.join(" ja ")}.` : "";
}

/** Whether a model can be used now: its key saved, or Claude Code installed. */
function ready(model, s) {
  const p = model.startsWith("claude-code") ? "claude-code" : model.startsWith("claude") ? "anthropic" : "deepseek";
  return p === "claude-code" ? !!s.cli : !!(s.keys && s.keys[p]);
}

function aiSection(s) {
  const set = s.settings;
  const model = set.model || "deepseek-v4-pro";
  const known = MODELS.some(([, list]) => list.some(([v]) => v === model));
  const select = h("select", { "aria-label": "Malli, jolla sivut kirjoitetaan", onchange: (e) => save({ model: e.target.value }) },
    MODELS.map(([group, list]) => h("optgroup", { label: group },
      list.map(([v, label]) => h("option", { value: v, text: `${ready(v, s) ? "●" : "○"} ${label}` })))),
    known ? null : h("option", { value: model, text: model }));
  select.value = model;
  const cheap = s.provider === "deepseek";
  const seen = (s.per_lecture || {})[model];
  const lanes = h("select", { "aria-label": "Montako luentoa kirjoitetaan yhtä aikaa", onchange: (e) => save({ api_lanes: +e.target.value }) },
    [1, 2, 3, 4].map((n) => h("option", { value: String(n), text: n === 1 ? "1 luento kerrallaan" : `${n} luentoa yhtä aikaa` })));
  lanes.value = String(set.api_lanes || "3");
  const now = s.offpeak ? "Nyt on halpa aika." : `Halpa aika alkaa klo ${fmt.hhmm(s.next_offpeak)}.`;
  const cheapRow = cheap ? row("Vain halpaan aikaan", `Aja DeepSeek-jonon työt vain alennetulla hinnalla. ${now} ${peakText(s)}`,
    toggle("Kirjoita vain halpaan aikaan", set.offpeak_only === "1", (v) => save({ offpeak_only: v }))) : null;
  if (cheapRow) cheapRow.classList.add("tinted");
  return h("section", { class: "section-block" },
    sectionHead("Kirjoitus ja malli", "Miten luennot muunnetaan oppimateriaaliksi"),
    scard(
      row("Malli", [priceText(model, s), seen ? ` Luento keskimäärin ${fmt.money(seen.avg)} (${seen.n} kpl).` : "",
                    ready(model, s) ? "" : " Avain puuttuu: lisää se alta."], select),
      cheapRow,
      row("Rinnakkaisuus", "Nopeampi jono; Claude-tilauksella käyttöraja täyttyy nopeammin. Sivu kirjoitetaan aina luennon omalla kielellä.", lanes),
      row("Tarkista sivu tallenteesta", "Toinen kutsu lukee koko litteroinnin uudelleen ja merkitsee kohdat, joita luento ei tue. "
          + "Noin kolmannes luennon tokeneista; pois päältä sivu ei saa tarkistusmerkintöjä.",
        toggle("Tarkista sivu tallenteesta", set.fact_check !== "0", (v) => save({ fact_check: v }))),
      row("Kirjoita lukuteksti heti", "Tiivis Teksti-näkymä omalla kutsullaan (noin 15 % tokeneista). Pois päältä sen voi kirjoittaa "
          + "luennon valikosta kurssin sivulla silloin, kun sitä tarvitsee.",
        toggle("Kirjoita lukuteksti heti", set.reading_text === "1", (v) => save({ reading_text: v }))),
      row("Kirjoita uudet luennot heti", "Pois päältä uusi luento kuunnellaan heti, mutta kirjoitetaan vasta kun painat kurssin sivulla "
          + "Kirjoita. Silloin välissä lisätyt kalvot ja tehtävänannot ovat mukana.",
        toggle("Kirjoita uudet luennot heti", set.auto_write === "1", (v) => save({ auto_write: v }))),
      row("Pysäytä kaikki", "Mitään ei ladata, kuunnella eikä kirjoiteta ennen kuin jatkat. Kesken oleva työ jatkuu siitä mihin jäi.",
        toggle("Pysäytä kaikki", set.paused === "1", (v) => save({ paused: v })))),
    sectionHead("Tunnistautuminen ja API-avaimet", "Tallennetaan tämän koneen .env-tiedostoon"),
    scard(
      row("Claude-tilaus", s.cli ? "Claude Code käyttää kirjautumistasi suoraan ilman API-maksuja."
                                 : ["Claude Codea ei löydy. Asenna PowerShellissä: ", h("code", { text: "irm https://claude.ai/install.ps1 | iex" })],
        statusPill(s.cli, s.cli ? (s.provider === "claude-code" ? "Käytössä · löytyi" : "Löytyi") : "Ei asennettu")),
      keyRow("deepseek", s), keyRow("anthropic", s)));
}

const KEY_DESC = {
  deepseek: "Halvin vaihtoehto; halpaan aikaan vielä edullisempi.",
  anthropic: "Suora API-avain (valinnainen, jos käytät Claude-tilausta).",
};

function keyRow(p, s) {
  const has = s.keys && s.keys[p];
  const used = s.provider === p;
  const name = p === "anthropic" ? "Anthropic API" : PROVIDER_NAME[p];
  const err = ui.keyError[p] ? h("span", { class: "flag", text: ui.keyError[p] }) : null;
  const desc = has ? ["Tallennettu avain päättyy merkkeihin ", h("code", { text: "…" + ((s.key_tails || {})[p] || "") })]
                   : KEY_DESC[p];
  if (ui.editKey !== p)
    return row(name, err ? [err] : desc,
      statusPill(has, has ? (used ? "Tallennettu · käytössä" : "Tallennettu") : used ? "Puuttuu" : "Ei tallennettu"),
      h("button", { class: "btn" + (used && !has ? " primary" : ""), type: "button", text: has ? "Vaihda" : "+ Lisää avain",
                    onclick: () => { ui.editKey = p; ui.keyError[p] = ""; hooks.render(); } }));
  const saving = ui.savingKey === p;
  const saveBtn = h("button", { class: "btn primary", type: "button", disabled: true, text: saving ? "Tarkistetaan…" : "Tallenna",
                                onclick: () => saveKey() });
  const input = h("input", { class: "text-inp", type: "password", autocomplete: "off", "aria-label": `${PROVIDER_NAME[p]}-avain`,
                             placeholder: KEY_HINT[p] || "sk-…", style: { width: "200px" },
                             oninput: () => { saveBtn.disabled = saving || !input.value.trim(); },
                             onkeydown: (e) => { if (e.key === "Enter") saveKey(); if (e.key === "Escape") cancel(); } });
  const saveKey = async () => {
    const v = input.value.trim();
    if (!v || ui.savingKey) return;
    ui.savingKey = p;
    hooks.render();
    let r;
    try { r = await api("/api/settings", { method: "POST", body: { [KEY_FIELD[p]]: v } }); }
    catch (e) { r = { ok: false, error: "Tallennus epäonnistui: " + e.message }; }
    ui.savingKey = null;
    if (r.ok === false) ui.keyError[p] = r.error || "avainta ei hyväksytty";
    else { ui.keyError[p] = ""; ui.editKey = null; toast(`${PROVIDER_NAME[p]}-avain tallennettu`); }
    if (document.activeElement === input) input.blur();
    hooks.render();
    hooks.poll();
  };
  const cancel = () => { ui.editKey = null; ui.keyError[p] = ""; input.blur(); hooks.render(); };
  setTimeout(() => { if (input.isConnected) input.focus(); }, 0);
  return row(name, err ? [err] : has ? "Uusi avain korvaa vanhan, kun se on tarkistettu." : desc,
    input, saveBtn, h("button", { class: "btn ghost", type: "button", text: "Peru", onclick: cancel }));
}

/* ---------- Pilvi: the AI writing in GitHub Actions, while this computer is off ---------- */
function diskMb(s) {
  return s.jobs.reduce((a, j) => a + (j.status === "done" ? j.media_mb || 0 : 0), 0);
}

function pubSection(s) {
  const p = s.publish || {};
  const set = s.settings;
  const mb = diskMb(s);
  const last = p.running ? (p.test ? "Yhdistetään…" : "Julkaistaan…")
    : p.at ? [h("span", { class: p.ok ? "ok" : "flag", text: p.message || (p.ok ? "valmis" : "epäonnistui") }),
              ` · ${fmt.when(p.at)}${p.test ? " · yhteystesti" : ""}`]
    : "Ei vielä julkaistu tältä koneelta";
  const site = !s.can_publish
    ? row("Julkaisusivusto", ["Lisää .env-tiedostoon ", h("code", { text: "SITE_HOST" }), ", ", h("code", { text: "SITE_USER" }), ", ",
                              h("code", { text: "SITE_PASS" }), " ja ", h("code", { text: "SITE_PATH" }), " (ohjeet README:ssä)."],
        statusPill(false, "Ei asetettu"))
    : row("Julkaisusivusto", [s.site_url ? h("a", { class: "ext-link", href: s.site_url, target: "_blank", rel: "noopener",
                                                    text: s.site_url.replace(/^https?:\/\//, "") + " ↗" }) : "",
                              h("span", { class: "dim" }, " · ", ...[].concat(last)),
                              ...(p.lines || []).filter((l) => l !== p.message).slice(-2).map((l) => h("span", { class: "mono block", text: l }))],
        h("button", { class: "btn", type: "button", disabled: !!p.running, text: "Testaa",
                      title: "Yhdistä palvelimelle ja listaa kansio lähettämättä mitään",
                      onclick: () => act(api("/api/publish?test=true", { method: "POST" }), hooks.poll) }),
        h("button", { class: "btn primary", type: "button", disabled: !!p.running, text: `Julkaise (${s.pages} sivua)`,
                      onclick: () => act(api("/api/publish", { method: "POST" }), hooks.poll) }));
  return h("section", { class: "section-block" },
    sectionHead("Julkaisu ja tallennus", "Valmiiden oppimateriaalien vienti ja levytila"),
    scard(
      row("Julkaise automaattisesti", "Vie uudet sivut sivustolle heti, kun luento valmistuu jonosta.",
        toggle("Julkaise automaattisesti", set.autopublish === "1", (v) => save({ autopublish: v }), !s.can_publish)),
      site,
      set.prune_next === "1" ? row("Vanhat sivut", "Aloitit alusta: seuraava julkaisu poistaa sivustolta myös vanhat luennot.",
        statusPill(false, "Poistuvat")) : null,
      row("Säilytä lähdevideot levyllä", ["Jätä video ja ääni levylle, kun luento on valmis. ", h("strong", { text: "Levyllä nyt: " }),
          mb ? `${mb >= 1024 ? (mb / 1024).toFixed(1) + " GB" : mb + " MB"} videota valmiista luennoista.` : "Ei videoita valmiista luennoista."],
        mb ? h("button", { class: "btn ghost", type: "button", text: "Poista videot",
                           onclick: () => confirmIt(`Poistetaanko valmiiden luentojen videot (${mb} MB)? Litteroinnit ja sivut säilyvät.`)
                             && act(api("/api/sweep-all", { method: "POST" }), hooks.poll) }) : null,
        toggle("Säilytä video ja ääni", set.keep_video === "1", (v) => save({ keep_video: v })))));
}

/* ---------- Panopto-kansiot ---------- */
function foldersSection() {
  const rows = ui.folders;
  return h("section", { class: "section-block" },
    sectionHead("Panopto-kansiot", "Kansion luennot kirjataan automaattisesti valitulle kurssille"),
    scard(rows == null ? h("p", { class: "row-desc pad", text: "Ladataan…" })
      : !rows.length ? h("p", { class: "row-desc pad", text: "Kansioita ei ole vielä: ne kirjautuvat, kun luentoja litteroidaan." })
      : h("div", {}, ...rows.map(folderRow))));
}

function folderRow(f) {
  const input = h("input", { class: "text-inp", list: "coursekeys", value: f.course, maxlength: 32, placeholder: "ei kurssia",
                             "aria-label": `Kurssi kansiolle ${f.name}`, autocomplete: "off" });
  const commit = () => {
    const v = input.value.trim().toUpperCase();
    if (v === f.course) return;
    act(api("/api/folders", { method: "POST", body: { folder: f.name, course: v } }), async () => { await loadFolders(true); hooks.render(); });
  };
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") input.blur(); });
  input.addEventListener("change", commit);
  return h("div", { class: "folder-row" },
    h("div", { class: "folder-name", text: f.name }),
    h("div", { class: "course-box" },
      h("div", { class: "course-inp-wrap" + (f.auto ? " auto" : "") }, input,
        f.auto ? h("span", { class: "auto-tag", title: "Tunnistettu kansion nimestä", text: "auto" }) : null),
      h("button", { class: "btn ghost", type: "button", text: "Unohda", title: "Seuraavan luennon kurssi kysytään taas",
        onclick: () => confirmIt(`Unohdetaanko kansion "${f.name}" kurssi? Seuraavan sieltä tulevan luennon kurssi kysytään taas.`)
          && act(api("/api/folders", { method: "POST", body: { folder: f.name, remove: true } }), async () => { await loadFolders(true); hooks.render(); }) })));
}

/* ---------- Aloita alusta ---------- */
function resetSection() {
  return h("section", { class: "section-block" },
    sectionHead("Aloita alusta", "Varovasti — poistaa käsitellyt luennot ja sivut", true),
    h("div", { class: "scard danger" },
      row("Poista kaikki luennot",
        "Poistaa jonon työt, videot, litteroinnit ja kirjoitetut sivut. Asetukset, avaimet, kurssit ja kulut säilyvät.",
        h("button", { class: "btn danger", type: "button", disabled: ui.resetting,
                      text: ui.resetting ? "Poistetaan…" : "Poista kaikki…", onclick: resetModal }))));
}

/** The confirmation, with the choice to drop the PDFs too inside it. */
function resetModal() {
  const pdfs = h("input", { type: "checkbox", checked: !!ui.resetMaterials });
  const close = () => back.remove();
  const go = async () => {
    ui.resetMaterials = pdfs.checked;
    close();
    ui.resetting = true;
    hooks.render();
    let r;
    try { r = await api("/api/reset", { method: "POST", body: { confirm: "POISTA", materials: !!ui.resetMaterials } }); }
    catch (e) { r = { ok: false, message: "Poisto epäonnistui: " + e.message }; }
    ui.resetting = false;
    toast(r.message || (r.ok ? "Poistettu" : "Poisto epäonnistui"));
    hooks.render();
    hooks.poll();
  };
  const back = h("div", { class: "modal-backdrop", onclick: (e) => { if (e.target === back) close(); } },
    h("div", { class: "modal", role: "dialog", "aria-modal": "true", "aria-labelledby": "resetTitle" },
      h("h3", { id: "resetTitle", text: "Poistetaanko kaikki luennot?" }),
      h("p", { text: "Jonon työt, ladatut videot, litteroinnit ja kirjoitetut oppimateriaalisivut poistetaan. "
                    + "Seuraava julkaisu poistaa vanhat sivut myös sivustolta. Tätä ei voi perua." }),
      h("label", { class: "modal-check" }, pdfs,
        h("div", {}, h("div", { class: "mc-title", text: "Poista myös ladatut kalvot ja tentit (PDF)" }),
          h("div", { class: "mc-desc", text: "Muuten PDF-tiedostot jäävät talteen, ja niiden luennot ehdotetaan uudelleen." }))),
      h("div", { class: "modal-actions" },
        h("button", { class: "btn", type: "button", text: "Peruuta", onclick: close }),
        h("button", { class: "btn danger", type: "button", text: "Poista valitut", onclick: go }))));
  back.addEventListener("keydown", (e) => { if (e.key === "Escape") close(); });
  document.body.appendChild(back);
  back.querySelector(".modal-actions .btn").focus();
}
