// What every view needs to know about a job: what to call its status, where its page is, and the one
// thing it's waiting for you to do.
import { hooks } from "./store.js";
import { fmt } from "./dom.js";
import { api, act } from "./api.js";

export const CHIP = {
  queued: "jonossa", downloading: "ladataan", downloaded: "odottaa kuuntelua", transcribing: "kuunnellaan",
  transcribed: "odottaa kirjoitusta", waiting: "odottaa halpaa aikaa", writing: "kirjoitetaan", done: "valmis",
  error: "virhe", duplicate: "sama luento kahdesti", needs_course: "mikä kurssi?", new_course: "uusi kurssi",
};
export const KIND = { exam: "kertaus", papers: "lukuteksti", translate: "käännös", doc: "teksti", rebuild: "kurssitieto" };
export const RUNNING = ["downloading", "transcribing", "writing"];

export const retryLater = (j) => j.status === "transcribed" && j.retry_at && new Date(j.retry_at) > new Date();
export const waitsForCheap = (s) => s.settings.offpeak_only === "1" && s.provider === "deepseek" && !s.offpeak;

export function chipOf(j) {
  if (retryLater(j)) return { cls: "retry", text: `yrittää klo ${fmt.hhmm(j.retry_at)}` };
  if (j.status === "transcribed" && j.write_ok) return { cls: "queued", text: "kirjoitusjonossa" };
  return { cls: j.status, text: CHIP[j.status] || j.status };
}

export const pageUrl = (page, read) => `/lectures/${encodeURIComponent(page)}${read ? "#read" : ""}`;

/** The one thing a job offers: what it's waiting for you to do, or where to open it. */
export function primaryAction(j, s) {
  if (j.status === "needs_course") return { label: "Valitse kurssi", run: () => hooks.select(j.id, "course") };
  if (j.status === "duplicate") return { label: "Kirjoita silti", run: () => post(`/api/jobs/${j.id}/keep`) };
  if (j.can_cancel && j.status !== "done") return { label: "Peru", title: "Peru uudelleenkirjoitus ja palauta valmis sivu",
                                                    run: () => post(`/api/jobs/${j.id}/cancel`) };
  if (j.status === "error") return { label: "Yritä uudelleen", run: () => post(`/api/jobs/${j.id}/retry`) };
  if (j.status === "transcribed" && !j.write_ok)
    return { label: "Kirjoita", run: () => post(`/api/jobs/${j.id}/now`) };
  if (!j.write_now && (j.status === "waiting" || retryLater(j) || (j.status === "transcribed" && waitsForCheap(s))))
    return { label: "Kirjoita nyt", title: "Älä odota halvempaa aikaa (ruuhkahinta)", run: () => post(`/api/jobs/${j.id}/now`) };
  if (j.status === "done" && j.page) return { label: "Avaa", href: pageUrl(j.page) };
  return null;
}

export function post(path, body) {
  return act(api(path, { method: "POST", body }), hooks.poll);
}
