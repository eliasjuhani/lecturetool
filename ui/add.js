// "Lisää luentoja": paste Panopto links, optionally say which course they are, and they start
// downloading. Writing waits until you press Kirjoita on the course page.
import { ctx, hooks } from "./store.js";
import { h } from "./dom.js";
import { api, act } from "./api.js";
import { modal, courseName } from "./course.js";

const ID = /id=([0-9a-f-]{36})/i;

export function openAdd() {
  const courses = ((ctx.courseList || {}).courses || []).filter((c) => c.key !== "Muut");
  const open = (ctx.route || {}).key;
  const links = h("textarea", { rows: 6, "aria-label": "Panopto-linkit", style: { fontFamily: "var(--mono)", fontSize: "13px" },
                                placeholder: "https://…panopto…/Panopto/Pages/Viewer.aspx?id=…" });
  const pick = h("select", { "aria-label": "Kurssi" },
    h("option", { value: "", text: "Tunnista Panopto-kansiosta" }),
    courses.map((c) => h("option", { value: c.key, text: c.name ? `${courseName(c.key, c.name)} (${c.key})` : c.key })));
  if (open && courses.some((c) => c.key === open)) pick.value = open;
  const summary = h("p", { class: "muted" });
  const send = h("button", { class: "btn primary", type: "button", text: "Lisää", disabled: true });

  const known = new Set((ctx.state.jobs || []).map((j) => ((ID.exec(j.url || "") || [])[1] || "").toLowerCase()).filter(Boolean));
  const count = () => {
    const ids = [...new Set((links.value.match(new RegExp(ID.source, "gi")) || []).map((m) => ID.exec(m)[1].toLowerCase()))];
    const fresh = ids.filter((x) => !known.has(x));
    const old = ids.length - fresh.length;
    send.disabled = !fresh.length;
    send.textContent = fresh.length > 1 ? `Lisää ${fresh.length} luentoa` : "Lisää luento";
    summary.textContent = !ids.length ? "Liitä yksi tai monta linkkiä, kukin omalle rivilleen."
      : `${fresh.length === 1 ? "Yksi uusi luento" : `${fresh.length} uutta luentoa`}${old ? `, ${old} on jo lisätty ja ohitetaan` : ""}. `
        + "Ne ladataan ja kuunnellaan heti, mutta sivut kirjoitetaan vasta kun painat kurssin sivulla Kirjoita.";
  };
  links.addEventListener("input", count);
  count();
  const close = modal("Lisää luentoja", [
    h("label", { style: { fontWeight: 600 }, text: "Panopto-linkit" }), links,
    h("div", { class: "formrow" }, h("label", { style: { fontWeight: 600 }, text: "Kurssi" }), pick,
      h("span", { class: "hint", text: "Kansion mukaan tunnistettu kurssi muistetaan, joten tätä tarvitaan harvoin." })),
    summary,
  ], (closeIt) => [h("span"), h("div", { class: "formrow" },
    h("button", { class: "btn", type: "button", text: "Peru", onclick: closeIt }), send)]);
  send.addEventListener("click", async () => {
    send.disabled = true;
    const r = await act(api("/api/jobs", { method: "POST", body: { urls: links.value, course: pick.value || null } }), hooks.poll);
    if (r && r.added) {
      close();
      if (pick.value) location.hash = `#/k/${encodeURIComponent(pick.value)}`;
    } else send.disabled = false;
  });
}
