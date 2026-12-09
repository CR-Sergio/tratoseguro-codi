// Direction B, "Ilustrado": the shared pieces of the illustrated look. Bienvenida and Recorrido use them now; Inicio and
// Cuenta reuse them later. Faces are the official ones in design/assets/ (same geometry), drawn with tokens so they
// follow light and dark. `parts(h)` takes the app's DOM helper, so this file draws nothing on its own.
const SVG = "http://www.w3.org/2000/svg";

const SPRITE = `<svg xmlns="${SVG}" width="0" height="0" style="position:absolute" aria-hidden="true" focusable="false"><defs>
<symbol id="c-logo" viewBox="14 4 72 84"><path d="M35 46 V37 A15 15 0 0 1 65 37 V46" fill="none" stroke="var(--rosa)" stroke-width="9" stroke-linecap="round"/><rect x="22" y="42" width="56" height="42" rx="15" fill="var(--azul)"/><circle cx="39" cy="56" r="4" fill="var(--papel)"/><circle cx="61" cy="56" r="4" fill="var(--papel)"/><circle cx="50" cy="66" r="5.5" fill="var(--papel)"/><path d="M47 68 L45 77 H55 L53 68 Z" fill="var(--papel)"/></symbol>
<symbol id="c-esperando" viewBox="14 4 72 84"><path d="M35 40 V31 A15 15 0 0 1 65 31 V40" fill="none" stroke="var(--tinta)" stroke-width="8" stroke-linecap="round"/><rect x="22" y="44" width="56" height="40" rx="15" fill="var(--papel-hundido)" stroke="var(--tinta)" stroke-width="2.5"/><circle cx="40" cy="60" r="4" fill="var(--tinta)"/><circle cx="60" cy="60" r="4" fill="var(--tinta)"/><path d="M43 71 H57" stroke="var(--tinta)" stroke-width="4" stroke-linecap="round"/></symbol>
<symbol id="c-custodia" viewBox="14 4 72 84"><path d="M35 46 V37 A15 15 0 0 1 65 37 V46" fill="none" stroke="var(--tinta)" stroke-width="8" stroke-linecap="round"/><rect x="22" y="42" width="56" height="42" rx="15" fill="var(--azul)"/><path d="M35 60 Q40 55 45 60 M55 60 Q60 55 65 60" fill="none" stroke="var(--papel)" stroke-width="4" stroke-linecap="round"/><path d="M43 70 Q50 75 57 70" fill="none" stroke="var(--papel)" stroke-width="4" stroke-linecap="round"/></symbol>
<symbol id="c-liberado" viewBox="14 4 72 84"><path d="M35 40 V25 A15 15 0 0 1 65 25 V30" fill="none" stroke="var(--tinta)" stroke-width="8" stroke-linecap="round"/><rect x="22" y="42" width="56" height="42" rx="15" fill="var(--amarillo)" stroke="var(--sobre-color)" stroke-width="2.5"/><path d="M35 60 Q40 54 45 60 M55 60 Q60 54 65 60" fill="none" stroke="var(--sobre-color)" stroke-width="4" stroke-linecap="round"/><path d="M40 67 Q50 80 60 67 Z" fill="var(--sobre-color)"/></symbol>
<symbol id="c-reembolsado" viewBox="14 4 72 84"><path d="M35 40 V31 A15 15 0 0 1 65 31 V40" fill="none" stroke="var(--tinta)" stroke-width="8" stroke-linecap="round"/><rect x="22" y="44" width="56" height="40" rx="15" fill="var(--rosa-velo)" stroke="var(--tinta)" stroke-width="2.5"/><circle cx="40" cy="60" r="4" fill="var(--tinta)"/><circle cx="60" cy="60" r="4" fill="var(--tinta)"/><path d="M43 72 Q50 68 57 72" fill="none" stroke="var(--tinta)" stroke-width="4" stroke-linecap="round"/></symbol>
<symbol id="o-bici" viewBox="0 0 60 60"><circle cx="13" cy="40" r="10" fill="none" stroke="var(--tinta)" stroke-width="3"/><circle cx="47" cy="40" r="10" fill="none" stroke="var(--tinta)" stroke-width="3"/><path d="M13 40 L27 23 H40 L47 40 M27 23 L33 40 H13 M33 40 L40 23 M40 23 L38 15 H45 M24 19 H31" fill="none" stroke="var(--azul)" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round"/></symbol>
<symbol id="o-cel" viewBox="0 0 60 60"><rect x="17" y="4" width="26" height="52" rx="7" fill="var(--azul-velo)" stroke="var(--tinta)" stroke-width="3"/><circle cx="30" cy="27" r="4.5" fill="var(--tinta)"/><path d="M28 29 L27 38 H33 L32 29 Z" fill="var(--tinta)"/><path d="M26 10 H34" stroke="var(--tinta)" stroke-width="2.5" stroke-linecap="round"/></symbol>
<symbol id="arco" viewBox="0 0 100 100"><path d="M18 100 V50 A32 32 0 0 1 82 50 V100" fill="none" stroke="currentColor" stroke-width="22" stroke-linecap="round"/></symbol>
</defs></svg>`;

export const FACES = ["logo", "esperando", "custodia", "liberado", "reembolsado"];
const FOCUSABLE = "a[href], button:not([disabled]), input:not([disabled]), summary, [tabindex]:not([tabindex='-1'])";
const BEHIND = ["#app", "body > .barra", "#tabs", "#disclaimer"];

export function parts(h) {
  if (!document.getElementById("c-logo")) {
    const sprite = new window.DOMParser().parseFromString(SPRITE, "image/svg+xml").documentElement;
    document.body.prepend(document.importNode(sprite, true));
  }
  const use = (id, cls, label) => {
    const svg = document.createElementNS(SVG, "svg");
    if (cls) svg.setAttribute("class", cls);
    if (label) {
      svg.setAttribute("role", "img");
      svg.setAttribute("aria-label", label);
    } else svg.setAttribute("aria-hidden", "true");
    const u = document.createElementNS(SVG, "use");
    u.setAttribute("href", `#${id}`);
    svg.append(u);
    return svg;
  };
  const candado = (face, cls, label) => use(`c-${face}`, `cand ${cls ?? ""}`.trim(), label);
  const objeto = (name, cls) => use(`o-${name}`, cls);
  const sticker = (text, cls) => h("span", { class: `sticker etiqueta ${cls ?? ""}`.trim() }, text);
  // Two arches printed over each other: with the theme's blend mode the overlap reads as a second ink (risograph).
  const sobreimpresion = (cls = "") => [h("span", { class: `over over-rosa ${cls}`.trim(), "aria-hidden": "true" }, use("arco")), h("span", { class: `over over-azul ${cls}`.trim(), "aria-hidden": "true" }, use("arco"))];
  const ventana = (objectName, cls) => h("div", { class: `ventana ${cls ?? ""}`.trim(), "aria-hidden": "true" }, objeto(objectName));
  const puntos = (actual, total) =>
    h("div", { class: "puntos", role: "img", "aria-label": `Paso ${actual + 1} de ${total}` },
      Array.from({ length: total }, (_, i) => h("i", { class: i === actual ? "on" : null })));

  let hoja = null;
  const setBehind = (on) => {
    for (const sel of BEHIND) for (const el of document.querySelectorAll(sel)) el.toggleAttribute("inert", on);
  };
  // A bottom sheet as a real dialog: it takes focus, keeps Tab inside, closes on Escape, the X or the veil, and gives
  // focus back. `onClose` runs once, however it closed. `close(false)` closes quietly (a page change).
  function abrirHoja({ titleId, nodes, onClose, focus }) {
    cerrarHoja(false);
    const before = document.activeElement;
    const x = document.createElementNS(SVG, "svg");
    x.setAttribute("viewBox", "0 0 24 24");
    x.setAttribute("aria-hidden", "true");
    const stroke = document.createElementNS(SVG, "path");
    stroke.setAttribute("d", "M6 6 L18 18 M18 6 L6 18");
    x.append(stroke);
    const veil = h("div", { class: "velo" });
    const closeBtn = h("button", { class: "cerrar", type: "button", "aria-label": "Cerrar" }, x);
    const dialog = h("div", { class: "hoja", role: "dialog", "aria-modal": "true", "aria-labelledby": titleId, tabindex: "-1" }, closeBtn, nodes);
    const layer = h("div", { class: "capa" }, veil, dialog);
    const close = (notify = true) => {
      if (hoja?.layer !== layer) return;
      hoja = null;
      document.removeEventListener("keydown", onKey, true);
      layer.remove();
      setBehind(false);
      if (before?.isConnected) before.focus();
      if (notify) onClose?.();
    };
    const onKey = (e) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        close();
      } else if (e.key === "Tab") {
        const items = [...dialog.querySelectorAll(FOCUSABLE)];
        const first = items[0], last = items.at(-1);
        if (!items.length) return e.preventDefault();
        if (e.shiftKey && (document.activeElement === first || document.activeElement === dialog)) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    };
    closeBtn.addEventListener("click", () => close());
    veil.addEventListener("click", () => close());
    hoja = { layer, close };
    document.body.append(layer);
    setBehind(true);
    document.addEventListener("keydown", onKey, true);
    (focus ? dialog.querySelector(focus) : null)?.focus();
    if (!dialog.contains(document.activeElement)) dialog.focus();
    return { close, dialog };
  }
  function cerrarHoja(notify = false) {
    hoja?.close(notify);
  }
  return { candado, objeto, sticker, sobreimpresion, ventana, puntos, abrirHoja, cerrarHoja };
}
