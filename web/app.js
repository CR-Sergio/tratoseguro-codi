// TratoSeguro web app. One screen per (deal state, your role), picked from the SCREENS table, so a new
// state is one new row, not another branch scattered across the file. No build step: plain ES modules.
import { parts } from "./ilustrado.js";
import { api, sessions, account, passkeys, passkeysSupported, claimLocalDeals, getConfig, ApiError, parseAmount, formatMxn, isDealId, isInvite, whenSessionEnds } from "./api.js";

const app = document.getElementById("app");
const B = parts(h);
const POLL_MS = 3000;
let installPrompt = null; // the browser's deferred "install app" offer, if any
let maxAmount = null; // the API's own limit: config.json at first, corrected by an AMOUNT_OVER_LIMIT answer; never a literal here

// ---------- tiny DOM helper ----------
function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props ?? {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k === "class") el.className = v;
    else if (k === "style") el.style.cssText = v;
    else if (k === "html") throw new Error("no innerHTML");
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false) el.append(kid);
  return el;
}
const img = (name, alt, cls) => h("img", { src: `assets/${name}.svg`, alt, class: cls });

function toast(text) {
  const t = document.getElementById("toast");
  t.textContent = text;
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.hidden = true), 4500);
}

// ---------- how each status looks: badge class, badge text, lock face ----------
const LOOK = {
  CREATED: ["e-esperando", "Esperando firmas", "esperando"],
  PROPOSED: ["e-esperando", "Esperando firmas", "esperando"],
  SIGNED: ["e-esperando", "Esperando pago", "esperando"],
  FUNDED: ["e-custodia", "En custodia", "custodia"],
  RELEASING: ["e-liberado", "Liberado", "liberado"],
  RELEASED: ["e-liberado", "Liberado", "liberado"],
  REFUNDING: ["e-reembolso", "Reembolsado", "reembolsado"],
  REFUNDED: ["e-reembolso", "Reembolsado", "reembolsado"],
  EXPIRED: ["e-reembolso", "Expirado", "reembolsado"],
  CANCELLED: ["e-reembolso", "Cancelado", "reembolsado"],
  DISPUTED: ["e-disputa", "En disputa", "disputa"],
};
const look = (status) => LOOK[status] ?? LOOK.PROPOSED;
const badge = (status) => {
  const [cls, text] = look(status);
  return h("span", { class: `insignia ${cls}` }, h("i", { "aria-hidden": "true" }), text);
};
// The padlock face for a status, drawn from the shared sprite. Decoration only: the state is always written in words.
const FACE_OF = { disputa: "esperando" };
const faceName = (status) => FACE_OF[look(status)[2]] ?? look(status)[2];
const cara = (status, cls) => h("span", { class: `cara ${cls ?? ""}`.trim(), "data-cara": faceName(status), "aria-hidden": "true" }, B.candado(faceName(status)));
const face = (status, cls = "candado") => img(look(status)[2], `Candado: ${look(status)[1].toLowerCase()}`, cls);
const OTHER = { BUYER: "quien vende", SELLER: "quien compra" };
const roleChip = (role) =>
  role === "BUYER"
    ? h("span", { class: "chip chip-comprador" }, "Tú compras")
    : h("span", { class: "chip chip-vendedor" }, "Tú vendes");

// ---------- countdowns: any element with data-deadline is refreshed every second ----------
function left(ms) {
  if (ms <= 0) return "ya venció";
  const s = Math.floor(ms / 1000), d = Math.floor(s / 86400), hh = Math.floor((s % 86400) / 3600), mm = Math.floor((s % 3600) / 60);
  if (d > 0) return `${d} d ${hh} h`;
  if (hh > 0) return `${hh} h ${mm} min`;
  return `${mm}:${String(s % 60).padStart(2, "0")} min`;
}
const countdown = (deadline) => h("b", { "data-deadline": deadline }, left(deadline - Date.now()));
setInterval(() => {
  for (const el of document.querySelectorAll("[data-deadline]")) el.textContent = left(Number(el.dataset.deadline) - Date.now());
}, 1000);

// ---------- QR drawn in brand ink from the vendored encoder (web/vendor/qrcode.js) ----------
function qrSvg(text, label) {
  const q = window.qrcode(0, "M");
  q.addData(text);
  q.make();
  const n = q.getModuleCount(), NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", `-2 -2 ${n + 4} ${n + 4}`);
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", label);
  svg.setAttribute("shape-rendering", "crispEdges");
  let d = "";
  for (let r = 0; r < n; r++) for (let c = 0; c < n; c++) if (q.isDark(r, c)) d += `M${c},${r}h1v1h-1z`;
  const bg = document.createElementNS(NS, "rect");
  Object.entries({ x: -2, y: -2, width: n + 4, height: n + 4, fill: "#F6F0E6" }).forEach(([k, v]) => bg.setAttribute(k, v));
  const path = document.createElementNS(NS, "path");
  path.setAttribute("d", d);
  path.setAttribute("fill", "#1E2350");
  svg.append(bg, path);
  return svg;
}

// ---------- the deal screen controller: one live deal, polled while visible ----------
let live = null; // { dealId, token, role, view, ui, timer, cleanup: [] }

function stopLive() {
  if (!live) return;
  clearInterval(live.timer);
  live.cleanup.forEach((f) => f());
  live = null;
}

async function act(button, fn) {
  if (button?.disabled) return; // a second tap while the first is still on its way
  if (button) button.disabled = true;
  try {
    await fn();
  } catch (e) {
    toast(e instanceof ApiError ? explain(e) : "Algo falló. Inténtalo de nuevo.");
  } finally {
    if (button) button.disabled = false;
  }
  if (live) await refresh(true);
}

const MESSAGES = {
  NETWORK: null, // the client already words this one in Spanish
  PASSKEY_CANCELLED: null,
  // account access (B-3): the server already words these in Spanish, with the next step
  LAST_ACCESS: null,
  LINK_INVALID: null,
  PROOF_REQUIRED: null,
  PROOF_INVALID: null,
  RETRY: null,
  TOO_MANY_PASSKEYS: null,
  EMAIL_NOT_FOUND: null,
  PASSKEY_NOT_FOUND: null,
  LEGAL_NAME_INVALID: null,
  PHONE_INVALID: null,
  CONSENT: null,
  NAME: null,
  CLABE_INVALID: null,
  PAYOUT_NOT_FOUND: null,
  PRIVACY_VERSION_STALE: null,
  BAD_LINK: "Ese enlace no es válido. Pide que te lo manden otra vez.",
  BAD_HANDOVER_PASS: "Ese QR no es el de este trato. Pide que lo muestren de nuevo.",
  NO_HANDOVER_PASS: "Todavía no hay pase. Quien compra lo genera al revisar el artículo.",
  WRONG_ACTOR: "Esta acción le toca a la otra persona del trato.",
  CANCELLED: "Este trato se canceló. Nadie paga nada por él.",
  INVITE_USED: "Esta invitación ya se usó. No pagues nada; pide un trato nuevo.",
  OWN_DEAL: "Este trato es tuyo: la invitación es para quien compra.",
  AMOUNT_OVER_LIMIT: "El precio pasa el límite por trato.",
  CATEGORY_INVALID: "Ese tipo de venta no existe. Vuelve a elegir qué vendes.",
  FIELDS_INVALID: "Revisa los datos del formulario e inténtalo otra vez.",
  TITLE_INVALID: "Escribe qué vendes con letras y números, sin enlaces, correos ni símbolos especiales.",
  NAME_INVALID: "Escribe tu nombre completo, solo con letras: de 2 a 80 caracteres.",
  AMOUNT_INVALID: "El precio tiene que ser mayor a cero, por ejemplo 4300 o 0.01.",
  NOT_ACCEPTED_IN_STATE: "Eso ya no se puede hacer en este paso del trato.",
  TERMS_CHANGED: "El trato cambió. Vuelve a leerlo antes de firmar.",
  UNKNOWN_CHARGE: "No reconocemos ese cobro. No pagues nada que no veas aquí.",
  ALREADY_LINKED: "Esta parte del trato ya pertenece a otra cuenta.",
  BAD_TOKEN: "Este teléfono no tiene acceso a ese trato.",
  CHALLENGE_INVALID: "Se venció el intento. Inténtalo otra vez.",
  CODE_INVALID: "Ese código no es correcto o ya venció. Revisa tu correo e inténtalo otra vez.",
  CREDENTIAL_EXISTS: "Esta huella ya está registrada en una cuenta.",
  DEAL_NOT_FOUND: "No encontramos ese trato. Revisa el enlace.",
  EMAIL_EXISTS: "Ya hay una cuenta con ese correo. Toca “Iniciar sesión”.",
  EMAIL_INVALID: "Revisa tu correo: no parece válido.",
  LOGIN_FAILED: "Correo o contraseña incorrectos.",
  MONEY_HELD: "Este trato tiene dinero guardado, así que no se puede quitar.",
  PASSKEY_REJECTED: "No pudimos verificar la huella. Inténtalo otra vez.",
  PASSWORD_INVALID: "La contraseña no cumple lo pedido. Usa una más larga.",
  PHOTO_INVALID: "Esa foto no sirve. Usa una foto JPEG.",
  PHOTO_TOO_BIG: "La foto pesa demasiado. Prueba con otra.",
  PHOTO_UNKNOWN: "Una foto no se alcanzó a subir. Súbela otra vez.",
  RATE_LIMITED: "Demasiados intentos. Espera un momento e inténtalo otra vez.",
  SESSION_INVALID: "Tu sesión terminó. Entra otra vez.",
};
function explain(e) {
  if (e.code === "AMOUNT_OVER_LIMIT" && e.maxAmount) return `El precio pasa el límite de ${formatMxn(e.maxAmount)} por trato.`;
  if (e.code in MESSAGES && MESSAGES[e.code] === null) return e.message;
  return MESSAGES[e.code] ?? (e.status === 409 ? "El trato cambió mientras tanto. Ya lo actualizamos." : "Algo falló. Inténtalo de nuevo.");
}

async function refresh(force = false) {
  const mine = live;
  if (!mine) return;
  const prev = mine.view;
  let view;
  try {
    view = await api.get(mine.dealId, mine.token);
  } catch (e) {
    if (live !== mine) return; // the person already left this deal
    if (!prev) return renderError(e);
    return;
  }
  if (live !== mine) return;
  mine.view = view;
  if (view.you) mine.role = view.you;
  const changed = !prev || prev.version !== view.version || prev.status !== view.status;
  if (prev && prev.status !== view.status) document.getElementById("toast").hidden = true; // a new screen
  if (mine.ui.pass) {
    // The pass on screen was issued at one version of the deal. Another tab issuing a new one moves
    // the version on and kills this QR: drop it and say so instead of showing a code that cannot work.
    if (mine.ui.passVersion === undefined) mine.ui.passVersion = view.version;
    else if (view.version !== mine.ui.passVersion) {
      mine.ui.pass = null;
      mine.ui.passVersion = undefined;
      // Only a new pass moves the version while the deal stays at the same step. A handover or a
      // dispute moves the deal on, and its new screen says what happened.
      if (prev && prev.status === view.status) toast("Ese QR ya no sirve: se generó uno nuevo en otro lugar. Muestra tu pase otra vez.");
    }
  }
  if (changed || force) renderDeal();
}

function renderDeal() {
  if (!live?.view) return; // the person left, or the deal has not loaded yet
  const { view, role } = live;
  live.cleanup.forEach((f) => f());
  live.cleanup = [];
  const screen = role && live.ui.receipt && view.receipt ? receipt : role ? pick(view, role) : outsider;
  const el = screen({ ...live });
  const offer = role === "BUYER" && !(live.ui.receipt && view.receipt) && !account.signedIn() && !sessions.get(live.dealId)?.noOffer ? saveOffer(live.dealId) : null;
  if (offer) el.append(offer);
  app.replaceChildren(el);
}

// The table: deal state -> screen, or role -> screen when buyer and seller see different things.
const SCREENS = {
  Draft: contract,
  Proposed: contract,
  PartiallySigned: contract,
  AwaitingFunds: { BUYER: pay, SELLER: waitForPayment },
  FundedInPerson: { BUYER: handover, SELLER: scan },
  Disputed: disputed,
  Settling: settled,
  Closed: settled,
  Expired: expired,
  Cancelled: cancelled,
};
function pick(view, role) {
  const s = SCREENS[view.state];
  return typeof s === "function" ? s : (s?.[role] ?? outsider);
}

const head = (view, role) =>
  h("div", { class: "pila" },
    h("div", { class: "fila", style: "justify-content:space-between" },
      h("span", { class: "mono suave" }, `Nº ${view.dealId.slice(0, 8).toUpperCase()}`), badge(view.status)),
    h("div", { class: "fila", style: "align-items:flex-end;justify-content:space-between;flex-wrap:nowrap" },
      h("div", { class: "pila", style: "gap:4px;min-width:0" },
        h("h2", {}, view.title),
        h("div", { class: "monto" }, formatMxn(view.amount)),
        role ? h("div", { class: "fila", style: "margin-top:6px" }, roleChip(role)) : null),
      h("div", { class: `arco-foto grande ${role === "SELLER" ? "azul-b" : ""}`.trim(), "data-cara": faceName(view.status), "aria-hidden": "true" }, B.candado(faceName(view.status)))),
    gallery(view.photos));

// ---------- photos ----------
const MAX_PHOTOS = 6;
function gallery(photos) {
  if (!photos?.length) return null;
  const shown = (p) => {
    const big = h("div", { class: "foto-grande", role: "dialog", "aria-label": "Foto del artículo", onClick: () => big.remove() },
      h("img", { src: p.url, alt: "Foto del artículo, toca para cerrar" }));
    document.body.append(big);
  };
  return h("div", { class: "fotos", "aria-label": "Fotos del artículo" },
    photos.map((p, i) => h("button", { type: "button", class: "foto", "aria-label": `Ver foto ${i + 1} de ${photos.length}`, onClick: () => shown(p) },
      h("img", { src: p.url, alt: `Foto ${i + 1} del artículo`, loading: "lazy" }))));
}

// The browser re-encodes every photo: longest side 1600 px, JPEG 0.82. That also drops EXIF (GPS, phone model).
async function shrink(file) {
  const bmp = await window.createImageBitmap(file);
  const k = Math.min(1, 1600 / Math.max(bmp.width, bmp.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(bmp.width * k));
  canvas.height = Math.max(1, Math.round(bmp.height * k));
  canvas.getContext("2d").drawImage(bmp, 0, 0, canvas.width, canvas.height);
  bmp.close?.();
  const blob = await new Promise((ok) => canvas.toBlob(ok, "image/jpeg", 0.82));
  if (!blob) throw new Error("no JPEG");
  const bytes = new Uint8Array(await blob.arrayBuffer());
  let bin = "";
  for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return { data: window.btoa(bin), preview: window.URL.createObjectURL(blob) };
}

// "Agrega fotos": thumbnails upload as soon as they are picked; `picked` keeps their sha256 in order.
function photoPicker({ max = MAX_PHOTOS, help = "Toma fotos del artículo, su número de serie y sus detalles. Sin datos personales." } = {}) {
  const picked = []; // { id, sha256 | null, preview, failed }
  const input = h("input", { type: "file", accept: "image/*", capture: "environment", multiple: true, hidden: true, id: "fotos" });
  const row = h("div", { class: "fotos" });
  const add = h("button", { type: "button", class: "foto foto-nueva", onClick: () => input.click() }, "+ Agrega fotos");
  const draw = () => {
    row.replaceChildren(...picked.map((p) =>
      h("div", { class: `foto${p.sha256 ? "" : " subiendo"}`, "data-estado": p.failed ? "error" : p.sha256 ? "listo" : "subiendo" },
        h("img", { src: p.preview, alt: "Foto elegida" }),
        h("button", { type: "button", class: "quitar", "aria-label": "Quitar foto", onClick: () => { picked.splice(picked.indexOf(p), 1); draw(); } }, "×"))),
      ...(picked.length < max ? [add] : []));
  };
  input.addEventListener("change", async () => {
    const files = [...input.files].slice(0, max - picked.length);
    input.value = "";
    for (const file of files) {
      const p = { sha256: null, preview: "", failed: false, data: "" };
      picked.push(p);
      try {
        const { data, preview } = await shrink(file);
        p.preview = preview;
        p.data = data;
        draw();
        p.sha256 = (await api.uploadPhoto(data)).sha256;
      } catch (e) {
        picked.splice(picked.indexOf(p), 1);
        toast(e instanceof ApiError ? explain(e) : "No pudimos usar esa foto. Prueba con otra.");
      }
      draw();
    }
  });
  draw();
  const el = h("div", { class: "campo pila" }, h("span", { class: "lbl" }, "Fotos (opcional)"), row, input,
    h("p", { class: "ayuda" }, help));
  const reupload = async () => {
    const shas = [];
    for (const p of picked) shas.push((await api.uploadPhoto(p.data)).sha256);
    return shas;
  };
  return { el, ready: () => picked.every((p) => p.sha256), shas: () => picked.map((p) => p.sha256), reupload };
}

// ---------- screens ----------
// The contract text comes from the API (view.contract): what the parties read is what the terms hash sealed.
const clauseList = (c) => h("ol", { class: "clausulas" }, c.clauses.map((text) => h("li", {}, h("span", {}, text))));
const contractTitle = (c) => (c.sealed ? `Contrato de ${c.label}, versión ${c.version}` : c.label);
const AGREED = "Leí el trato y estoy de acuerdo";

function copyButton(text, label) {
  return h("button", { type: "button", class: "btn btn-ancho sin-imprimir", onClick: async () => {
    try {
      await navigator.clipboard.writeText(text);
      toast("Huella copiada.");
    } catch {
      toast("No pudimos copiarla. Mantén presionada la huella para seleccionarla.");
    }
  } }, label);
}
const MONTHS = ["ene.", "feb.", "mar.", "abr.", "may.", "jun.", "jul.", "ago.", "sep.", "oct.", "nov.", "dic."];
function counterpartBlock(view) {
  const c = view.counterpart;
  if (!c) return null;
  let line;
  if (!c.account) line = "Entró solo con el enlace, sin cuenta: no tiene historial con nosotros.";
  else {
    const at = new Date(c.since);
    const deals = c.released === 0 ? "Todavía no cierra tratos" : `${c.released} ${c.released === 1 ? "trato cerrado" : "tratos cerrados"} sin disputa`;
    line = `${deals} · con cuenta desde ${MONTHS[at.getUTCMonth()]} ${at.getUTCFullYear()}`;
  }
  return h("div", { class: "pila", id: "otra-parte", style: "gap:var(--esp-1)" },
    h("p", { class: "chico" }, h("b", {}, "La otra parte: "), line),
    h("p", { class: "chico suave" }, "Esto no comprueba su identidad."));
}

function contract({ view, role, dealId, token }) {
  const session = sessions.get(dealId);
  const mine = (view.signedBy ?? []).includes(role);
  const c = view.contract;
  const sig = (party, label, cls) =>
    h("div", { class: `firma ${cls}` },
      h("div", { class: "chico" }, label),
      h("b", {}, (view.signedBy ?? []).includes(party) ? "Firmó ✓" : "Falta firmar"));
  const agree = h("input", { type: "checkbox", id: "acepto" });
  const name = h("input", { id: "firma-nombre", autocomplete: "name", maxlength: "80", "aria-describedby": "firma-ayuda firma-error" });
  const problem = h("p", { class: "error", id: "firma-error", role: "alert" });
  const signBtn = h("button", { class: "btn btn-principal btn-ancho" }, "Firmar trato");
  signBtn.addEventListener("click", () => {
    const typed = name.value.trim().replace(/\s+/g, " ");
    problem.textContent = "";
    if (!agree.checked) return (problem.textContent = "Marca que leíste el trato para poder firmarlo."), agree.focus();
    if (typed.length < 2) return (problem.textContent = "Escribe tu nombre completo para firmar."), name.focus();
    act(signBtn, () => api.sign(dealId, token, view.termsHash, typed));
  });
  const shareCard = role === "SELLER" && session?.invite ? inviteCard(dealId, session.invite) : null;
  return h("section", { class: "pila", style: "gap:var(--esp-6)" },
    h("div", { class: "tarjeta pila" }, head(view, role), counterpartBlock(view)),
    shareCard,
    c.summary ? h("div", { class: "tarjeta pila resumen" }, h("h2", {}, "En pocas palabras"), h("p", {}, c.summary)) : null,
    h("div", { class: "tarjeta pila" },
      h("h2", {}, "El contrato completo"),
      h("span", { class: "etiqueta suave" }, contractTitle(c)),
      clauseList(c),
      c.sealed ? null : h("p", { class: "aviso aviso-alerta" }, "Este texto no forma parte de la huella."),
      h("div", { class: "firmas" }, sig("SELLER", "Vende", "chip-vendedor"), sig("BUYER", "Compra", "chip-comprador")),
      view.deadline ? h("p", { class: "chico suave" }, "La propuesta vence en ", countdown(view.deadline)) : null,
      h("span", { class: "etiqueta suave" }, "Huella del contrato"),
      h("p", { class: "mono huella", id: "huella" }, view.termsHash ?? ""),
      view.photos ? h("p", { class: "mono suave", id: "sellos" }, `Fotos selladas: ${view.photos.length} · ${view.termsHash?.slice(0, 8) ?? ""}`) : null),
    mine
      ? h("p", { class: "aviso aviso-custodia", role: "status" },
          `Ya firmaste. Falta que firme ${OTHER[role]}. Esta pantalla se actualiza sola.`)
      : h("div", { class: "pila" },
          h("label", { class: "check", for: "acepto" }, agree, AGREED),
          h("div", { class: "campo" }, h("label", { for: "firma-nombre" }, "Escribe tu nombre completo"), name,
            h("p", { class: "ayuda", id: "firma-ayuda" }, "Tu nombre queda en el contrato. También guardamos la IP y el dispositivo desde donde firmas.")),
          problem,
          signBtn),
    cancelControl({ view, role, dealId, token }));
}

// "Cancelar trato": while nothing has been paid (Proposed, PartiallySigned, AwaitingFunds with 0 received); asks once.
// The API has the last word.
function cancelControl({ view, role, dealId, token }) {
  const unpaid = view.state === "AwaitingFunds" && (!view.received || view.received === "0.00");
  if (!role || !(unpaid || ["Proposed", "PartiallySigned"].includes(view.state))) return null;
  const warning = unpaid
    ? "Si cancelas, nadie paga nada y no se puede deshacer. Si alguien paga el QR después de cancelar, el dinero se devuelve solo."
    : "Si cancelas, la invitación deja de funcionar y nadie paga nada. No se puede deshacer.";
  const box = h("div", { class: "pila", style: "gap:var(--esp-2)" });
  const idle = () => box.replaceChildren(h("button", { type: "button", class: "btn btn-ancho", onClick: ask }, "Cancelar trato"));
  const ask = () => box.replaceChildren(
    h("p", { class: "aviso chico", role: "status" }, warning),
    h("button", { type: "button", class: "btn btn-principal btn-ancho", onClick: (ev) => act(ev.currentTarget, () => api.cancel(dealId, token)) }, "Sí, cancelar"),
    h("button", { type: "button", class: "btn btn-ancho", onClick: idle }, "No, volver"));
  idle();
  return box;
}

const lateNote = (events) =>
  events.includes("LateRefundPaid")
    ? "Llegó un pago después de que el trato terminó y ya se devolvió a quien pagó."
    : "Llegó un pago después de que el trato terminó. Se devuelve solo a quien pagó.";
const hadLatePayment = (view) => (view.events ?? []).includes("LateFundsRecorded");

function cancelled({ view, role }) {
  const mine = view.cancelledBy === role;
  const who = mine ? "Cancelaste este trato." : `${view.cancelledBy === "SELLER" ? "Quien vende" : "Quien compra"} canceló este trato.`;
  return h("section", { class: "pila centro", style: "gap:var(--esp-4)" },
    cara("CANCELLED", "cara-grande"), badge("CANCELLED"),
    h("h1", {}, "Trato cancelado"),
    h("p", {}, who),
    h("p", {}, hadLatePayment(view) ? `${lateNote(view.events)} La invitación ya no funciona.` : "No se movió dinero y la invitación ya no funciona. Pueden crear otro trato cuando quieran."),
    h("p", { class: "mono suave" }, view.title.toUpperCase()),
    h("a", { class: "btn btn-principal btn-ancho", href: "#/nuevo" }, "Crear otro trato"),
    h("a", { class: "btn btn-ancho", href: "#/" }, "Ir a Inicio"));
}

const inviteLink = (dealId, invite) => `${location.origin}${location.pathname}#deal=${dealId}&invite=${invite}`;
function shareButton(link, label) {
  const share = h("button", { class: "btn btn-principal btn-ancho" }, label ?? (navigator.share ? "Compartir invitación" : "Copiar invitación"));
  share.addEventListener("click", async () => {
    try {
      if (navigator.share) await navigator.share({ title: "Trato seguro", text: "Te invito a un trato seguro:", url: link });
      else {
        await navigator.clipboard.writeText(link);
        toast("Invitación copiada. Mándala por WhatsApp a quien compra.");
      }
    } catch {
      /* the person closed the share sheet */
    }
  });
  return share;
}
function inviteCard(dealId, invite) {
  const link = inviteLink(dealId, invite);
  return h("div", { class: "tarjeta-tinta pila" },
    h("h2", {}, "Invita a quien compra"),
    h("p", { class: "chico" }, "Mándale este enlace. Sirve una sola vez: quien lo abra primero queda como comprador."),
    h("p", { class: "mono", style: "opacity:.85" }, link),
    shareButton(link));
}

function demoNotice() {
  const el = h("p", { class: "aviso aviso-custodia chico", role: "note", id: "aviso-demo", hidden: true },
    h("b", {}, "Demo del hackatón. "), "Los pagos son transferencias CoDi reales: usa montos pequeños.");
  getConfig().then((c) => { el.hidden = !c.demo; });
  return el;
}

function pay({ view, dealId, role, token }) {
  const charge = view.charge;
  const partial = view.received && view.received !== "0.00";
  const body = charge
    ? h("div", { class: "tarjeta pila centro qr-hero" },
        B.sticker("CoDi", "s-codi"),
        h("div", { class: "qr" },
          charge.qrImage
            ? h("img", { src: `data:image/png;base64,${charge.qrImage}`, alt: "Código QR de cobro CoDi" })
            : qrSvg(charge.qrString, "Código QR de cobro CoDi")),
        h("p", { class: "chico" }, "Escanéalo con la app de tu banco. El QR vence con el trato, en ", countdown(view.deadline ?? charge.expiresAt), "."),
        h("p", { class: "mono suave" }, `REF CODI ${charge.qrId}`))
    : h("div", { class: "tarjeta pila centro" },
        h("p", { class: "cargando", role: "status", style: "padding:var(--esp-6) 0" },
          h("span", { class: "ojos", "aria-hidden": "true" }, h("i"), h("i")), "Preparando tu cobro CoDi"));
  const devPay = live?.dev && charge
    ? h("button", { class: "enlace", onClick: (e) => act(e.currentTarget, () => api.devPay(dealId)) }, "Simular pago (solo servidor local)")
    : null;
  return h("section", { class: "pila", style: "gap:var(--esp-6)" },
    h("div", { class: "pila" },
      h("h1", {}, "Paga con CoDi"),
      h("p", {}, "Tu dinero queda guardado hasta que tengas el artículo en tus manos.")),
    h("div", { class: "fila", style: "flex-wrap:nowrap" },
      cara("SIGNED"),
      h("div", {}, h("div", { class: "chico suave" }, partial ? "Falta por pagar" : "Total a guardar"),
        h("div", { class: "monto" }, formatMxn(view.due ?? view.amount)),
        partial ? h("div", { class: "mono suave" }, `RECIBIDO ${formatMxn(view.received)}`) : null)),
    demoNotice(),
    body,
    h("p", { class: "aviso aviso-alerta chico" },
      "Paga solo el QR que ves aquí. Si alguien te manda un QR de este trato por otro lado, no lo pagues."),
    view.deadline ? h("p", { class: "chico suave" }, "Si no se paga en ", countdown(view.deadline), ", el trato se cancela solo.") : null,
    devPay,
    cancelControl({ view, role, dealId, token }));
}

function waitForPayment({ view, dealId, role, token }) {
  return h("section", { class: "pila", style: "gap:var(--esp-6)" },
    h("div", { class: "tarjeta pila" }, head(view, "SELLER")),
    h("div", { class: "pila centro espera" },
      h("h1", {}, "Los dos firmaron"),
      h("p", {}, "Ahora quien compra paga con CoDi. En cuanto el dinero quede guardado te avisamos aquí."),
      h("p", { class: "cargando", role: "status", style: "padding:var(--esp-4) 0" },
        h("span", { class: "ojos", "aria-hidden": "true" }, h("i"), h("i")), "Esperando el pago")),
    view.deadline ? h("p", { class: "chico suave centro" }, "Tiene ", countdown(view.deadline), " para pagar.") : null,
    h("p", { class: "chico suave" }, "Si nadie paga antes del plazo, el trato termina solo."),
    cancelControl({ view, role, dealId, token }));
}

function handover({ view, dealId, token, ui }) {
  if (ui.pass) {
    return h("section", { class: "pila", style: "gap:var(--esp-6)" },
      h("div", { class: "tarjeta-tinta pila centro pase" },
        h("div", { class: "fila", style: "justify-content:space-between;width:100%" },
          h("span", { class: "etiqueta" }, "Pase de entrega"), B.sticker("Un solo uso", "s-uso")),
        h("div", { class: "qr", style: "width:248px;height:248px" }, qrSvg(ui.pass, "QR de entrega para que lo escanee quien vende")),
        h("h2", {}, "Que quien vende lo escanee"),
        h("p", { class: "chico" }, `En cuanto lo haga, recibe sus ${formatMxn(view.amount)}. No lo muestres antes de revisar el artículo.`),
        h("details", {}, h("summary", { class: "chico", style: "cursor:pointer" }, "¿No le funciona la cámara? Dicta este código"),
          h("p", { class: "mono", style: "margin-top:8px;font-size:14px" }, ui.pass))),
      h("button", { class: "btn btn-ancho", onClick: () => { ui.pass = null; ui.passVersion = undefined; live?.rerender(); } }, "Ocultar QR"));
  }
  const checks = [
    `Es ${view.title}, como lo acordaron`,
    "Funciona y está como te lo describieron",
    "Trae todo lo que acordaron",
  ].map((t, i) => h("label", { class: "check" }, h("input", { type: "checkbox", id: `c${i}` }), t));
  const show = h("button", { class: "btn btn-principal btn-ancho" }, "Ya lo tengo, mostrar QR");
  show.addEventListener("click", () => {
    if (!checks.every((c) => c.querySelector("input").checked)) return toast("Revisa los tres puntos antes de mostrar tu QR.");
    act(show, async () => {
      const r = await api.issuePass(dealId, token);
      if (r?.pass) { ui.pass = r.pass; ui.passVersion = undefined; }
    });
  });
  return h("section", { class: "pila", style: "gap:var(--esp-6)" },
    h("div", { class: "pila centro" },
      cara("FUNDED", "cara-grande"), badge("FUNDED"),
      h("h1", {}, "Tu dinero está guardado"),
      h("p", {}, "Quien vende ya sabe que puede entregarte. Nadie toca tu dinero hasta que lo tengas en tus manos.")),
    h("div", { class: "pila" },
      h("h2", {}, "Al verse, antes de mostrar tu QR, revisa"),
      checks),
    show,
    view.deadline ? h("p", { class: "chico suave centro" }, "Si no se ven en ", countdown(view.deadline), ", tu dinero regresa completo.") : null);
}

function passInput(dealId, token) {
  const code = h("input", { id: "pase", autocomplete: "off", spellcheck: "false", placeholder: "Código del pase" });
  const send = h("button", { class: "btn btn-ancho" }, "Confirmar con el código");
  let sending = false; // the camera and the button must not both send the same code
  const confirm = async (pass) => {
    if (sending) return;
    sending = true;
    send.disabled = true;
    try {
      await act(null, () => api.confirmHandover(dealId, token, pass.trim()));
    } finally {
      sending = false;
      send.disabled = false;
    }
  };
  send.addEventListener("click", () => (code.value.trim() ? confirm(code.value) : toast("Escribe el código que te dicta quien compra.")));
  return { code, send, confirm };
}

// ---------- disputes: the report form, the case file, the settled copy ----------
const MAX_STATEMENT = 1000;
const MAX_EVIDENCE_PHOTOS = 4;
const dateOf = (ms) => new Date(ms).toLocaleString("es-MX", { dateStyle: "long", timeStyle: "short" });

// One form for the opening and for later entries. The draft lives in `ui[key]`, so a refresh does not erase it.
// Every photo goes up again right before filing: the API seals a photo only from its pending copy.
function evidenceForm(ui, key, { question, lead, button, file }) {
  const draft = (ui[key] ??= { text: "", picker: photoPicker({ max: MAX_EVIDENCE_PHOTOS, help: "Hasta 4 fotos de lo que pasó. Sin datos personales." }) });
  const text = h("textarea", { id: "relato", rows: "4", maxlength: String(MAX_STATEMENT) });
  text.value = draft.text;
  text.addEventListener("input", () => { draft.text = text.value; });
  const go = h("button", { type: "button", class: "btn btn-principal btn-ancho" }, button);
  go.addEventListener("click", () => {
    const statement = text.value.trim();
    if (!statement) return toast("Cuéntanos con unas palabras qué pasó.");
    if (!draft.picker.ready()) return toast("Espera a que terminen de subir las fotos.");
    act(go, async () => {
      await file(statement, await draft.picker.reupload());
      ui[key] = null;
      ui.formOpen = false;
    });
  });
  return h("div", { class: "tarjeta pila" },
    h("div", { class: "campo" }, h("label", { for: "relato" }, question), text),
    draft.picker.el,
    lead ? h("p", { class: "aviso aviso-custodia chico" }, lead) : null,
    go,
    h("button", { type: "button", class: "btn btn-ancho", onClick: () => { ui.formOpen = false; live?.rerender(); } }, "Ahora no"));
}

function reportBlock(view, dealId, token, ui) {
  const slot = h("div", { class: "pila" });
  getConfig().then((c) => {
    if (!c.disputes || !(view.deadline > Date.now())) return;
    slot.append(ui.formOpen
      ? evidenceForm(ui, "report", {
          question: "¿Qué pasó?",
          lead: `El dinero se queda guardado mientras el equipo revisa. Si nadie decide a tiempo (nunca antes del ${dateOf(view.deadline)}), regresa a quien compra.`,
          button: "Pedir revisión",
          file: (statement, photos) => api.dispute(dealId, token, statement, photos),
        })
      : h("button", { type: "button", class: "btn btn-ancho", id: "reportar", onClick: () => { ui.formOpen = true; live.rerender(); } }, "Reportar un problema"));
  });
  return slot;
}

function scan({ view, dealId, token, ui, cleanup }) {
  const { code, send, confirm } = passInput(dealId, token);
  let camera = null;
  if (ui.scanning) {
    const video = h("video", { playsinline: true, muted: true, "aria-label": "Cámara para escanear el QR" });
    camera = h("div", { class: "camara" }, video, h("div", { class: "marco", "aria-hidden": "true" }));
    startScanner(video, (value) => { ui.scanning = false; confirm(value); }, cleanup).catch(() => {
      ui.scanning = false;
      toast("No pudimos abrir la cámara. Usa el código del pase.");
      live?.rerender();
    });
  }
  const canScan = "BarcodeDetector" in window && navigator.mediaDevices?.getUserMedia;
  return h("section", { class: "pila", style: "gap:var(--esp-6)" },
    h("div", { class: "tarjeta pila" }, head(view, "SELLER")),
    h("p", { class: "aviso aviso-custodia aviso-k" }, cara("FUNDED", "cara-chica"), h("span", {}, h("b", {}, "El dinero ya está guardado. "),
      "Entrega el artículo. Cuando quien compra lo revise, te mostrará un QR: escanéalo y el dinero es tuyo.")),
    h("div", { class: "pila escaner" },
      camera,
      canScan
        ? h("button", { class: "btn btn-principal btn-ancho", onClick: () => { ui.scanning = !ui.scanning; live.rerender(); } },
            ui.scanning ? "Cerrar cámara" : "Escanear QR de quien compra")
        : null,
      h("div", { class: "campo" }, h("label", { for: "pase" }, canScan ? "O escribe el código del pase" : "Código del pase"), code),
      send),
    view.passIssued ? null : h("p", { class: "chico suave" }, "Quien compra todavía no genera su pase."),
    view.deadline ? h("p", { class: "chico suave" }, "Tienen ", countdown(view.deadline), " para verse.") : null,
    reportBlock(view, dealId, token, ui));
}

async function startScanner(video, onCode, cleanup) {
  const stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" }, audio: false });
  let stopped = false;
  cleanup.push(() => { stopped = true; stream.getTracks().forEach((t) => t.stop()); });
  video.srcObject = stream;
  await video.play();
  const detector = new window.BarcodeDetector({ formats: ["qr_code"] });
  const tick = async () => {
    if (stopped) return;
    const codes = await detector.detect(video).catch(() => []);
    if (codes[0]?.rawValue) {
      stopped = true;
      stream.getTracks().forEach((t) => t.stop());
      return onCode(codes[0].rawValue);
    }
    setTimeout(tick, 250);
  };
  tick();
}

const SIDE = { SELLER: "Quien vende", BUYER: "Quien compra" };
const buyerAnswered = (view) => (view.dispute?.entries ?? []).some((e) => e.by === "BUYER");

function entryCard(e, role) {
  const photos = e.photos.length
    ? h("div", { class: "fotos", "aria-label": "Fotos de la evidencia" },
        e.photos.map((p, i) => h("a", { class: "foto", href: p.url, target: "_blank", rel: "noopener", "aria-label": `Ver foto ${i + 1} de ${e.photos.length}` },
          h("img", { src: p.url, alt: `Foto ${i + 1} de la evidencia`, loading: "lazy" }))))
    : null;
  return h("article", { class: "tarjeta pila", "data-lado": e.by, style: "gap:var(--esp-2)" },
    h("div", { class: "fila", style: "justify-content:space-between" },
      h("span", { class: `chip ${e.by === "BUYER" ? "chip-comprador" : "chip-vendedor"}` }, e.by === role ? `${SIDE[e.by]} (tú)` : SIDE[e.by]),
      h("span", { class: "mono suave" }, dateOf(e.at))),
    h("p", { style: "white-space:pre-wrap" }, e.statement),
    photos);
}

function disputed({ view, role, dealId, token, ui }) {
  if (role === "BUYER" && ui.pass) return handover({ view, dealId, token, ui });
  const d = view.dispute;
  const entries = [...d.entries].sort((a, b) => a.at - b.at);
  const answered = buyerAnswered(view);
  const mine = role === "BUYER"
    ? h("div", { class: "tarjeta pila" },
        h("p", {}, "Si ya tienes el artículo, muéstrale tu QR y el dinero se libera a quien vende."),
        (() => {
          const show = h("button", { class: "btn btn-principal btn-ancho" }, "Ya lo tengo, mostrar QR");
          show.addEventListener("click", () => act(show, async () => {
            const r = await api.issuePass(dealId, token);
            if (r?.pass) { ui.pass = r.pass; ui.passVersion = undefined; }
          }));
          return show;
        })())
    : (() => {
        const { code, send } = passInput(dealId, token);
        return h("div", { class: "tarjeta pila" },
          h("p", { class: "chico" }, "Si quien compra te muestra su QR, el dinero es tuyo al escanearlo."),
          h("div", { class: "campo" }, h("label", { for: "pase" }, "Código del pase"), code), send);
      })();
  const add = d.left > 0
    ? (ui.formOpen
        ? evidenceForm(ui, "more", {
            question: "¿Qué quieres agregar?",
            button: "Enviar evidencia",
            file: (statement, photos) => api.evidence(dealId, token, statement, photos),
          })
        : h("button", { type: "button", class: "btn btn-ancho", id: "agregar", onClick: () => { ui.formOpen = true; live.rerender(); } }, "Agregar evidencia"))
    : h("p", { class: "chico suave" }, "Ya usaste todas tus entradas de evidencia.");
  return h("section", { class: "pila", style: "gap:var(--esp-6)" },
    h("div", { class: "tarjeta pila" }, head(view, role)),
    h("div", { class: "pila" },
      h("h1", {}, "Algo no cuadra. Lo revisamos juntos."),
      h("p", {}, "El dinero sigue guardado. Nadie lo mueve mientras el equipo revisa.")),
    role === "BUYER" && !answered
      ? h("p", { class: "aviso aviso-alerta", id: "te-toca" }, h("b", {}, "Te toca responder. "), "Cuéntanos tu versión con evidencia, antes de que venza el plazo.")
      : null,
    h("div", { class: "tarjeta pila", style: "gap:var(--esp-2)" },
      h("p", { class: "chico" }, "Quien compra responde en ", countdown(d.answerBy), " (", dateOf(d.answerBy), ")."),
      h("p", { class: "chico" }, "El equipo decide en ", countdown(d.decideBy), " (", dateOf(d.decideBy), "). Si nadie decide, el dinero regresa a quien compra.")),
    h("div", { class: "pila" }, h("h2", {}, "Lo que dice cada parte"), entries.map((e) => entryCard(e, role))),
    add,
    mine);
}

function disputeEnded(view, role, st) {
  const lapsed = st.reason === "DISPUTE_LAPSED";
  const toSeller = Number(st.toSeller) > 0;
  const heading = toSeller
    ? (role === "SELLER" ? `Recibes ${formatMxn(st.toSeller)}` : `Quien vende recibió ${formatMxn(st.toSeller)}`)
    : (role === "BUYER" ? `Te regresamos ${formatMxn(st.toBuyer)}` : `Regresó a quien compra: ${formatMxn(st.toBuyer)}`);
  const decision = lapsed
    ? REFUND_WHY.DISPUTE_LAPSED
    : toSeller ? "El equipo decidió liberar el dinero a quien vende." : "El equipo decidió devolver el dinero a quien compra.";
  return h("section", { class: "pila centro", style: "gap:var(--esp-4)" },
    face(view.status, "candado-grande"), badge(view.status),
    h("h1", {}, heading),
    h("p", { id: "decision" }, decision),
    st.ruling ? h("div", { class: "tarjeta pila", style: "text-align:left;gap:var(--esp-2)" },
      h("span", { class: "etiqueta suave" }, "Motivo del equipo"),
      h("p", { id: "motivo", style: "white-space:pre-wrap" }, st.ruling.note)) : null,
    h("p", { class: "mono suave" }, view.title.toUpperCase()),
    receiptLink(view),
    h("a", { class: "btn btn-principal btn-ancho", href: "#/nuevo" }, "Crear otro trato"));
}

function settled({ view, role }) {
  const st = view.settlement ?? { toSeller: "0.00", toBuyer: "0.00", reason: "" };
  if (st.reason === "DISPUTE_RULING" || st.reason === "DISPUTE_LAPSED") return disputeEnded(view, role, st);
  if (view.status === "REFUNDING" || view.status === "REFUNDED") return refunded(view, role, st);
  const line = role === "SELLER" ? `Recibes ${formatMxn(st.toSeller)}` : `Quien vende recibió ${formatMxn(st.toSeller)}`;
  return h("section", { class: "pila", style: "gap:var(--esp-6)" },
    h("div", { class: "fiesta" },
      B.sobreimpresion("o-fiesta"),
      h("div", { class: "grano", "aria-hidden": "true" }),
      h("h1", { class: "cartel" }, "¡Trato", h("br"), "hecho!"),
      h("span", { class: "salta cara", "data-cara": "liberado", "aria-hidden": "true" }, B.candado("liberado", "cara-fiesta")),
      h("div", { class: "nota pila", style: "gap:4px" },
        h("h2", {}, line),
        h("p", { class: "mono suave" }, view.status === "RELEASING" ? "LIBERANDO · SIMULADO (MODELO C)" : "LIBERADO · SIMULADO (MODELO C)"),
        h("p", { class: "chico" }, view.title),
        view.dispute ? h("p", { class: "chico" }, "La disputa terminó porque quien compra mostró su QR y quien vende lo escaneó.") : null)),
    receiptLink(view),
    h("a", { class: "btn btn-fiesta btn-ancho", href: "#/nuevo" }, "Crear otro trato"),
    h("a", { class: "btn btn-ancho", href: "#/" }, "Ver mis tratos"));
}

const REFUND_WHY = {
  FUNDING_LAPSED_PARTIAL: "El pago no se completó a tiempo, así que regresamos lo que se pagó.",
  MEETUP_DEADLINE_MISSED: "No se confirmó la entrega a tiempo, así que el dinero regresó a quien compra.",
  DISPUTE_LAPSED: "Nadie decidió a tiempo. El dinero regresó a quien compra, como dicen las reglas.",
  DISPUTE_RULING: "El equipo decidió devolver el dinero a quien compra.",
};
function refunded(view, role, st) {
  return h("section", { class: "pila centro", style: "gap:var(--esp-4)" },
    cara(view.status, "cara-grande"), badge(view.status),
    h("h1", {}, role === "BUYER" ? `Te regresamos ${formatMxn(st.toBuyer)}` : "El trato se canceló"),
    h("p", {}, REFUND_WHY[st.reason] ?? "El dinero regresó a quien compra."),
    h("p", { class: "mono suave" }, view.title.toUpperCase()),
    receiptLink(view),
    h("a", { class: "btn btn-principal btn-ancho", href: "#/nuevo" }, "Crear otro trato"));
}

function expired({ view }) {
  return h("section", { class: "pila centro", style: "gap:var(--esp-4)" },
    cara("EXPIRED", "cara-grande"), badge("EXPIRED"),
    h("h1", {}, "Este trato venció"),
    h("p", {}, hadLatePayment(view) ? `No se completó a tiempo. ${lateNote(view.events)}` : "No se completó a tiempo, así que nadie pagó nada. Pueden crear uno nuevo cuando quieran."),
    h("p", { class: "mono suave" }, view.title.toUpperCase()),
    receiptLink(view),
    h("a", { class: "btn btn-principal btn-ancho", href: "#/nuevo" }, "Crear otro trato"));
}

const receiptLink = (view) =>
  view.receipt ? h("a", { class: "btn btn-ancho", href: `#/trato/${view.dealId}/comprobante` }, "Ver comprobante") : null;

const when = (ms) => new Date(ms).toLocaleString("es-MX", { dateStyle: "long", timeStyle: "short" });
const WHO = { SELLER: "Quien vende", BUYER: "Quien compra" };
const ENDED = {
  ProposalExpired: "Nadie terminó de firmar a tiempo, así que el trato venció. Nadie pagó nada.",
  FundingExpired: "No se pagó a tiempo, así que el trato venció. Nadie pagó nada.",
};
const row = (label, ...value) => h("div", { class: "renglon" }, h("span", { class: "etiqueta suave" }, label), h("div", {}, ...value));

function howItEnded(view, r) {
  const st = r.settlement;
  if (!st) return [row("Cómo terminó", ENDED[r.endedBy] ?? "El trato venció."), row("Fecha", when(r.closedAt))];
  const released = Number(st.toSeller) > 0;
  const how = st.reason === "DISPUTE_RULING" ? "El equipo lo decidió." : "Quien vende escaneó el QR de quien compra.";
  return [
    row("Cómo terminó", released
      ? `Se liberó a quien vende: ${formatMxn(st.toSeller)}. ${how}`
      : `Se reembolsó a quien compra: ${formatMxn(st.toBuyer)}. ${REFUND_WHY[st.reason] ?? ""}`),
    Number(st.fee) > 0 ? row("Comisión", formatMxn(st.fee)) : null,
    row("Fecha", when(r.closedAt)),
  ];
}

const DISPUTE_ENDED = {
  RULING: "Lo decidió el equipo.",
  LAPSED: "Nadie decidió a tiempo, así que el dinero regresó a quien compra.",
  HANDOVER: "Quien compra mostró su QR y quien vende lo escaneó.",
};
function disputeRows(dispute) {
  if (!dispute) return [];
  const ruling = dispute.ruling;
  return [
    row("Disputa abierta", when(dispute.openedAt)),
    row("Evidencias", `Quien vende: ${dispute.entries.SELLER} · Quien compra: ${dispute.entries.BUYER}`),
    row("Cómo terminó la disputa", DISPUTE_ENDED[dispute.endedBy]),
    ruling ? row("Decisión", `${ruling.outcome === "RELEASE" ? "Liberar a quien vende" : "Devolver a quien compra"} · ${when(ruling.at)}`) : null,
    ruling ? row("Motivo", ruling.note) : null,
  ];
}

function receipt({ view }) {
  const r = view.receipt;
  const c = view.contract;
  const signed = ["SELLER", "BUYER"].map((party) => {
    const sig = r.signatures.find((x) => x.party === party);
    if (!sig) return row(`Firma · ${WHO[party].toLowerCase()}`, "No firmó");
    return row(`Firma · ${WHO[party].toLowerCase()}`, h("div", {}, when(sig.at)),
      sig.name ? h("div", { class: "firma-nombre" }, `como «${sig.name}»`) : null,
      sig.agreed ? h("div", { class: "chico suave" }, `marcó «${AGREED}»`) : null);
  });
  return h("article", { class: "pila comprobante", style: "gap:var(--esp-6)", "aria-label": "Comprobante del trato" },
    h("div", { class: "pila" },
      h("span", { class: "etiqueta suave" }, "Comprobante de trato"),
      h("h1", {}, view.title),
      h("div", { class: "monto" }, formatMxn(view.amount)),
      h("div", { class: "fila" }, badge(view.status), h("span", { class: "mono suave" }, `Nº ${view.dealId.toUpperCase()}`)),
      gallery(view.photos)),
    h("div", { class: "tarjeta pila", id: "contrato" },
      h("span", { class: "etiqueta suave" }, contractTitle(c)),
      c.summary ? h("p", {}, c.summary) : null,
      clauseList(c),
      c.sealed ? null : h("p", { class: "aviso aviso-alerta" }, c.note)),
    h("div", { class: "tarjeta pila" },
      h("span", { class: "etiqueta suave" }, "Huella del contrato"),
      h("p", { class: "mono huella", id: "huella" }, r.termsHash),
      h("p", { class: "chico" }, c.sealed
        ? "Esta huella se calcula con el contrato exacto que firmaron. Si cambiara una sola palabra, el monto o una foto, la huella sería otra."
        : "Esta huella sella el título, el monto, la entrega y las fotos."),
      copyButton(r.termsHash, "Copiar huella")),
    h("div", { class: "tarjeta pila" },
      h("span", { class: "etiqueta suave" }, "Firmas y pago"),
      ...signed,
      r.paid ? row("Pago recibido", `${formatMxn(r.paid.amount)} · ${when(r.paid.at)}`) : row("Pago recibido", "Nadie pagó"),
      ...howItEnded(view, r)),
    r.dispute ? h("div", { class: "tarjeta pila", id: "disputa" }, h("span", { class: "etiqueta suave" }, "Disputa"), ...disputeRows(r.dispute)) : null,
    h("p", { class: "mono suave" }, `Comprobante visto el ${when(Date.now())} · Prototipo académico: el dinero de las pruebas es simbólico.`),
    h("div", { class: "pila sin-imprimir" },
      h("button", { type: "button", class: "btn btn-principal btn-ancho", onClick: () => window.print() }, "Guardar o imprimir"),
      h("a", { class: "btn btn-ancho", href: `#/trato/${view.dealId}` }, "Volver al trato")));
}

function outsider({ view }) {
  return h("section", { class: "pila", style: "gap:var(--esp-6)" },
    h("div", { class: "tarjeta pila" }, head(view, null)),
    h("p", { class: "aviso aviso-alerta" },
      h("b", {}, "Este trato no es tuyo. "), "Solo quien vende y quien abrió la invitación pueden actuar en él. No pagues nada que te manden por otro lado."),
    h("a", { class: "btn btn-ancho", href: "#/" }, "Ir a mis tratos"));
}

function renderError(e) {
  app.replaceChildren(h("section", { class: "pila centro", style: "gap:var(--esp-4)" },
    face("EXPIRED", "candado-grande"),
    h("h1", {}, e.status === 404 ? "No encontramos este trato" : "Algo no cuadra"),
    h("p", {}, e.status === 404 ? "Revisa el enlace o pide que te lo manden otra vez." : explain(e)),
    h("a", { class: "btn btn-principal btn-ancho", href: "#/" }, "Ir a mis tratos")));
}

// ---------- pages without a live deal: one table, one tab bar (index.html #tabs) ----------
// The hash picks the page: "#/" is Inicio, "#/historial" is Historial. A page with a `tab` shows in the bar; a new page is one row.
const ICON = {
  casa: "M4 11l8-7 8 7v9h-5v-6H9v6H4z",
  hoja: "M5 4h14v16H5zM8 9h8M8 13h8M8 17h5",
  mas: "M12 5v14M5 12h14",
  persona: "M4 21c0-4.4 3.6-7 8-7s8 2.6 8 7M12 4a4 4 0 100 8 4 4 0 000-8z",
};
const PAGES = {
  "": { render: inicio, tab: { label: "Inicio", icon: ICON.casa } },
  historial: { render: historial, tab: { label: "Historial", icon: ICON.hoja } },
  nuevo: { render: create, tab: { label: "Crear trato", icon: ICON.mas, cls: "tab-crear" } },
  cuenta: { render: cuenta, tab: { label: "Cuenta", icon: ICON.persona } },
  bienvenida: { render: welcome },
  recorrido: { render: recorrido },
  mediacion: { render: mediacion, under: "cuenta" },
  privacidad: { render: privacidad, under: "cuenta" },
};
const TABS = Object.entries(PAGES).filter(([, p]) => p.tab);
const SVG = "http://www.w3.org/2000/svg";
function drawTabs(page) {
  const nav = document.getElementById("tabs");
  const lit = page === null ? null : PAGES[page].under ?? page;
  nav.hidden = lit === null || !PAGES[lit].tab;
  document.body.classList.toggle("con-tabs", !nav.hidden);
  nav.replaceChildren(...TABS.map(([key, { tab }]) => {
    const svg = document.createElementNS(SVG, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(SVG, "path");
    path.setAttribute("d", tab.icon);
    svg.append(path);
    const a = h("a", { href: `#/${key}`, class: tab.cls ?? null }, tab.label);
    a.prepend(svg);
    if (key === lit) a.setAttribute("aria-current", "page");
    return a;
  }));
}
let stamp = 0; // a slow page must not paint over the one the person moved to
const show = (id, ...nodes) => { if (id === stamp) app.replaceChildren(...nodes); };
const loading = (text) =>
  app.replaceChildren(h("p", { class: "cargando", role: "status" }, h("span", { class: "ojos", "aria-hidden": "true" }, h("i"), h("i")), text));
const go = (hash) => (location.hash === hash ? route() : (location.hash = hash));

const isClosed = (d) => d.state === "Closed" || d.state === "Expired" || d.state === "Cancelled";
// What this person has to do next, by deal state and role. Anything not listed is waiting on someone else.
const TOCA = {
  AwaitingFunds: { BUYER: "Te toca pagar" },
  FundedInPerson: { BUYER: "Te toca revisar y mostrar tu QR", SELLER: "Te toca entregar" },
  Disputed: { BUYER: "Te toca responder" },
};
const WAITING = {
  Draft: "Faltan firmas",
  Proposed: "Faltan firmas",
  PartiallySigned: "Falta una firma",
  AwaitingFunds: "Esperando el pago de quien compra",
  FundedInPerson: "Esperando la entrega",
  Settling: "Liberando el dinero",
  Disputed: "En revisión",
};
const SHARE = "Comparte el link";
const toca = (d) => (d.answered ? null : TOCA[d.state]?.[d.role]) ?? (d.role === "SELLER" && WAITING_BUYER.has(d.state) && sessions.get(d.dealId)?.invite ? SHARE : null);
const WAITING_BUYER = new Set(["Draft", "Proposed"]);

const listOf = (rows) => h("ul", { class: "lista-tratos" }, rows.map((r) => h("li", {}, r)));
const steps = () =>
  h("div", { class: "pila" },
    h("h2", {}, "Así funciona"),
    h("ol", { class: "pasos" },
      h("li", {}, "Quien vende crea el trato y le manda la invitación a quien compra."),
      h("li", {}, "Los dos firman y quien compra paga con CoDi. El dinero queda guardado."),
      h("li", {}, "Se ven, quien compra revisa el artículo y muestra su QR."),
      h("li", {}, "Quien vende lo escanea y recibe su dinero.")));
const gate = (title, text) =>
  h("section", { class: "pila", style: "gap:var(--esp-6)" },
    h("div", { class: "tarjeta pila" }, h("h1", {}, title), h("p", {}, text),
      h("a", { class: "btn btn-principal btn-ancho", href: "#/bienvenida" }, "Entrar o crear cuenta")));
function pageError(id, e) {
  if (e.status === 401) return welcome(id); // the session expired; the API client already forgot it
  show(id, h("section", { class: "pila centro", style: "gap:var(--esp-4)" },
    face("EXPIRED", "candado-grande"),
    h("h1", {}, "No pudimos abrirlo"),
    h("p", {}, e instanceof ApiError ? explain(e) : "Algo falló. Inténtalo de nuevo."),
    h("button", { class: "btn btn-principal btn-ancho", onClick: route }, "Reintentar")));
}

// ---- Bienvenida, Entrar, Crear cuenta, Revisa tu correo ----
let returnTo = null; // the deal the person came from; set when they leave it to sign in
let tourBack = null; // where the tour leaves to: the deal the person came from, or Cuenta when they asked to see it again
let sessionEnded = false; // the server ended the session: Bienvenida says so until the person signs in again
whenSessionEnds(() => {
  sessionEnded = true;
  if (live?.dealId) returnTo = `#/trato/${live.dealId}`;
  stopLive();
  go("#/bienvenida");
});
const onIpAddress = () => /^[\d.]+$|^\[/.test(location.hostname);
function passkeyMessage(e) {
  if (!passkeysSupported()) return "Este navegador no puede usar huella ni cara. Entra con tu correo y contraseña.";
  if (e?.name === "SecurityError" || e?.name === "NotSupportedError")
    return onIpAddress()
      ? "La huella no funciona desde una dirección IP. Abre la app en http://localhost:8787, no en 127.0.0.1."
      : "La huella no funciona desde esta dirección del sitio. Abre la app desde su dirección oficial.";
  if (e?.name === "NotAllowedError" || e?.code === "PASSKEY_CANCELLED")
    return "Se canceló o se acabó el tiempo. Inténtalo otra vez cuando quieras.";
  if (e?.name === "InvalidStateError") return "Este teléfono ya tiene un acceso a tu cuenta. Toca “Iniciar sesión”.";
  if (e instanceof ApiError && e.code === "PASSKEY_REJECTED")
    return "No hay una huella de TratoSeguro guardada en este teléfono para este sitio. Si es tu primera vez, crea tu cuenta.";
  if (e instanceof ApiError) return explain(e);
  return "No pudimos usar la huella en este teléfono.";
}
// Only an error nobody planned for shows its name, in small type, so a bug report carries it.
const passkeyNote = (e) => {
  const known = !e || e instanceof ApiError || ["SecurityError", "NotSupportedError", "NotAllowedError", "InvalidStateError"].includes(e.name);
  return known ? null : h("small", { class: "suave" }, ` (${e.name ?? "error"})`);
};
const authMessage = (e) => (e instanceof ApiError ? explain(e) : "Algo falló. Revisa tu conexión e inténtalo de nuevo.");

// Every change to how someone gets in asks, in that same step, for the password or a passkey the account
// already has: a session alone is never enough (docs/design/account-recovery.md). `run(proof)` does the change.
let proofSeq = 0;
function proofPanel(me, label, run) {
  const err = h("p", { class: "error", role: "alert" });
  const pass = me.account.email
    ? field(`prueba-${++proofSeq}`, "Tu contraseña de ahora", { type: "password", autocomplete: "current-password" })
    : null;
  const go = pass ? h("button", { class: "btn btn-principal btn-ancho", type: "submit" }, label) : null;
  const finger = me.account.credentials.length && passkeysSupported()
    ? h("button", { class: pass ? "btn btn-ancho" : "btn btn-principal btn-ancho", type: "button" }, pass ? "Usar mi huella" : "Confirmar con mi huella")
    : null;
  const attempt = async (button, proof) => {
    err.textContent = "";
    button.disabled = true;
    try {
      await run(await proof());
    } catch (e) {
      err.textContent = e instanceof ApiError ? explain(e) : passkeyMessage(e);
      button.disabled = false;
    }
  };
  const form = h("form", { class: "pila", novalidate: true },
    h("p", { class: "chico" }, "Para cuidar tu cuenta, confirma que eres tú."), pass, err, go, finger);
  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    attempt(go, async () => ({ password: pass.querySelector("input").value }));
  });
  finger?.addEventListener("click", () => attempt(finger, passkeys.proof));
  return form;
}
const mailboxNote = (email, what, then = "") =>
  h("p", { class: "aviso aviso-custodia" }, h("b", {}, "Revisa tu correo de ahora. "),
    `Te mandamos un enlace a ${email} para ${what}. Ábrelo desde ese correo; vale 1 hora.${then}`);

// What every way of signing in does next: tie this phone's deals to the account, then go where the person was.
let consentToRecord = false; // set at sign-up with the box ticked; spent right after the account exists
async function finishSignIn() {
  sessionEnded = false;
  if (consentToRecord) {
    consentToRecord = false;
    const { privacyVersion } = await getConfig();
    if (privacyVersion) await api.acceptPrivacy(privacyVersion).catch(() => {}); // Cuenta offers the card if this fails
  }
  await claimLocalDeals();
  const back = returnTo;
  returnTo = null;
  const me = await api.me().catch(() => null);
  if (me && !me.account.tourDone) {
    tourBack = back ?? "#/";
    return go("#/recorrido");
  }
  go(back ?? "#/");
}
const field = (id, label, props) => h("div", { class: "campo" }, h("label", { for: id }, label), h("input", { id, ...props }));
const backLink = (id, text = "Volver") => h("button", { class: "enlace", type: "button", onClick: () => welcome(id) }, text);

function welcome(id) {
  drawTabs(null);
  const guest = h("button", { class: "enlace", type: "button" }, "Seguir sin cuenta");
  guest.addEventListener("click", () => { sessionEnded = false; account.continueAsGuest(); go("#/"); });
  const how = (n, face, title, text) =>
    h("li", {}, h("span", { class: "num", "aria-hidden": "true" }, String(n)), B.candado(face, "mini"), h("b", {}, title), h("span", { class: "chico suave" }, text));
  show(id, h("div", { class: "bienvenida" },
    sessionEnded ? h("p", { class: "aviso aviso-alerta", role: "alert", id: "sesion-termino" },
      h("b", {}, "Tu sesión terminó. "), "Por seguridad saliste de tu cuenta. Entra otra vez para seguir con tus tratos.") : null,
    h("div", { class: "escena" },
      B.sobreimpresion(),
      B.ventana("bici", "v-izq"), B.ventana("cel", "v-der"),
      B.candado("logo", "mascota", "El candado amable, sonriendo"),
      B.sticker("En custodia", "s-custodia"), B.sticker("QR en persona", "s-qr")),
    h("h1", { class: "cartel" }, "Tu dinero, bien cuidado"),
    h("p", { class: "linea-1" }, "Compra y vende entre particulares sin miedo: el dinero queda guardado hasta que el artículo cambia de manos."),
    demoNotice(),
    h("div", { class: "pila" },
      h("button", { class: "btn btn-principal btn-ancho", onClick: () => crearCuenta(id) }, "Crear cuenta"),
      h("button", { class: "btn btn-ancho", onClick: () => entrar(id) }, "Iniciar sesión"),
      h("p", { class: "ayuda" }, "Si te llegó una invitación, no necesitas cuenta.")),
    h("section", { class: "como", "aria-labelledby": "como-t" },
      h("h2", { id: "como-t", class: "etiqueta suave" }, "Cómo funciona"),
      h("ol", { class: "tres" },
        how(1, "esperando", "Firman", "Tú y la otra persona aceptan el trato."),
        how(2, "custodia", "Pagas", "Con CoDi. Tu dinero queda guardado."),
        how(3, "liberado", "Se libera", "Con el QR, al recibir el artículo."))),
    h("div", { class: "centro pila" }, guest)));
}

const TOUR = [
  { face: "esperando", tag: "Paso 1 · Creas el trato", title: "Creas el trato y invitas",
    text: "Pones qué vendes y cuánto cuesta. Te damos un enlace para que la otra persona entre y firme.",
    stickers: [["En 2 minutos", "s-monto"], ["Un enlace", "s-codi"]] },
  { face: "custodia", tag: "Paso 2 · Pagas", title: "Pagas con CoDi y el dinero queda guardado",
    text: "Escaneas el QR con tu banco. Tu dinero queda en custodia: nadie lo toca hasta que revises el artículo.",
    stickers: [["Dinero guardado", "s-monto"], ["CoDi", "s-codi"]] },
  { face: "liberado", tag: "Paso 3 · Se ven", title: "Se ven y el QR libera el dinero",
    text: "Quien compra revisa el artículo y muestra su QR. Quien vende lo escanea y recibe su dinero.",
    stickers: [["QR en persona", "s-monto"], ["Se libera", "s-codi"]] },
  { face: "reembolsado", tag: "Paso 4 · Si algo sale mal", title: "Si algo sale mal, tu dinero regresa",
    text: "Si no se ven antes del plazo, el dinero regresa solo a quien compra. Y si quien vende reporta un problema, lo revisamos.",
    stickers: [["Regresa solo", "s-monto"], ["Se revisa", "s-codi"]] },
];

// Recorrido: four steps for a signed-in person. "Saltar" and the end of the last step open the same pop-up.
function recorrido(id, step = 0) {
  if (!account.signedIn()) return welcome(id);
  drawTabs(null);
  document.body.classList.add("en-recorrido");
  const leave = () => { const to = tourBack ?? "#/"; tourBack = null; go(to); };
  const finish = () => {
    const err = h("p", { class: "error", role: "alert" });
    const forever = h("button", { class: "btn btn-principal btn-ancho", type: "button", id: "recorrido-nunca" }, "No volver a repetir");
    const later = h("button", { class: "enlace centrado", type: "button", id: "recorrido-ahora-no" }, "Ahora no");
    const sheet = B.abrirHoja({
      titleId: "recorrido-fin", onClose: leave, focus: "#recorrido-nunca",
      nodes: [
        B.candado("logo", "pp-m"),
        h("h2", { id: "recorrido-fin" }, "Listo, ya sabes cómo va"),
        h("p", { class: "chico suave centro-texto" }, "¿Quieres que te lo enseñemos otra vez cuando entres? Si no, lo encuentras en Cuenta, en Ayuda."),
        err, forever, later],
    });
    later.addEventListener("click", () => sheet.close());
    forever.addEventListener("click", async () => {
      forever.disabled = true;
      err.textContent = "";
      try {
        await api.tourDone();
        sheet.close();
      } catch (e) {
        err.textContent = e instanceof ApiError ? explain(e) : "No pudimos guardarlo. Inténtalo de nuevo.";
        forever.disabled = false;
      }
    });
  };
  const t = TOUR[step];
  const last = step === TOUR.length - 1;
  const title = h("h1", { tabindex: "-1" }, t.title);
  show(id, h("div", { class: "recorrido" },
    h("div", { class: "barra-recorrido" },
      h("button", { class: "enlace", type: "button", id: "recorrido-saltar", onClick: finish }, "Saltar"),
      h("span", { class: "etiqueta suave" }, `${step + 1} de ${TOUR.length}`)),
    h("div", { class: "escena escena-alta" },
      B.sobreimpresion("o2"),
      h("div", { class: "ventana-grande" }, B.candado(t.face, "mascota-g", `El candado: ${t.title.toLowerCase()}`)),
      t.stickers.map(([text, cls]) => B.sticker(text, cls))),
    h("div", { class: "pila" },
      h("span", { class: "etiqueta rosa-t" }, t.tag),
      title,
      h("p", { class: "linea-1" }, t.text),
      B.puntos(step, TOUR.length),
      h("button", { class: "btn btn-principal btn-ancho", type: "button", id: "recorrido-siguiente",
        onClick: () => (last ? finish() : (recorrido(id, step + 1), app.querySelector("h1")?.focus())) }, last ? "Listo" : "Siguiente"))));
}

function passkeyButton(label, run, err) {
  if (!passkeysSupported()) return null;
  const b = h("button", { class: "btn btn-ancho", type: "button" }, label);
  b.addEventListener("click", async () => {
    err.replaceChildren();
    b.disabled = true;
    try {
      await run();
      await finishSignIn();
    } catch (e) {
      err.replaceChildren(passkeyMessage(e), passkeyNote(e));
      b.disabled = false;
    }
  });
  return b;
}

function entrar(id, email = "") {
  drawTabs(null);
  consentToRecord = false;
  const mail = field("correo", "Correo", { type: "email", autocomplete: "email", inputmode: "email", value: email });
  const pass = field("clave", "Contraseña", { type: "password", autocomplete: "current-password" });
  const err = h("p", { class: "error", role: "alert" });
  const submit = h("button", { class: "btn btn-principal btn-ancho", type: "submit" }, "Entrar");
  const form = h("form", { class: "pila", novalidate: true }, mail, pass, err, submit);
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    err.textContent = "";
    const addr = mail.querySelector("input").value.trim();
    if (!addr || !pass.querySelector("input").value) return (err.textContent = "Escribe tu correo y tu contraseña.");
    submit.disabled = true;
    try {
      const r = await api.emailLogin(addr, pass.querySelector("input").value);
      account.signIn(r.session, r.account.displayName);
      await finishSignIn();
    } catch (e) {
      err.replaceChildren(authMessage(e));
      if (e instanceof ApiError && e.code === "LOGIN_FAILED")
        err.append(h("br"), h("small", { class: "suave" }, "Si tu cuenta es nueva, primero confirma tu correo con el código que te mandamos."));
      submit.disabled = false;
    }
  });
  const key = passkeyButton("Entrar con huella o cara", () => passkeys.login(), err);
  show(id, h("section", { class: "pila", style: "gap:var(--esp-6)" },
    h("h1", {}, "Entrar"), form,
    h("button", { class: "enlace", type: "button", onClick: () => olvide(id, mail.querySelector("input").value.trim()) }, "¿Olvidaste tu contraseña?"),
    key, h("div", { class: "centro" }, backLink(id))));
  mail.querySelector("input").focus();
}

function crearCuenta(id) {
  drawTabs(null);
  const name = field("nombre", "¿Cómo te llamas?", { maxlength: "40", placeholder: "Ana", autocomplete: "name" });
  const mail = field("correo", "Correo", { type: "email", autocomplete: "email", inputmode: "email" });
  const pass = field("clave", "Contraseña", { type: "password", autocomplete: "new-password" });
  const err = h("p", { class: "error", role: "alert" });
  const submit = h("button", { class: "btn btn-principal btn-ancho", type: "submit" }, "Crear cuenta");
  const val = (f) => f.querySelector("input").value.trim();
  const accept = h("input", { type: "checkbox", id: "acepto-privacidad" });
  const consent = h("label", { class: "check", for: "acepto-privacidad" }, accept,
    h("span", {}, "Leí y acepto el ", h("a", { href: "#/privacidad", target: "_blank", rel: "noopener" }, "aviso de privacidad")));
  const needConsent = () => new ApiError(0, "CONSENT", "Para crear tu cuenta, marca que leíste el aviso de privacidad.");
  const form = h("form", { class: "pila", novalidate: true }, name, mail, pass,
    h("p", { class: "ayuda" }, "Mínimo 10 caracteres. Te mandamos un código al correo para confirmarlo."), consent, err, submit);
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    err.textContent = "";
    if (!val(name)) return (err.textContent = "Escribe cómo te llamas, por ejemplo “Ana”.");
    if (!accept.checked) return (err.textContent = needConsent().message);
    submit.disabled = true;
    consentToRecord = true;
    try {
      const { pendingId } = await api.emailRegister(val(mail), pass.querySelector("input").value, val(name));
      revisaCorreo(id, { email: val(mail), pendingId });
    } catch (e) {
      err.textContent = authMessage(e);
      submit.disabled = false;
    }
  });
  const key = passkeyButton("Crear con huella o cara", () => {
    if (!val(name)) throw new ApiError(0, "NAME", "Escribe cómo te llamas, por ejemplo “Ana”.");
    if (!accept.checked) throw needConsent();
    consentToRecord = true;
    return passkeys.register(val(name));
  }, err);
  show(id, h("section", { class: "pila", style: "gap:var(--esp-6)" },
    h("h1", {}, "Crear cuenta"), form, key, h("div", { class: "centro" }, backLink(id))));
  name.querySelector("input").focus();
}

function olvide(id, email = "") {
  drawTabs(null);
  const mail = field("correo", "Correo de tu cuenta", { type: "email", autocomplete: "email", inputmode: "email", value: email });
  const err = h("p", { class: "error", role: "alert" });
  const submit = h("button", { class: "btn btn-principal btn-ancho", type: "submit" }, "Mandar enlace");
  const form = h("form", { class: "pila", novalidate: true }, mail, err, submit);
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    err.textContent = "";
    const addr = mail.querySelector("input").value.trim();
    submit.disabled = true;
    try {
      await api.passwordForgot(addr);
      revisaEnlace(id, addr);
    } catch (e) {
      err.textContent = authMessage(e);
      submit.disabled = false;
    }
  });
  show(id, h("section", { class: "pila", style: "gap:var(--esp-6)" },
    h("h1", {}, "Nueva contraseña"),
    h("p", { class: "chico" }, "Escribe el correo de tu cuenta. Si existe, te mandamos un enlace para elegir otra contraseña."),
    form, h("div", { class: "centro" }, h("button", { class: "enlace", type: "button", onClick: () => entrar(id, mail.querySelector("input").value.trim()) }, "Volver a Entrar"))));
  mail.querySelector("input").focus();
}

// The reset mail carries a link, not a code: this screen only says where to look.
function revisaEnlace(id, email) {
  drawTabs(null);
  const err = h("p", { class: "error", role: "alert" });
  const again = h("button", { class: "enlace", type: "button" }, "Mandar otro enlace");
  again.addEventListener("click", async () => {
    again.disabled = true;
    try {
      await api.passwordForgot(email);
      toast("Listo. Cualquier enlace que te llegó sigue sirviendo hasta que uses uno.");
    } catch (e) {
      err.textContent = authMessage(e);
    }
    again.disabled = false;
  });
  show(id, h("section", { class: "pila", style: "gap:var(--esp-6)" },
    h("h1", {}, "Revisa tu correo"),
    h("p", { class: "chico" }, `Si ${email} tiene cuenta, te mandamos un enlace para elegir otra contraseña. Vale 1 hora. Si no lo ves, mira en spam.`),
    err, h("div", { class: "centro pila" }, again, backLink(id, "Volver al inicio"))));
}

// The page the reset link opens. The token leaves the address bar at once, so it stays out of the history.
function restablecer(id, token) {
  drawTabs(null);
  const pass = field("clave", "Contraseña nueva", { type: "password", autocomplete: "new-password" });
  const err = h("p", { class: "error", role: "alert" });
  const submit = h("button", { class: "btn btn-principal btn-ancho", type: "submit" }, "Cambiar contraseña");
  const form = h("form", { class: "pila", novalidate: true }, pass,
    h("p", { class: "ayuda" }, "Mínimo 10 caracteres. Se cierra tu sesión en los demás teléfonos."), err, submit);
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    err.replaceChildren();
    submit.disabled = true;
    try {
      const r = await api.passwordReset(token, pass.querySelector("input").value);
      account.signIn(r.session, r.account.displayName);
      returnTo = "#/cuenta"; // where she can check her accesses and her email
      await finishSignIn();
    } catch (e) {
      err.replaceChildren(authMessage(e));
      if (e instanceof ApiError && e.code === "LINK_INVALID")
        err.append(" ", h("button", { class: "enlace", type: "button", onClick: () => olvide(id) }, "Pedir otro enlace"));
      submit.disabled = false;
    }
  });
  show(id, h("section", { class: "pila", style: "gap:var(--esp-6)" },
    h("h1", {}, "Elige tu contraseña nueva"), form, h("div", { class: "centro" }, backLink(id))));
  pass.querySelector("input").focus();
}

// Six boxes, one digit each; typing moves on, backspace goes back, pasting a code fills them all.
function codeBoxes() {
  const boxes = Array.from({ length: 6 }, (_, i) =>
    h("input", { inputmode: "numeric", maxlength: "1", autocomplete: i === 0 ? "one-time-code" : "off", "aria-label": `Dígito ${i + 1}` }));
  const fill = (digits) => digits.split("").forEach((d, i) => { if (boxes[i]) boxes[i].value = d; });
  boxes.forEach((b, i) => {
    b.addEventListener("input", () => {
      const digits = b.value.replace(/\D/g, "");
      b.value = digits.slice(0, 1);
      if (digits.length > 1) fill(digits.slice(0, 6));
      boxes[Math.min(i + Math.max(digits.length, 1), 5)].focus();
    });
    b.addEventListener("keydown", (ev) => { if (ev.key === "Backspace" && !b.value && i > 0) boxes[i - 1].focus(); });
    b.addEventListener("paste", (ev) => {
      ev.preventDefault();
      fill((ev.clipboardData?.getData("text") ?? "").replace(/\D/g, "").slice(0, 6));
      boxes[5].focus();
    });
  });
  return { el: h("div", { class: "codigo" }, boxes), value: () => boxes.map((b) => b.value).join(""), focus: () => boxes[0].focus() };
}

// `pendingId` names this browser's own registration: only its code confirms the email.
function revisaCorreo(id, { email, pendingId = "" }) {
  drawTabs(null);
  const boxes = codeBoxes();
  const err = h("p", { class: "error", role: "alert" });
  const submit = h("button", { class: "btn btn-principal btn-ancho", type: "submit" }, "Confirmar correo");
  const again = h("button", { class: "enlace", type: "button", disabled: true }, "Reenviar");
  let wait = 60;
  const tick = () => {
    again.disabled = wait > 0;
    again.textContent = wait > 0 ? `Reenviar en ${wait} s` : "Reenviar";
    if (wait-- > 0 && again.isConnected) setTimeout(tick, 1000);
  };
  again.addEventListener("click", async () => {
    again.disabled = true;
    try {
      await api.emailResend(email, pendingId);
      toast("Listo, te mandamos otro código.");
      wait = 60;
      tick();
    } catch (e) {
      err.textContent = authMessage(e);
    }
  });
  const form = h("form", { class: "pila", novalidate: true }, boxes.el, err, submit);
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    err.textContent = "";
    const code = boxes.value();
    if (code.length !== 6) return (err.textContent = "Escribe los 6 números del código.");
    submit.disabled = true;
    try {
      const r = await api.emailVerify(email, pendingId, code);
      account.signIn(r.session, r.account.displayName);
      await finishSignIn();
    } catch (e) {
      err.textContent = authMessage(e);
      submit.disabled = false;
    }
  });
  show(id, h("section", { class: "pila", style: "gap:var(--esp-6)" },
    h("h1", {}, "Revisa tu correo"),
    h("p", { class: "chico" }, `Mandamos un código de 6 números a ${email}. Vale 10 minutos y sirve una sola vez. Si no lo ves, mira en spam.`),
    form, h("div", { class: "centro pila" }, again, backLink(id, "Empezar de nuevo"))));
  tick();
  boxes.focus();
}

// ---- Ocultar: a deal leaves this person's lists and never the database ----
const MONEY_STATES = new Set(["AwaitingFunds", "FundedInPerson", "Disputed", "Settling"]); // mirrors can_hold_money; the API has the last word
function toastUndo(text, onUndo) {
  const t = document.getElementById("toast");
  t.replaceChildren(h("span", {}, text + " "), h("button", { type: "button", class: "btn", onClick: onUndo }, "Deshacer"));
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.hidden = true), 8000);
}
// "Ocultar" with a confirmation. `hideIt`/`unhideIt` do the work; `after` repaints the page.
function hideControl(d, hideIt, unhideIt, after) {
  if (MONEY_STATES.has(d.state)) return null;
  const box = h("div", { class: "pila", style: "gap:var(--esp-2)" });
  const ask = () => box.replaceChildren(
    h("p", { class: "aviso chico" }, "El trato se queda guardado por si necesitas aclararlo. Solo desaparece de tus listas."),
    h("button", { type: "button", class: "btn", onClick: (ev) => act(ev.currentTarget, async () => {
      await hideIt();
      toastUndo("Trato oculto.", () => act(null, async () => { await unhideIt(); after(); }));
      after();
    }) }, "Sí, ocultar"),
    h("button", { type: "button", class: "btn", onClick: idle }, "Cancelar"));
  const idle = () => box.replaceChildren(h("button", { type: "button", class: "btn", onClick: ask }, "Ocultar"));
  idle();
  return box;
}
const withHide = (d, node) => {
  const control = hideControl(d, () => api.hideDeal(d.dealId), () => api.unhideDeal(d.dealId), () => go(location.hash));
  return control ? h("div", { class: "pila", style: "gap:var(--esp-2)" }, node, control) : node;
};

// ---- Inicio ----
async function inicio(id) {
  if (!account.signedIn()) return account.guest() ? guestHome(id) : welcome(id);
  loading("Abriendo tu cuenta");
  let me, deals;
  try {
    [me, { deals }] = await Promise.all([api.me(), api.myDeals()]);
  } catch (e) {
    return pageError(id, e);
  }
  account.setName(me.account.displayName);
  await Promise.all(deals.filter((d) => d.state === "Disputed" && d.role === "BUYER").map(async (d) => {
    try {
      d.answered = buyerAnswered(await api.get(d.dealId, sessions.get(d.dealId)?.token));
    } catch {
      d.answered = false;
    }
  }));
  const active = deals.filter((d) => !isClosed(d));
  const mine = active.filter(toca), rest = active.filter((d) => !toca(d));
  const kept = me.stats.protectedAmount;
  const shareLabel = navigator.share ? "Compartir link" : "Copiar link";
  show(id, h("section", { class: "pila", style: "gap:var(--esp-4)" },
    h("h1", { class: "saludo" }, `Hola, ${me.account.displayName}`),
    demoNotice(),
    h("div", { class: "bolsa" },
      B.casilleros("bolsa-pat"),
      h("div", { class: "bolsa-txt" },
        h("span", { class: "etiqueta" }, "Protegido ahora"),
        h("div", { class: "monto" }, formatMxn(kept)),
        h("p", { class: "chico" }, kept === "0.00" ? "No hay dinero guardado. Cuando alguien pague, aquí lo ves." : "Tu dinero está guardado hasta que el trato se cierre.")),
      B.candado("custodia", "bolsa-k"),
      kept === "0.00" ? null : B.sticker("En custodia", "s-custodia2")),
    h("div", { class: "losas" },
      h("a", { class: "losa losa-crear", href: "#/nuevo" },
        B.sobreimpresion("o3"), B.objeto("guitarra", "obj"),
        h("b", {}, "Crear trato"), h("span", { class: "chico" }, "Vende en menos de dos minutos")),
      h("a", { class: "losa losa-hist", href: "#/historial" },
        B.candado("esperando", "obj"),
        h("b", {}, "Historial"), h("span", { class: "chico" }, "Tus tratos cerrados"))),
    h("div", { class: "pila" },
      h("h2", {}, "Te toca a ti"),
      mine.length
        ? listOf(mine.map((d) => toca(d) === SHARE
            ? withHide(d, h("div", { class: "pila" }, tile(d, SHARE, true), shareButton(inviteLink(d.dealId, sessions.get(d.dealId).invite), shareLabel)))
            : withHide(d, tile(d, toca(d), true))))
        : h("p", { class: "aviso aviso-custodia" }, "Nada pendiente. Cuando te toque algo, aparece aquí.")),
    rest.length ? h("div", { class: "pila" }, h("h2", {}, "En marcha"), listOf(rest.map((d) => withHide(d, tile(d, WAITING[d.state]))))) : null,
    deals.length ? null : steps(),
    deals.length ? null : h("a", { class: "btn btn-principal btn-ancho", href: "#/nuevo" }, "Crear trato")));
}

// An Inicio row: the deal in an arch window, pink when you buy and blue when you sell. `urgent` bolds the note.
const tile = (d, note, urgent = false) => {
  const buying = d.role === "BUYER";
  return h("a", { class: `trato trato-fila ${buying ? "t-compra" : "t-vende"}`, href: `#/trato/${d.dealId}` },
    h("div", { class: `arco-foto ${buying ? "" : "azul-b"}`.trim(), "aria-hidden": "true" }, B.candado(faceName(d.status))),
    h("div", { class: "crece" },
      h("div", { class: "titulo" }, d.title),
      h("div", { class: "mono suave" }, buying ? "TÚ COMPRAS" : "TÚ VENDES"),
      note ? h(urgent ? "b" : "div", { class: urgent ? "toca" : "chico" }, note) : null,
      h("div", { class: "estado" }, badge(d.status))),
    h("div", { class: "der" }, h("div", { class: "precio" }, formatMxn(d.amount))));
};

// No account: the deals this browser holds tokens for, as before, plus a way in.
// Hidden deals live in this browser only: `hiddenAt` and `hiddenAtVersion` per deal, and a deal that moved on comes back.
function guestHome(id) {
  const list = h("ul", { class: "lista-tratos", "aria-live": "polite" });
  const hiddenList = h("ul", { class: "lista-tratos" });
  const hiddenBox = h("details", { hidden: true }, h("summary", { class: "chico" }, "Ver tratos ocultos"), hiddenList);
  const repaint = () => guestHome(id);
  const rows = sessions.all().slice(0, 12).map((s) => {
    const hidden = sessions.hidden(s.dealId);
    const row = h("a", { class: "trato-fila", href: `#/trato/${s.dealId}` },
      face("PROPOSED"),
      h("div", { class: "crece" }, h("div", { class: "titulo" }, s.title ?? "Trato"),
        h("div", { class: "mono suave" }, s.role === "BUYER" ? "TÚ COMPRAS" : "TÚ VENDES")),
      h("div", { style: "text-align:right" }, h("div", { style: "font-weight:800;font-size:18px" }, s.amount ? formatMxn(s.amount) : "")));
    const item = h("li", {}, row);
    (hidden ? hiddenList : list).append(item);
    if (hidden) hiddenBox.hidden = false;
    api.get(s.dealId, s.token).then((v) => {
      row.querySelector("img").replaceWith(face(v.status));
      row.lastChild.append(badge(v.status));
      if (hidden && v.version > (s.hiddenAtVersion ?? 0)) { sessions.unhide(s.dealId); return repaint(); } // it changed: back in the list
      const control = hidden
        ? h("button", { type: "button", class: "btn", onClick: () => { sessions.unhide(s.dealId); repaint(); } }, "Mostrar de nuevo")
        : hideControl(v, async () => sessions.hide(s.dealId, v.version), async () => sessions.unhide(s.dealId), repaint);
      if (control) item.append(control);
    }).catch(() => {});
    return row;
  });
  const visible = rows.length - hiddenList.children.length;
  const installButton = h("button", { class: "btn btn-ancho", "data-instalar": "", onClick: install }, "Instalar app");
  installButton.hidden = !installPrompt;
  show(id, h("section", { class: "pila", style: "gap:var(--esp-6)" },
    demoNotice(),
    h("div", { class: "hero" },
      h("h1", {}, "Tu dinero, bien cuidado"),
      h("p", { class: "chico", style: "max-width:250px" }, "Compra y vende entre particulares sin miedo: el dinero queda guardado hasta que el artículo cambia de manos."),
      h("a", { class: "btn", href: "#/nuevo", style: "align-self:flex-start;background:var(--papel);border-color:var(--papel);color:var(--tinta)" }, "Crear trato")),
    installButton,
    visible ? h("div", { class: "pila" }, h("h2", {}, "Tus tratos"), list) : steps(),
    hiddenBox,
    h("div", { class: "tarjeta pila" },
      h("h2", {}, "Guarda tus tratos"),
      h("p", { class: "chico" }, "Con una cuenta ves tu historial en cualquier teléfono."),
      h("a", { class: "btn btn-ancho", href: "#/bienvenida" }, "Entrar o crear cuenta"))));
}

// ---- Historial ----
const MOVE = {
  FUNDING: "Pago recibido y guardado",
  LATE_FUNDS: "Pago tardío, regresa a quien pagó",
  HANDOVER_CONFIRMED: "Liberado a quien vende",
  FUNDING_LAPSED_PARTIAL: "Regresado a quien compra",
  MEETUP_DEADLINE_MISSED: "Regresado a quien compra",
  PAYOUT: "Depositado (simulado)",
  LATE_REFUND: "Pago tardío devuelto",
  DISPUTE_RULING: "Decisión del equipo",
  DISPUTE_LAPSED: "Nadie decidió: regresado a quien compra",
};
function whereMoney(d) {
  const seller = d.role === "SELLER";
  const sum = (reason) => d.movements.filter((m) => m.reason === reason).reduce((n, m) => n + Math.round(Number(m.amount) * 100), 0);
  const arrived = sum("LATE_FUNDS");
  const late = sum("LATE_REFUND") >= arrived
    ? "Llegó un pago después de que el trato terminó y ya se devolvió a quien pagó."
    : "Llegó un pago después de que el trato terminó. Se devuelve solo a quien pagó.";
  const reasons = new Set(d.movements.map((m) => m.reason));
  if (d.state === "Disputed") return "El dinero sigue guardado mientras el equipo revisa.";
  if (reasons.has("DISPUTE_LAPSED")) return "Nadie decidió a tiempo. El dinero regresó a quien compra, como dicen las reglas.";
  if (reasons.has("DISPUTE_RULING")) {
    const toSeller = d.status === "RELEASED" || d.status === "RELEASING";
    if (toSeller) return seller ? "El equipo decidió a tu favor. Recibes tu dinero." : "El equipo decidió liberar el dinero a quien vende.";
    return seller ? "El equipo decidió devolver el dinero a quien compra." : "El equipo decidió devolverte el dinero.";
  }
  switch (d.status) {
    case "FUNDED": return seller ? "El dinero de quien compra está guardado. Es tuyo al entregar." : "Tu dinero está guardado. Nadie lo puede mover.";
    case "RELEASING": return seller ? "Estamos depositando tu dinero." : "Estamos liberando el dinero a quien vende.";
    case "RELEASED": return seller ? "Recibiste tu dinero." : "Quien vende ya recibió su dinero.";
    case "REFUNDING": return seller ? "El trato se canceló. El dinero regresa a quien compra." : "Tu dinero está regresando a ti.";
    case "REFUNDED": return seller ? "El trato se canceló. El dinero regresó a quien compra." : "Tu dinero regresó completo.";
    case "EXPIRED": return arrived ? late : "Nadie pagó. No se movió dinero.";
    case "CANCELLED": return arrived ? `El trato se canceló. ${late}` : "El trato se canceló. No se movió dinero.";
    case "SIGNED": return "Todavía no hay dinero. Falta el pago de quien compra.";
    default: return "Todavía no hay dinero en este trato.";
  }
}
// The arch-window row of one deal: the padlock face for its state, the title, who buys, the state and the amount.
const dealRow = (d, buying) =>
  h("a", { class: "trato trato-fila", href: `#/trato/${d.dealId}` },
    h("div", { class: `arco-foto ${buying ? "" : "azul-b"}`.trim(), "aria-hidden": "true" }, B.candado(faceName(d.status))),
    h("div", { class: "crece" }, h("div", { class: "titulo" }, d.title), h("div", { class: "mono suave" }, buying ? "TÚ COMPRAS" : "TÚ VENDES"), h("div", { class: "estado" }, badge(d.status))),
    h("div", { class: "der" }, h("div", { class: "precio" }, formatMxn(d.amount))));
// One deal as an arch-window card: pink border when you buy, blue when you sell, the state in words.
function historyCard(d) {
  const buying = d.role === "BUYER";
  const moves = d.movements.map((m) => h("li", {}, h("span", {}, MOVE[m.reason] ?? "Movimiento"), h("b", {}, formatMxn(m.amount))));
  return h("article", { class: `tarjeta pila historia ${buying ? "t-compra" : "t-vende"}`, "data-rol": buying ? "compra" : "vende", style: "gap:var(--esp-3)" },
    dealRow(d, buying),
    h("p", { class: "aviso aviso-custodia chico" }, whereMoney(d)),
    h("details", {}, h("summary", { class: "chico" }, `Movimientos (${moves.length})`),
      moves.length ? h("ul", { class: "movimientos" }, moves) : h("p", { class: "chico suave" }, "Sin movimientos todavía.")),
    h("p", { class: "mono suave" }, `Nº ${d.dealId.slice(0, 8).toUpperCase()} · ${new Date(d.linkedAt).toLocaleDateString("es-MX", { day: "numeric", month: "short" })}`));
}
async function historial(id) {
  if (!account.signedIn()) return show(id, gate("Tu historial", "Entra para ver tus tratos y pagos en cualquier teléfono."));
  loading("Abriendo tu historial");
  let deals;
  try {
    ({ deals } = await api.myDeals());
  } catch (e) {
    return pageError(id, e);
  }
  let query = "";
  const list = h("div", { class: "pila", style: "gap:var(--esp-4)", "aria-live": "polite" });
  const search = h("input", { type: "search", id: "buscar", placeholder: "Buscar por nombre del trato", autocomplete: "off" });
  search.addEventListener("input", () => { query = search.value; paint(); });
  const group = (key, title, rows) =>
    h("div", { class: "pila", "data-grupo": key },
      h("h2", {}, title),
      h("ul", { class: "lista-tratos" }, rows.map((d) => h("li", {}, withHide(d, historyCard(d))))));
  function paint() {
    const q = query.trim().toLowerCase();
    const rows = deals.filter((d) => d.title.toLowerCase().includes(q));
    const open = rows.filter((d) => !isClosed(d)), done = rows.filter(isClosed);
    const none = q ? "No hay tratos con ese nombre." : "Todavía no tienes tratos. Cuando crees uno, aparece aquí.";
    list.replaceChildren(...(rows.length ? [open.length ? group("en-marcha", "En marcha", open) : null, done.length ? group("terminados", "Terminados", done) : null].filter(Boolean)
      : [h("p", { class: "suave" }, none)]));
  }
  paint();
  show(id, h("section", { class: "pila", style: "gap:var(--esp-4)" },
    h("h1", {}, "Historial"),
    h("div", { class: "campo" }, h("label", { for: "buscar", class: "lbl" }, "Buscar"), search),
    list,
    hiddenDeals()));
}

// The end of Historial: hidden deals are only a tap away, and each one can come back.
function hiddenDeals() {
  const out = h("ul", { class: "lista-tratos", "aria-live": "polite" });
  const open = h("button", { type: "button", class: "btn btn-ancho", onClick: (ev) => act(ev.currentTarget, async () => {
    const { deals } = await api.myDeals(true);
    open.hidden = true;
    out.replaceChildren(...(deals.length ? deals.map((d) => h("li", { class: "pila", style: "gap:var(--esp-2)" }, historyCard(d),
      h("button", { type: "button", class: "btn", onClick: (ev2) => act(ev2.currentTarget, async () => { await api.unhideDeal(d.dealId); go(location.hash); }) }, "Mostrar de nuevo")))
      : [h("li", { class: "suave" }, "No tienes tratos ocultos.")]));
  }) }, "Ver tratos ocultos");
  return h("div", { class: "pila" }, open, out);
}

// ---- Cuenta ----
// A passkey account adds an email and a password, or an account replaces its email (`change`). Both ask for a
// proof first. A change then waits for the link sent to the current address, unless a passkey older than that
// email proved it: then the code goes straight to the new address.
function addEmailCard(me, change = false) {
  const mail = field("correo", change ? "Correo nuevo" : "Correo", { type: "email", autocomplete: "email", inputmode: "email" });
  const pass = field("clave", change ? "Contraseña nueva" : "Contraseña", { type: "password", autocomplete: "new-password" });
  const err = h("p", { class: "error", role: "alert" });
  const boxes = codeBoxes();
  const next = h("button", { class: "btn btn-ancho", type: "submit" }, change ? "Cambiar correo" : "Agregar correo");
  const confirm = h("button", { class: "btn btn-principal btn-ancho", type: "button" }, "Confirmar correo");
  const sent = h("div", { class: "pila", hidden: true }, h("p", { class: "chico" }, "Te mandamos un código de 6 números al correo nuevo. Escríbelo aquí."), boxes.el, confirm);
  const step = h("div", { class: "pila" });
  const addr = () => mail.querySelector("input").value.trim();
  let pendingId = "";
  const cancel = h("button", { class: "enlace", type: "button", hidden: true }, "Cancelar cambio");
  let waitingFor = "";
  cancel.addEventListener("click", () => {
    route();
    toast(waitingFor === "code"
      ? "Cancelamos el cambio. El código que te mandamos deja de servir en 10 minutos."
      : "Cancelamos el cambio. El enlace que te mandamos deja de servir en una hora.");
  });
  const form = h("form", { class: "pila", novalidate: true }, mail, pass,
    h("p", { class: "ayuda" }, change ? "Tu correo y contraseña de ahora dejan de servir al confirmar el nuevo." : "Para entrar sin huella. Mínimo 10 caracteres."), err, next);
  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    err.textContent = "";
    if (!addr() || !pass.querySelector("input").value) return (err.textContent = "Escribe el correo y la contraseña.");
    next.hidden = true;
    step.replaceChildren(proofPanel(me, change ? "Cambiar correo" : "Agregar correo", async (proof) => {
      const r = await (change ? api.changeEmail : api.addEmail)(addr(), pass.querySelector("input").value, proof);
      form.hidden = true;
      cancel.hidden = false;
      if (!r.pendingId) return waitingFor = "link", step.replaceChildren(mailboxNote(me.account.email, "confirmar el cambio", " Luego te pedimos el código que llegue al correo nuevo."));
      ({ pendingId } = r);
      waitingFor = "code";
      step.replaceChildren();
      sent.hidden = false;
      boxes.focus();
    }));
  });
  confirm.addEventListener("click", async () => {
    confirm.disabled = true;
    try {
      const r = await api.emailVerify(addr(), pendingId, boxes.value());
      account.signIn(r.session, r.account.displayName);
      toast(change ? "Listo. Tu correo nuevo ya quedó." : "Listo. Ya puedes entrar con tu correo.");
      route();
    } catch (e) {
      err.textContent = authMessage(e);
      confirm.disabled = false;
    }
  });
  return h("div", { class: "pila" }, change ? null : h("h3", {}, "Correo y contraseña"), form, step, err, sent, change ? cancel : null);
}

// The link mailed to the current address: removes the email, or sends the code to the new one.
function confirmarCorreo(id, token) {
  drawTabs(null);
  const err = h("p", { class: "error", role: "alert" });
  const go = h("button", { class: "btn btn-principal btn-ancho", type: "button" }, "Confirmar cambio");
  const body = h("div", { class: "pila" }, h("p", { class: "chico" }, "Confirma el cambio de correo que pediste en tu cuenta. Si pediste quitarlo, también quitamos los accesos con huella que se agregaron después de ese correo. Si no lo pediste, no toques nada y cambia tu contraseña."), err, go);
  go.addEventListener("click", async () => {
    err.textContent = "";
    go.disabled = true;
    try {
      const r = await api.emailConfirm(token);
      if (r.pendingId) {
        returnTo = "#/cuenta";
        return revisaCorreo(id, { email: r.email, pendingId: r.pendingId });
      }
      account.clear(); // removing the email signed out every phone
      body.replaceChildren(h("p", { class: "aviso aviso-custodia" }, "Listo. Quitamos tu correo, su contraseña y los accesos agregados después de él. Entra con tu huella."),
        h("a", { class: "btn btn-principal btn-ancho", href: "#/bienvenida" }, "Entrar"));
    } catch (e) {
      err.textContent = authMessage(e);
      go.disabled = false;
    }
  });
  show(id, h("section", { class: "pila", style: "gap:var(--esp-6)" }, h("h1", {}, "Confirma tu correo"), body));
}

async function cuenta(id) {
  if (!account.signedIn()) return show(id, gate("Tu cuenta", "Crea una cuenta para ver tus tratos en cualquier teléfono."));
  loading("Abriendo tu cuenta");
  let me, deals, devices;
  try {
    [me, { deals }, { devices }] = await Promise.all([api.me(), api.myDeals(), api.devices()]);
  } catch (e) {
    return pageError(id, e);
  }
  const config = await getConfig();
  const name = h("input", { id: "nombre", maxlength: "40", value: me.account.displayName, autocomplete: "nickname" });
  const save = h("button", { class: "btn btn-ancho", type: "submit" }, "Guardar nombre");
  const form = h("form", { class: "pila", novalidate: true },
    h("div", { class: "campo" }, h("label", { for: "nombre" }, "Tu nombre"), name), save);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const n = name.value.trim();
    if (!n) return toast("Escribe cómo te llamas.");
    save.disabled = true;
    try {
      await api.rename(n);
      account.setName(n);
      toast("Listo, ya te llamamos así.");
    } catch (ex) {
      toast(ex instanceof ApiError ? explain(ex) : "No pudimos guardar el nombre. Inténtalo de nuevo.");
    }
    save.disabled = false;
  });
  const addPhone = h("button", { class: "btn btn-ancho" }, "Agregar este teléfono");
  addPhone.addEventListener("click", () => addPhone.replaceWith(proofPanel(me, "Agregar este teléfono", async (proof) => {
    await passkeys.addDevice(proof);
    route();
    toast("Listo. Este teléfono ya puede entrar a tu cuenta.");
  })));
  // "Quitar" opens the proof right under it. A removal that needs the mailbox says so and changes nothing yet.
  const removeButton = (label, remove, done, holder) => {
    const b = h("button", { class: "enlace", type: "button" }, label);
    b.addEventListener("click", () => {
      b.disabled = true;
      holder.replaceChildren(proofPanel(me, label, async (proof) => {
        const r = await remove(proof).catch((e) => {
          // LAST_ACCESS is the answer to read now: an older toast next to it would contradict it
          if (e instanceof ApiError && e.code === "LAST_ACCESS") document.getElementById("toast").hidden = true;
          throw e;
        });
        if (!r.session) return holder.replaceChildren(mailboxNote(me.account.email, "quitarlo"));
        account.signIn(r.session, r.account.displayName);
        toast(done);
        route();
      }));
    });
    return b;
  };
  const since = (c) => (c.createdAt ? `Desde ${new Date(c.createdAt * 1000).toLocaleDateString("es-MX")}` : "Huella o cara");
  const changeMail = h("button", { class: "enlace", type: "button" }, "Cambiar correo");
  const confirmed = me.account.emailAt ? `Confirmado el ${new Date(me.account.emailAt).toLocaleDateString("es-MX")}` : "Confirmado";
  const mailStep = h("div", { class: "pila" });
  const mailCard = me.account.email
    ? h("div", { class: "pila" }, h("h3", {}, "Correo y contraseña"),
        h("ul", { class: "movimientos" }, h("li", {}, h("span", {}, me.account.email), h("span", { class: "suave" }, confirmed))),
        h("div", { style: "display:flex;gap:var(--esp-6)" }, changeMail,
          !me.account.canRemoveEmail ? null : removeButton("Quitar correo", (proof) => api.removeEmail(proof), "Listo. Quitamos tu correo, su contraseña y los accesos agregados después de él, y cerramos tu sesión en los demás teléfonos.", mailStep)),
        mailStep,
        me.account.canRemoveEmail
          ? h("p", { class: "chico" }, "Cambiarlo o quitarlo se confirma desde ese correo, con un enlace que te mandamos. Quitarlo también quita los accesos con huella que se agregaron después de ese correo.")
          : h("p", { class: "chico", id: "sin-quitar-correo" }, "Este correo es tu forma de recuperar la cuenta, así que no se puede quitar. Si quieres usar otro, usa “Cambiar correo”."))
    : addEmailCard(me);
  changeMail.addEventListener("click", () => { changeMail.replaceWith(h("span")); mailStep.replaceChildren(addEmailCard(me, true)); });
  const out = h("button", { class: "btn btn-ancho" }, "Cerrar sesión");
  out.addEventListener("click", async () => {
    out.disabled = true;
    await api.logout().catch(() => {});
    account.clear();
    go("#/bienvenida");
  });
  const done = deals.filter((d) => d.status === "RELEASED" && !d.disputed).length;
  const help = (q, a) => h("details", { class: "pregunta" }, h("summary", {}, q), h("p", { class: "chico" }, a));
  const stale = Boolean(config.privacyVersion) && me.profile.privacy?.version !== config.privacyVersion;
  show(id, h("section", { class: "pila", style: "gap:var(--esp-4)" },
    h("div", { class: "perfil-cab" },
      h("div", { class: "arco-foto grande", "aria-hidden": "true" }, B.candado("logo")),
      h("div", { class: "crece" },
        h("h1", {}, me.account.displayName),
        h("span", { class: "sticker rep etiqueta", id: "reputacion-etiqueta" }, `${done} ${done === 1 ? "trato sin disputa" : "tratos sin disputa"}`))),
    stale ? privacyCard(me, config.privacyVersion) : null,
    h("div", { class: "acordeon" },
      section("perfil", ICONS.persona, "i-rosa", "Perfil", "Tu nombre, tu celular y tu CLABE",
        h("div", { class: "pila" }, form), profileBlock(me, config.privacyVersion)),
      section("seguridad", ICONS.candado, "i-azul", "Seguridad y acceso", "Correo, contraseña y huella",
        mailCard,
        h("h3", {}, "Accesos con huella"),
        h("p", { class: "chico suave" }, "Si ves un acceso que no reconoces, quítalo. Cambiar tu contraseña por correo quita los que se agregaron después de ese correo."),
        h("ul", { class: "movimientos" }, devices.map((c, i) => {
          const step = h("div", { class: "pila" });
          return h("li", { class: "pila" }, h("div", { style: "display:flex;justify-content:space-between;gap:var(--esp-4)" },
            h("span", {}, `Acceso ${i + 1}`), h("span", { class: "suave" }, since(c)),
            removeButton("Quitar", (proof) => api.removeDevice(c.id, proof), "Listo. Quitamos ese acceso y cerramos tu sesión en los demás teléfonos.", step)), step);
        })),
        passkeysSupported() ? addPhone : h("p", { class: "chico suave" }, "Este navegador no puede agregar accesos.")),
      section("tratos", ICONS.hoja, "i-trato", "Tratos", "Tu reputación y tu historial",
        h("span", { class: "etiqueta suave" }, "Tu reputación"),
        h("div", { class: "monto", id: "reputacion" }, String(done)),
        h("p", { class: "chico" }, done === 1 ? "trato cerrado sin disputa" : "tratos cerrados sin disputa"),
        h("a", { class: "btn btn-ancho", href: "#/historial" }, "Ver historial"),
        hiddenDeals()),
      section("avisos", ICONS.campana, "i-nar", "Avisos", "Lo que te llega y a dónde",
        me.account.email
          ? h("p", { class: "chico", id: "avisos-correo" }, `Te escribimos a ${me.account.email} cuando te toca actuar en un trato, cuando entra un pago y cuando cambia tu acceso o tu CLABE. Por ahora no hay avisos que apagar.`)
          : h("p", { class: "chico", id: "avisos-correo" }, "Tu cuenta no tiene correo, así que no te mandamos avisos. Agrega uno en Seguridad y acceso para recibirlos."),
        config.demo
          ? h("p", { class: "aviso aviso-alerta", id: "aviso-dinero" }, h("b", {}, "Demo del hackatón. "),
              "Los cobros CoDi son reales: usa montos pequeños. La liberación del dinero es simulada: la transferencia de salida la hace una persona.")
          : h("p", { class: "aviso aviso-alerta", id: "aviso-dinero" }, h("b", {}, "Dinero simulado. "),
              "Esta es una versión de prueba: el dinero en custodia es simulado y no se mueve dinero real de nadie.")),
      me.account.mediator
        ? section("mediacion", ICONS.balanza, "i-trato", "Mediación", "Solo para mediadores",
            h("p", { class: "chico" }, "Eres parte del equipo que decide las disputas."),
            h("a", { class: "btn btn-ancho", id: "ir-mediacion", href: "#/mediacion" }, "Abrir Mediación"))
        : null,
      section("ayuda", ICONS.ayuda, "i-amar", "Ayuda y legal", "Dudas, recorrido y privacidad",
        h("button", { class: "btn btn-ancho", type: "button", id: "ver-recorrido", onClick: () => { tourBack = "#/cuenta"; go("#/recorrido"); } }, "Ver el recorrido otra vez"),
        h("a", { class: "btn btn-ancho", id: "ir-privacidad", href: "#/privacidad" }, "Aviso de privacidad"),
        h("div", { class: "pila" }, h("h3", {}, "Cómo funciona"),
          help("¿Quién puede ver mi trato?", "Solo quien vende, quien compra y las cuentas ligadas a ellos. Una invitación sirve una sola vez."),
          help("¿Y si cambio de teléfono?", "Entra con “Iniciar sesión”, con tu correo y contraseña o con tu huella. Tus tratos te siguen a cualquier teléfono."),
          help("¿Cuándo regresa mi dinero?", "Si no se ven antes del plazo, el dinero regresa completo a quien compra.")))),
    out));
}

const ICONS = {
  persona: "M4 21c0-4.4 3.6-7 8-7s8 2.6 8 7M12 4a4 4 0 100 8 4 4 0 000-8z",
  candado: "M7 11V8a5 5 0 0110 0v3M5 11h14v9H5z",
  hoja: "M6 3h9l4 4v14H6zM9 12h7M9 16h7",
  campana: "M6 17v-6a6 6 0 0112 0v6l2 2H4zM10 21h4",
  balanza: "M12 3v18M5 7h14M5 7l-3 7h6zM19 7l-3 7h6z",
  ayuda: "M12 3a9 9 0 100 18 9 9 0 000-18zM9.5 9.5a2.5 2.5 0 112.5 2.5V14M12 17v.5",
};

// Cuenta opens and closes by sections, like a settings list. What is open survives a repaint of the page, not a visit elsewhere.
const openSections = new Set();
function section(key, icon, color, title, subtitle, ...body) {
  const box = h("details", { class: "sec", "data-sec": key },
    h("summary", {}, h("span", { class: `ico ${color}` }, B.icono(icon)), h("span", { class: "t" }, h("b", {}, title), h("small", {}, subtitle))),
    h("div", { class: "dentro pila" }, ...body));
  box.open = openSections.has(key);
  box.addEventListener("toggle", () => (box.open ? openSections.add(key) : openSections.delete(key)));
  return box;
}

const whenOf = (ms) => new Date(ms).toLocaleDateString("es-MX", { day: "numeric", month: "long", year: "numeric" });
const failure = (e) => (e instanceof ApiError ? explain(e) : passkeyMessage(e));

// A passkey account that has not accepted the current notice, or an older account that never did.
function privacyCard(me, version) {
  const err = h("p", { class: "error", role: "alert" });
  const accept = h("button", { class: "btn btn-principal btn-ancho", type: "button", id: "aceptar-privacidad" }, "Aceptar el aviso");
  accept.addEventListener("click", async () => {
    err.textContent = "";
    accept.disabled = true;
    try {
      await api.acceptPrivacy(version);
      toast("Listo, quedó registrado que aceptaste el aviso.");
      route();
    } catch (e) {
      err.textContent = failure(e);
      accept.disabled = false;
    }
  });
  return h("div", { class: "tarjeta pila", id: "tarjeta-privacidad" },
    h("h2", {}, me.profile.privacy ? "Cambió el aviso de privacidad" : "Falta tu aviso de privacidad"),
    h("p", { class: "chico" }, "Es corto y dice qué datos guardamos y para qué. Léelo y, si estás de acuerdo, acéptalo. Puedes seguir usando la app mientras tanto."),
    h("a", { class: "btn btn-ancho", href: "#/privacidad" }, "Leer el aviso"), err, accept);
}

// Perfil: legal name, phone (never verified), payout CLABE as its bank and last 4 digits, and the notice's status.
function profileBlock(me, version) {
  const { profile } = me;
  const legal = field("nombre-legal", "Nombre completo (como en tu identificación)", { maxlength: "120", value: profile.legalName ?? "", autocomplete: "name" });
  const phone = field("telefono", "Celular (10 números)", { type: "tel", inputmode: "tel", value: profile.phone?.number ?? "", autocomplete: "tel-national" });
  const err = h("p", { class: "error", role: "alert" });
  const save = h("button", { class: "btn btn-ancho", type: "submit" }, "Guardar mis datos");
  const val = (f) => f.querySelector("input").value.trim();
  const form = h("form", { class: "pila", novalidate: true }, legal, phone,
    h("p", { class: "chico suave", id: "telefono-estado" }, profile.phone ? "Celular sin verificar. Lo guardamos tal cual lo escribiste." : "Es opcional. No lo verificamos todavía."),
    err, save);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    err.textContent = "";
    if (!val(legal)) return (err.textContent = "Escribe tu nombre completo, como aparece en tu identificación.");
    save.disabled = true;
    try {
      await api.setProfile(val(legal), val(phone));
      toast("Listo, guardamos tus datos.");
      route();
    } catch (ex) {
      err.textContent = failure(ex);
      save.disabled = false;
    }
  });

  const clabeBox = h("div", { class: "pila" });
  const done = (text) => { toast(text); route(); };
  const idle = () => {
    const change = h("button", { class: "btn btn-ancho", type: "button", id: "clabe-editar" }, profile.clabe ? "Cambiar CLABE" : "Agregar CLABE");
    change.addEventListener("click", ask);
    const drop = profile.clabe ? h("button", { class: "enlace", type: "button", id: "clabe-quitar" }, "Quitar CLABE") : null;
    drop?.addEventListener("click", () => {
      drop.disabled = true;
      clabeBox.append(proofPanel(me, "Quitar CLABE", async (proof) => {
        await api.removePayout(proof);
        done("Listo, quitamos tu CLABE.");
      }));
    });
    clabeBox.replaceChildren(...[
      profile.clabe
        ? h("p", { id: "clabe-actual" }, h("b", {}, profile.clabe.bank), ` · termina en ${profile.clabe.last4}`)
        : h("p", { class: "chico suave", id: "clabe-actual" }, "Todavía no guardas una CLABE para cobrar."),
      change, drop].filter(Boolean));
  };
  const ask = () => {
    const clabe = field("clabe", "CLABE de 18 números", { inputmode: "numeric", maxlength: "22", autocomplete: "off" });
    const step = h("div", { class: "pila" });
    const next = h("button", { class: "btn btn-ancho", type: "submit" }, "Continuar");
    const cancel = h("button", { class: "enlace", type: "button" }, "Cancelar");
    cancel.addEventListener("click", idle);
    const form2 = h("form", { class: "pila", novalidate: true }, clabe,
      h("p", { class: "chico suave" }, "Aquí te depositamos cuando vendes. Solo guardamos el banco y los últimos 4 números a la vista, y te pedimos tu contraseña o tu huella para cambiarla."), next, cancel);
    form2.addEventListener("submit", (e) => {
      e.preventDefault();
      const digits = val(clabe).replace(/[\s-]/g, "");
      if (!digits) return step.replaceChildren(h("p", { class: "error", role: "alert" }, "Escribe tu CLABE: son 18 números."));
      next.hidden = true;
      step.replaceChildren(proofPanel(me, "Guardar CLABE", async (proof) => {
        await api.setPayout(val(clabe).replace(/[\s-]/g, ""), proof);
        done(profile.clabe ? "Listo, cambiamos tu CLABE." : "Listo, guardamos tu CLABE.");
      }));
    });
    clabeBox.replaceChildren(form2, step);
    clabe.querySelector("input").focus();
  };
  idle();

  const notice = noticeStatus(profile, version);
  return h("div", { class: "pila" },
    h("h3", {}, "Datos para cobrar y para tu contrato"), form,
    h("h3", {}, "CLABE para cobrar"), clabeBox,
    h("h3", {}, "Aviso de privacidad"),
    h("p", { class: "chico", id: "privacidad-estado" }, notice),
    h("a", { class: "enlace", href: "#/privacidad" }, "Leer el aviso"));
}
const noticeStatus = (profile, version) =>
  profile.privacy
    ? `Aceptado el ${whenOf(profile.privacy.at)} (versión ${profile.privacy.version})${version && profile.privacy.version !== version ? ". Cambió: acepta la versión nueva." : "."}`
    : "Todavía no lo aceptas.";

// ---- Aviso de privacidad ----
// A simplified notice under the 2025 Ley Federal de Protección de Datos Personales en Posesión de los Particulares
// (arts. 14 a 16). The version and the contact come from config.json, so a deploy can change them without this file.
async function privacidad(id) {
  const { privacyVersion, contactEmail } = await getConfig();
  const item = (...text) => h("li", {}, ...text);
  show(id, h("article", { class: "pila aviso-privacidad", style: "gap:var(--esp-4)" },
    h("a", { class: "enlace", style: "align-self:flex-start", href: account.signedIn() ? "#/cuenta" : "#/bienvenida" }, "Volver"),
    h("h1", {}, "Aviso de privacidad"),
    privacyVersion ? h("p", { class: "etiqueta suave", id: "privacidad-version" }, `Versión ${privacyVersion}`) : null,
    h("p", { class: "linea-1" }, "Versión corta, en palabras simples, conforme a los artículos 14 a 16 de la Ley Federal de Protección de Datos Personales en Posesión de los Particulares (2025)."),
    h("h2", {}, "Quién es responsable"),
    h("p", {}, "Equipo TratoSeguro CoDi, proyecto académico."),
    contactEmail ? h("p", { id: "privacidad-contacto" }, "Escríbenos a ", h("a", { href: `mailto:${contactEmail}` }, contactEmail), "."): null,
    h("h2", {}, "Qué datos guardamos"),
    h("ul", { class: "vinetas" },
      item("Tu nombre para mostrar y tu correo."),
      item("Tu celular y tu nombre completo, si los escribes en Cuenta."),
      item("Tu CLABE para cobrar, si la agregas. En pantalla solo ves el banco y los últimos 4 números."),
      item("Las llaves públicas de tus accesos con huella o cara. Nunca tu huella ni tu cara."),
      item("Los datos de tus tratos: título, precio, quién participa, firmas, pagos y movimientos."),
      item("Las fotos del artículo que subes."),
      item("Al firmar un contrato: el nombre que escribes, tu dirección IP y el dispositivo desde el que firmas.")),
    h("h2", {}, "Para qué los usamos"),
    h("ul", { class: "vinetas" },
      item("Para crear y operar tus tratos y cuidar el dinero en custodia."),
      item("Para que tengas cuenta, entres con seguridad y recuperes tu acceso."),
      item("Para avisarte por correo de lo que pasa en tus tratos."),
      item("Para depositarte cuando vendes, si guardaste una CLABE."),
      item("Para revisar una disputa con las fotos, las firmas y los movimientos del trato.")),
    h("p", { class: "chico suave" }, "No usamos tus datos para publicidad ni los vendemos."),
    h("h2", {}, "Con quién los compartimos"),
    h("p", {}, "Hoy con nadie: no transferimos tus datos a terceros. Si una operación real requiere un socio regulado, lo nombraremos aquí antes de compartir cualquier dato, y te pediremos aceptar de nuevo."),
    h("h2", {}, "Cómo ejercer tus derechos ARCO"),
    h("p", {}, "Tienes derecho a acceder a tus datos, rectificarlos, cancelarlos u oponerte a su uso. Puedes corregir tu nombre, celular y CLABE tú mismo en Cuenta, en Perfil."),
    contactEmail
      ? h("p", {}, "Para lo demás, escribe a ", h("a", { href: `mailto:${contactEmail}` }, contactEmail), " desde el correo de tu cuenta, di qué derecho quieres ejercer y qué dato es. Respondemos en un plazo máximo de 20 días hábiles.")
      : h("p", {}, "Para lo demás, pídelo al equipo del proyecto desde el correo de tu cuenta, diciendo qué derecho quieres ejercer y qué dato es."),
    h("h2", {}, "Cómo te avisamos de cambios"),
    h("p", {}, "Si cambia este aviso, sube su versión y la app te muestra un aviso en Cuenta para que lo leas y lo aceptes otra vez. Mientras tanto puedes seguir usando la app.")));
}

// Offered to a buyer who joined from an invite without an account.
function saveOffer(dealId) {
  const card = h("div", { class: "tarjeta pila" },
    h("h2", {}, "Guarda este trato en tu cuenta"),
    h("p", { class: "chico" }, "Así lo ves en cualquier teléfono, aunque pierdas este enlace."),
    h("a", { class: "btn btn-principal btn-ancho", href: "#/bienvenida", onClick: () => { returnTo = `#/trato/${dealId}`; } }, "Guardar en mi cuenta"),
    h("button", { class: "enlace", onClick: () => { sessions.save(dealId, { noOffer: true }); card.remove(); } }, "Ahora no"));
  return card;
}

// ---- Crear trato: first pick what is sold (the cards come from the API), then the guided form of that template ----
const ART = { ELECTRONICS: "cel", TICKETS: "boleto", BICYCLES: "bici", GENERAL: "caja" };
const ABOUT = {
  ELECTRONICS: "Celular, consola, laptop",
  TICKETS: "Conciertos, partidos, eventos",
  BICYCLES: "De ruta, de montaña, urbana",
  GENERAL: "Instrumentos, muebles, lo que sea",
};
const slugOf = (category) => category.toLowerCase();
const longDay = (iso) => new Date(`${iso}T12:00:00Z`).toLocaleDateString("es-MX", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });

// One Spanish line per refusal code: what happened and what to do.
function fieldMessage(code, spec, bounds) {
  const limit = spec?.maxLength ?? 0;
  const lines = {
    REQUIRED: "Falta este dato. Escríbelo para seguir.",
    NOT_TEXT: "Quita los símbolos especiales. Usa solo letras, números y signos comunes.",
    TOO_LONG: `Es muy largo. Usa máximo ${limit} caracteres.`,
    HAS_LINK: "Quita la dirección web o el correo; el contrato no puede llevar enlaces.",
    NOT_AN_OPTION: "Elige una de las opciones de la lista.",
    NOT_A_NUMBER: "Escribe solo números, sin letras ni signos.",
    BAD_DATE: "Esa fecha no existe. Elígela del calendario.",
    BAD_TIME: "Escribe la hora así: 18:00.",
    IMEI_CHECK: "Ese IMEI no es válido. Revísalo dígito por dígito; marca *#06# para verlo otra vez.",
    BAD_SERIAL: "El número de serie lleva de 4 a 30 letras y números. Revísalo.",
    UNKNOWN_FIELD: "Este dato no va en este contrato. Quítalo.",
    TITLE_INVALID: "Escribe qué vendes con letras y números, sin enlaces, correos ni símbolos especiales. Máximo 80 caracteres.",
  };
  if (code === "OUT_OF_RANGE") {
    if (spec?.kind === "INT") return `Escribe un número de ${spec.min} a ${spec.max}.`;
    const last = spec?.key === "meet_date" ? bounds.meetBy : null;
    return last ? `Elige una fecha entre ${longDay(bounds.today)} y ${longDay(last)}.` : `Elige una fecha de ${longDay(bounds.today)} en adelante.`;
  }
  return lines[code] ?? "Revisa este dato.";
}

function pickCategory(id) {
  loading("Abriendo las opciones");
  api.templates().then((data) => {
    const card = (t) =>
      h("a", { class: `elige elige-${slugOf(t.category)}`, href: `#/nuevo/${slugOf(t.category)}` },
        h("div", { class: "elige-arte", "aria-hidden": "true" },
          h("div", { class: "arco-foto grande" }, B.objeto(ART[t.category] ?? "caja")),
          B.candado("custodia", "elige-k")),
        h("b", {}, t.label), h("span", { class: "chico suave" }, ABOUT[t.category] ?? ""));
    show(id, h("section", { class: "pila", style: "gap:var(--esp-6)" },
      h("div", { class: "pila" }, h("h1", {}, "¿Qué vendes?"),
        h("p", { class: "suave" }, "Elige y te hacemos las preguntas justas. Con tus respuestas armamos el contrato.")),
      h("div", { class: "elige-lista" }, data.templates.map(card))));
  }).catch((e) => pageError(id, e));
}

function create(id, slug) {
  if (!slug) return pickCategory(id);
  loading("Abriendo el formulario");
  api.templates().then((data) => {
    const t = data.templates.find((x) => slugOf(x.category) === slug);
    if (!t) return go("#/nuevo");
    show(id, createForm(t, data));
  }).catch((e) => pageError(id, e));
}

const MEET = new Set(["meet_place", "meet_date", "meet_time", "inspect_minutes"]);
function fieldInput(spec, bounds) {
  const common = { id: `f-${spec.key}`, name: spec.key, "aria-describedby": `ayuda-${spec.key} e-${spec.key}` };
  switch (spec.kind) {
    case "CHOICE": {
      const pick = h("select", common, h("option", { value: "" }, spec.required ? "Elige una opción" : "Sin indicar"),
        spec.options.map((o) => h("option", { value: o.value }, o.label)));
      return pick;
    }
    case "INT": return h("input", { ...common, inputmode: "numeric", autocomplete: "off", placeholder: `${spec.min} a ${spec.max}` });
    case "DATE": return h("input", { ...common, type: "date", min: bounds.today, max: spec.key === "meet_date" ? bounds.meetBy : null });
    case "TIME": return h("input", { ...common, type: "time" });
    case "IMEI_OR_SERIAL":
    case "SERIAL": return h("input", { ...common, maxlength: "40", autocomplete: "off", autocapitalize: "characters", spellcheck: "false" });
    default: return h("input", { ...common, maxlength: spec.maxLength ? String(spec.maxLength) : null, autocomplete: "off" });
  }
}
const fieldBlock = (spec, input) =>
  h("div", { class: "campo" },
    h("label", { for: `f-${spec.key}` }, spec.label, spec.required ? null : h("span", { class: "suave" }, " (opcional)")),
    input,
    spec.help ? h("p", { class: "ayuda", id: `ayuda-${spec.key}` }, spec.help) : null,
    h("p", { class: "error", id: `e-${spec.key}`, role: "alert" }));

function createForm(t, bounds) {
  const specs = t.fields;
  const inputs = new Map(specs.map((s) => [s.key, fieldInput(s, bounds)]));
  const blocks = (list) => list.map((s) => fieldBlock(s, inputs.get(s.key)));
  const required = specs.filter((s) => s.required);
  const extra = specs.filter((s) => !s.required && !MEET.has(s.key));
  const meet = specs.filter((s) => MEET.has(s.key) && !s.required);
  const title = t.askTitle ? h("input", { id: "titulo", maxlength: "80", placeholder: t.category === "BICYCLES" ? "Bici de montaña rodada 29" : "Guitarra Yamaha", autocomplete: "off", required: true, "aria-describedby": "e-titulo" }) : null;
  const amount = h("input", { id: "monto", class: "precio", inputmode: "decimal", placeholder: "$0.00", autocomplete: "off", required: true });
  const err = h("p", { class: "error", role: "alert", id: "error-form" });
  const photos = photoPicker();
  const go = h("button", { class: "btn btn-principal btn-ancho", type: "submit" }, "Crear trato");
  const showErrors = (codes, titleCode) => {
    let first = null;
    const set = (key, text, input) => {
      const slot = document.getElementById(`e-${key}`);
      if (slot) slot.textContent = text;
      if (text && !first) first = input;
    };
    set("titulo", titleCode ? fieldMessage(titleCode, null, bounds) : "", title);
    for (const s of specs) set(s.key, codes[s.key] ? fieldMessage(codes[s.key], s, bounds) : "", inputs.get(s.key));
    return first;
  };
  const form = h("form", { class: "pila", style: "gap:var(--esp-6)", novalidate: true },
    h("div", { class: "pila" },
      h("a", { class: "enlace", href: "#/nuevo" }, "Cambiar lo que vendes"),
      h("div", { class: "elige-cab" }, h("div", { class: "arco-foto azul-b", "aria-hidden": "true" }, B.objeto(ART[t.category] ?? "caja")),
        h("h1", {}, t.label)),
      h("p", { class: "suave" }, "En menos de dos minutos quien compra recibe tu invitación.")),
    title ? h("div", { class: "campo" }, h("label", { for: "titulo" }, "¿Qué vendes?"), title, h("p", { class: "error", id: "e-titulo", role: "alert" })) : null,
    ...blocks(required),
    h("div", { class: "campo" }, h("label", { for: "monto" }, "Precio"), amount,
      h("p", { class: "ayuda", id: "monto-lee", "aria-live": "polite" }, "El precio en pesos que pagará quien compra.")),
    photos.el,
    extra.length ? h("div", { class: "pila" }, h("h2", {}, "Más detalles (opcional)"), ...blocks(extra)) : null,
    meet.length ? h("div", { class: "pila" }, h("h2", {}, "El encuentro (opcional)"),
      h("p", { class: "ayuda" }, "Si ya lo acordaron, queda escrito en el contrato. Si no, lo acuerdan entre ustedes."), ...blocks(meet)) : null,
    h("div", { class: "pila" }, h("span", { class: "lbl" }, "Entrega"),
      h("div", { class: "aviso aviso-vendedor" }, h("b", {}, "En persona con QR. "),
        "Quien compra revisa el artículo y te muestra un QR; al escanearlo recibes tu dinero.")),
    err, go);
  let confirmed = null; // the amount the person already confirmed after a comma was read
  const reads = form.querySelector("#monto-lee");
  const readsBase = reads.textContent;
  let readsDefault = readsBase;
  const showCap = () => {
    if (!maxAmount) return;
    readsDefault = `${readsBase} Máximo ${formatMxn(maxAmount)} por trato.`;
    if (!amount.value.trim()) reads.textContent = readsDefault;
  };
  getConfig().then((c) => { maxAmount = maxAmount ?? c.maxAmount; showCap(); });
  amount.addEventListener("input", () => {
    form.querySelector("#confirma-precio")?.remove();
    go.hidden = false;
    confirmed = null;
    const p = amount.value.trim() ? parseAmount(amount.value) : null;
    reads.textContent = !p ? readsDefault : p.amount ? `Se cobrarán ${formatMxn(p.amount)} pesos.` : p.hint;
  });
  // Only what was filled goes out: an untouched optional input is not an error. Whole numbers go as numbers.
  const typed = () => {
    const out = {};
    for (const s of specs) {
      const v = inputs.get(s.key).value.trim();
      if (v) out[s.key] = s.kind === "INT" && /^\d{1,9}$/.test(v) ? Number(v) : v;
    }
    return out;
  };
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (go.disabled) return;
    const p = parseAmount(amount.value);
    const a = p.amount;
    err.textContent = "";
    showErrors({}, null);
    if (title && title.value.trim().length < 3) return (err.textContent = "Escribe qué vendes, por ejemplo “iPhone 13 de 128 GB”."), title.focus();
    if (!a) return (err.textContent = p.hint), amount.focus();
    if (Number(a) <= 0) return (err.textContent = "El precio tiene que ser mayor a cero, por ejemplo 4300 o 0.01."), amount.focus();
    if (maxAmount && Number(a) > Number(maxAmount)) return (err.textContent = `El precio pasa el límite de ${formatMxn(maxAmount)} por trato.`), amount.focus();
    if (!photos.ready()) return (err.textContent = "Espera a que terminen de subir las fotos.");
    if (p.comma && confirmed !== a) {
      // A comma was read as a decimal or thousands mark: show what we understood before any deal exists.
      confirmed = null;
      const ok = h("button", { class: "btn btn-principal btn-ancho", type: "button" }, "Sí, crear el trato");
      const fix = h("button", { class: "btn btn-ancho", type: "button" }, "Corregir el precio");
      const box = h("div", { class: "aviso aviso-alerta pila", role: "alert", id: "confirma-precio" },
        h("p", {}, h("b", {}, `Escribiste “${p.typed}”. `), "Entendimos ", h("b", {}, `${formatMxn(a)} pesos`), ". ¿Es correcto?"), ok, fix);
      ok.addEventListener("click", () => { confirmed = a; box.remove(); go.hidden = false; form.requestSubmit(); });
      fix.addEventListener("click", () => { box.remove(); go.hidden = false; amount.focus(); });
      go.hidden = true;
      err.after(box);
      return ok.focus();
    }
    go.disabled = true;
    try {
      const r = await api.create({ category: t.category, ...(title ? { title: title.value.trim() } : {}), amount: a, photos: photos.shas(), fields: typed() });
      sessions.save(r.dealId, { role: "SELLER", token: r.sellerToken, invite: r.invite, title: r.title, amount: r.amount, claimed: r.linked });
      location.hash = `#/trato/${r.dealId}`;
    } catch (ex) {
      if (ex instanceof ApiError && ex.maxAmount) {
        maxAmount = ex.maxAmount;
        showCap();
      }
      if (ex instanceof ApiError && ["FIELDS_INVALID", "TITLE_INVALID"].includes(ex.code)) {
        const worst = showErrors(ex.fields, ex.code === "TITLE_INVALID" ? ex.code : ex.title);
        err.textContent = worst ? "Revisa los datos marcados. Lo que escribiste sigue ahí." : explain(ex);
        worst?.focus();
      } else err.textContent = ex instanceof ApiError ? explain(ex) : "No pudimos crear el trato. Inténtalo de nuevo.";
      go.disabled = false;
    }
  });
  return form;
}

const ownInvite = (dealId) => {
  app.replaceChildren(h("section", { class: "pila centro", style: "gap:var(--esp-4)" },
    face("PROPOSED", "candado-grande"),
    h("h1", {}, "Esta invitación es para quien compra"),
    h("p", { class: "aviso aviso-vendedor" }, h("b", {}, "Tú vendes este trato. "),
      "No la abras tú: se gastaría y quien compra ya no podría entrar. Mándasela a quien te va a comprar."),
    h("a", { class: "btn btn-principal btn-ancho", href: `#/trato/${dealId}` }, "Ir a mi trato"),
    h("a", { class: "btn btn-ancho", href: "#/" }, "Ir a inicio")));
};
const badLink = () => {
  app.replaceChildren(h("section", { class: "pila centro", style: "gap:var(--esp-4)" },
    face("EXPIRED", "candado-grande"),
    h("h1", {}, "Este enlace no es válido"),
    h("p", {}, "Revisa el enlace o pide que te lo manden otra vez. No pagues nada que no veas dentro de la app."),
    h("a", { class: "btn btn-ancho", href: "#/" }, "Ir a inicio")));
};

async function join(dealId, invite) {
  const existing = sessions.get(dealId);
  if (existing?.role === "BUYER") return (location.hash = `#/trato/${dealId}`);
  if (existing?.role === "SELLER") return ownInvite(dealId); // this phone holds the seller token: do not spend the invite
  const at = stamp;
  try {
    const r = await api.join(dealId, invite);
    sessions.save(dealId, { role: "BUYER", token: r.buyerToken, title: r.title, amount: r.amount, claimed: r.linked });
    location.replace(`#/trato/${dealId}`); // the invite is spent; keep only the buyer's token
  } catch (e) {
    if (at !== stamp) return;
    if (e.code === "OWN_DEAL") return ownInvite(dealId);
    if (e.code === "CANCELLED") {
      return app.replaceChildren(h("section", { class: "pila centro", style: "gap:var(--esp-4)" },
        face("CANCELLED", "candado-grande"), badge("CANCELLED"),
        h("h1", {}, "Este trato se canceló"),
        h("p", { class: "aviso aviso-alerta" }, h("b", {}, "No pagues nada para este trato. "),
          "La invitación ya no funciona y no se movió dinero."),
        h("a", { class: "btn btn-principal btn-ancho", href: "#/" }, "Ir a Inicio")));
    }
    if (e.code !== "INVITE_USED") return renderError(e);
    app.replaceChildren(h("section", { class: "pila centro", style: "gap:var(--esp-4)" },
      face("EXPIRED", "candado-grande"),
      h("h1", {}, "Esta invitación ya se usó"),
      h("p", { class: "aviso aviso-alerta" }, h("b", {}, "No pagues nada para este trato. "),
        "Alguien más ya abrió esta invitación. Pide a quien vende que cree un trato nuevo."),
      h("a", { class: "btn btn-ancho", href: "#/" }, "Ir a inicio")));
  }
}

async function openDeal(dealId, showReceipt = false) {
  const stampAtRoute = stamp;
  const s = sessions.get(dealId);
  const { dev } = await getConfig();
  if (stampAtRoute !== stamp) return; // the person already moved on while the config loaded
  const mine = { dealId, token: s?.token ?? "", role: s?.role ?? null, view: null, ui: { receipt: showReceipt }, cleanup: [], dev, rerender: renderDeal };
  live = mine;
  app.replaceChildren(h("p", { class: "cargando", role: "status" }, h("span", { class: "ojos", "aria-hidden": "true" }, h("i"), h("i")), "Abriendo el trato"));
  await refresh(true);
  if (live === mine) mine.timer = setInterval(() => document.visibilityState === "visible" && refresh(), POLL_MS);
}

// ---- Mediación: the team's side of a dispute. Only a passkey proves a ruling. ----
const RULING_ERRORS = {
  PASSKEY_REQUIRED: "Un fallo se confirma con la huella del dispositivo registrado como mediador. Usa ese dispositivo.",
  OWN_DEAL: "Eres parte de este trato, así que no puedes decidirlo. Pídele a otra persona del equipo que lo haga.",
  AWAITING_ANSWER: "Quien compra todavía puede responder. Espera a que conteste o a que venza su plazo, y vuelve a intentarlo.",
  DISPUTE_OVER: "Se acabó el tiempo para decidir y el dinero ya regresó a quien compra. No hay nada más que hacer aquí.",
  RATE_LIMITED: "Ya diste muchos fallos en una hora. Espera un rato e inténtalo otra vez.",
  NOT_MEDIATOR: "Esta cuenta no está en el equipo de mediación. Entra con la cuenta del equipo.",
};
const rulingMessage = (e) =>
  e instanceof ApiError && e.code in RULING_ERRORS ? RULING_ERRORS[e.code]
    : e instanceof ApiError && e.code !== "PASSKEY_REJECTED" ? explain(e)
    : RULING_ERRORS.PASSKEY_REQUIRED;

async function mediacion(id) {
  if (!account.signedIn()) return show(id, gate("Mediación", "Entra con la cuenta del equipo para ver las disputas."));
  loading("Abriendo Mediación");
  let list;
  try {
    ({ disputes: list } = await api.mediationList());
  } catch (e) {
    if (e instanceof ApiError && e.code === "NOT_MEDIATOR")
      return show(id, h("section", { class: "pila", style: "gap:var(--esp-4)" }, h("h1", {}, "Mediación"), h("p", {}, RULING_ERRORS.NOT_MEDIATOR)));
    return pageError(id, e);
  }
  const caseRow = (d, note) =>
    h("a", { class: "trato-fila", href: `#/mediacion/${d.dealId}` },
      h("div", { class: "crece" }, h("div", { class: "titulo" }, d.title), note ? h("div", { class: "chico" }, note) : null),
      h("div", { style: "font-weight:800;font-size:18px" }, formatMxn(d.amount)));
  const group = (title, items, note, none) =>
    h("div", { class: "pila", "data-grupo": title }, h("h2", {}, title),
      items.length ? listOf(items.map((d) => caseRow(d, note(d)))) : h("p", { class: "chico suave" }, none));
  const open = list.filter((d) => d.state === "Disputed");
  show(id, h("section", { class: "pila", style: "gap:var(--esp-6)" },
    h("h1", {}, "Mediación"),
    group("Esperando respuesta", open.filter((d) => !d.ready), (d) => `Quien compra responde antes del ${dateOf(d.answerBy)}`, "Ningún caso espera respuesta."),
    group("Lista para decidir", open.filter((d) => d.ready), (d) => `Decide antes del ${dateOf(d.decideBy)}`, "Ningún caso está listo para decidir."),
    group("Resueltas", list.filter((d) => d.state !== "Disputed"), () => null, "Todavía no hay disputas resueltas.")));
}

function caseSettlement(c) {
  const st = c.settlement;
  const released = Number(st.toSeller) > 0;
  const decision = st.ruling
    ? (released ? "Se liberó a quien vende." : "Se devolvió a quien compra.")
    : st.reason === "DISPUTE_LAPSED" ? "Nadie decidió a tiempo: el dinero regresó a quien compra." : "Quien compra mostró su QR y el dinero se liberó a quien vende.";
  return h("div", { class: "tarjeta pila", id: "resuelta", style: "gap:var(--esp-2)" },
    h("span", { class: "etiqueta suave" }, "Cómo terminó"),
    h("p", { id: "decision" }, decision),
    st.ruling ? h("p", { id: "motivo", style: "white-space:pre-wrap" }, st.ruling.note) : null);
}

function ruleForm(c, rerender) {
  let outcome = null;
  const err = h("p", { class: "error", role: "alert" });
  const pick = (value, label) => {
    const mark = h("span", { class: "marca", "aria-hidden": "true", hidden: true }, "✓");
    const b = h("button", { type: "button", class: "btn btn-ancho opcion", "aria-pressed": "false", "data-fallo": value }, mark, label);
    b.addEventListener("click", () => {
      outcome = value;
      err.textContent = "";
      form.querySelectorAll("[data-fallo]").forEach((o) => {
        const on = o === b;
        o.setAttribute("aria-pressed", String(on));
        o.querySelector(".marca").hidden = !on;
      });
    });
    return b;
  };
  const note = h("textarea", { id: "nota", rows: "4", maxlength: "1000" });
  note.addEventListener("input", () => (err.textContent = ""));
  const go = h("button", { type: "submit", class: "btn btn-principal btn-ancho" }, "Confirmar con mi huella");
  const form = h("form", { class: "tarjeta pila", novalidate: true },
    h("h2", {}, "Tu decisión"),
    h("div", { class: "pila" }, pick("RELEASE", "Liberar a quien vende"), pick("REFUND", "Devolver a quien compra")),
    h("div", { class: "campo" }, h("label", { for: "nota" }, "Motivo"), note),
    h("p", { class: "aviso aviso-custodia chico" }, "Ambas partes leerán este motivo."),
    err, go);
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    err.textContent = "";
    const text = note.value.trim();
    if (!outcome) return void (err.textContent = "Elige a quién se le entrega el dinero.");
    if (!text) return void (err.textContent = "Escribe el motivo de tu decisión.");
    if (!passkeysSupported()) return void (err.textContent = RULING_ERRORS.PASSKEY_REQUIRED);
    go.disabled = true;
    try {
      await api.rule(c.dealId, outcome, text, await passkeys.proof());
      rerender();
    } catch (e) {
      err.textContent = rulingMessage(e);
      go.disabled = false;
    }
  });
  return form;
}

async function mediacionCaso(id, dealId) {
  if (!account.signedIn()) return show(id, gate("Mediación", "Entra con la cuenta del equipo para ver las disputas."));
  loading("Abriendo el caso");
  let c;
  try {
    c = await api.mediationCase(dealId);
  } catch (e) {
    if (e instanceof ApiError && e.code === "NOT_MEDIATOR") return mediacion(id);
    return pageError(id, e);
  }
  const entries = [...c.entries].sort((a, b) => a.at - b.at);
  show(id, h("section", { class: "pila", style: "gap:var(--esp-6)" },
    h("a", { class: "enlace", href: "#/mediacion" }, "Volver a Mediación"),
    h("div", { class: "pila" },
      h("h1", {}, c.title),
      h("div", { class: "monto" }, formatMxn(c.amount)),
      h("p", { class: "mono suave" }, `Nº ${c.dealId.toUpperCase()}`)),
    c.state === "Disputed"
      ? h("div", { class: "tarjeta pila", style: "gap:var(--esp-2)" },
          h("p", { class: "chico" }, "Quien compra responde antes del ", dateOf(c.answerBy)),
          h("p", { class: "chico" }, "El equipo decide antes del ", dateOf(c.decideBy)),
          h("p", { class: "chico" }, "Si nadie decide, el dinero regresa a quien compra."))
      : null,
    c.settlement ? caseSettlement(c) : null,
    h("div", { class: "pila" }, h("h2", {}, "Lo que dice cada parte"),
      entries.length ? entries.map((e) => entryCard(e, null)) : h("p", { class: "chico suave" }, "Todavía no hay evidencia.")),
    c.state === "Disputed" ? ruleForm(c, () => route()) : null));
}

// ---------- router ----------
async function route() {
  stopLive();
  B.cerrarHoja();
  document.body.classList.remove("en-recorrido");
  document.getElementById("toast").hidden = true;
  stamp++;
  drawTabs(null); // the deal flow and the invite have no tab bar
  const hash = location.hash.slice(1);
  const params = new URLSearchParams(hash);
  if (params.has("deal") || params.has("invite")) {
    // An invite link: only a well-formed deal id and invite are ever used. A link never writes a token.
    const [dealId, invite] = [params.get("deal"), params.get("invite")];
    return isDealId(dealId) && isInvite(invite) ? join(dealId, invite) : badLink();
  }
  const m = hash.match(/^\/trato\/([0-9a-f]{32})(\/comprobante)?$/);
  if (m) return openDeal(m[1], Boolean(m[2]));
  const nuevo = hash.match(/^\/nuevo\/([a-z]+)$/);
  if (nuevo) {
    drawTabs("nuevo");
    return create(stamp, nuevo[1]);
  }
  const caso = hash.match(/^\/mediacion\/([0-9a-f]{32})$/);
  if (caso) {
    drawTabs("mediacion");
    return mediacionCaso(stamp, caso[1]);
  }
  const link = hash.match(/^\/restablecer\/([A-Za-z0-9_-]{20,128})$/);
  if (link) {
    window.history.replaceState(null, "", "#/restablecer"); // no hashchange: the token stays only in this page
    return restablecer(stamp, link[1]);
  }
  if (hash === "/restablecer") return olvide(stamp); // reloaded without the token: ask for a new link
  const mailLink = hash.match(/^\/correo\/([A-Za-z0-9_-]{20,128})$/);
  if (mailLink) {
    window.history.replaceState(null, "", "#/cuenta"); // the token stays only in this page
    return confirmarCorreo(stamp, mailLink[1]);
  }
  const key = hash.replace(/^\//, "");
  const page = Object.hasOwn(PAGES, key) ? key : "";
  if (page !== "cuenta") openSections.clear();
  drawTabs(page === "privacidad" && !account.signedIn() ? null : page);
  return PAGES[page].render(stamp);
}
window.addEventListener("hashchange", () => { route(); app.focus(); });
route();

// ---------- installable app ----------
if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
window.addEventListener("beforeinstallprompt", (e) => {
  e.preventDefault();
  installPrompt = e;
  document.querySelector("[data-instalar]")?.removeAttribute("hidden");
});
window.addEventListener("appinstalled", () => {
  installPrompt = null;
  document.querySelector("[data-instalar]")?.setAttribute("hidden", "");
});
async function install() {
  if (!installPrompt) return;
  installPrompt.prompt();
  await installPrompt.userChoice;
  installPrompt = null;
  document.querySelector("[data-instalar]")?.setAttribute("hidden", "");
}
