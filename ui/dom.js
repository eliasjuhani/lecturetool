// Small DOM helpers. Everything is built with createElement and textContent, never innerHTML with
// data in it: titles and errors come from recordings and models.

export const $ = (sel, root = document) => root.querySelector(sel);

/** h("div", {class: "x", onclick: f, text: "…"}, child, "text", [more]) */
export function h(tag, attrs, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") n.className = v;
    else if (k === "text") n.textContent = v;
    else if (k === "style" && typeof v === "object") Object.assign(n.style, v);
    else if (k === "dataset") Object.assign(n.dataset, v);
    else if (k.startsWith("on") && typeof v === "function") n.addEventListener(k.slice(2), v);
    else if (k === "value") n.value = v;
    else if (k === "checked") n.checked = !!v;
    else if (v === true) n.setAttribute(k, "");
    else n.setAttribute(k, v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid == null || kid === false || kid === "") continue;
    n.appendChild(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return n;
}

/** Make `container`'s children match `items`, reusing the node of every item whose signature is
    unchanged: rows that did not change keep their DOM, so a selection or a focused button survives
    the page polling. */
export function keyed(container, items, keyOf, render, sigOf) {
  const old = new Map();
  for (const n of [...container.children]) {
    if (n.dataset.key != null) old.set(n.dataset.key, n);
    else n.remove();              // a placeholder ("Ladataan…") from before the items came
  }
  let prev = null;
  for (const item of items) {
    const key = String(keyOf(item)), sig = sigOf(item);
    let node = old.get(key);
    if (node) {
      old.delete(key);
      if (node.dataset.sig !== sig) {
        const fresh = render(item);
        fresh.dataset.key = key;
        fresh.dataset.sig = sig;
        node.replaceWith(fresh);
        node = fresh;
      }
    } else {
      node = render(item);
      node.dataset.key = key;
      node.dataset.sig = sig;
    }
    const want = prev ? prev.nextSibling : container.firstChild;
    if (node !== want) container.insertBefore(node, want);
    prev = node;
  }
  old.forEach((n) => n.remove());
}

const two = (n) => String(n).padStart(2, "0");

export const fmt = {
  hhmm(iso) {
    const d = new Date(iso);
    return isNaN(d) ? "" : `${two(d.getHours())}:${two(d.getMinutes())}`;
  },
  day(iso) {
    const d = new Date(iso);
    return isNaN(d) ? "" : `${d.getDate()}.${d.getMonth() + 1}.`;
  },
  when(iso) {
    const d = new Date(iso);
    if (isNaN(d)) return "";
    const today = new Date();
    return d.toDateString() === today.toDateString() ? fmt.hhmm(iso) : `${fmt.day(iso)} ${fmt.hhmm(iso)}`;
  },
  dur(sec) {
    sec = Math.max(0, Math.round(sec));
    if (sec < 60) return `${sec} s`;
    if (sec < 3600) return `${Math.round(sec / 60)} min`;
    return `${Math.floor(sec / 3600)} h ${two(Math.round((sec % 3600) / 60))} min`;
  },
  money(x, exact = true) {
    const v = Number(x) || 0;
    return (exact ? "" : "≈") + "$" + (v >= 10 ? v.toFixed(1) : v >= 1 ? v.toFixed(2) : v.toFixed(3));
  },
  k(n) {
    const v = Number(n) || 0;
    return v >= 1000 ? `${Math.round(v / 1000)}k` : String(v);
  },
};

export function confirmIt(text) {
  return window.confirm(text);
}
