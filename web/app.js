// TratoSeguro web app. One screen per (deal state, your role), picked from the SCREENS table, so a new
// state is one new row, not another branch scattered across the file. No build step: plain ES modules.
import { api, sessions, getConfig, ApiError, parseAmount, formatMxn } from "./api.js";

const app = document.getElementById("app");
const POLL_MS = 3000;
const MAX_AMOUNT = "8000.00"; // mirrors Policy.max_amount; the API rejects above it either way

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
};
const look = (status) => LOOK[status] ?? LOOK.PROPOSED;
const badge = (status) => {
  const [cls, text] = look(status);
  return h("span", { class: `insignia ${cls}` }, h("i", { "aria-hidden": "true" }), text);
};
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

function explain(e) {
  const known = {
    NETWORK: e.message,
    BAD_HANDOVER_PASS: "Ese QR no es el de este trato. Pide que lo muestren de nuevo.",
    NO_HANDOVER_PASS: "Todavía no hay pase. Quien compra lo genera al revisar el artículo.",
    WRONG_ACTOR: "Esta acción le toca a la otra persona del trato.",
    INVITE_USED: "Esta invitación ya se usó. No pagues nada; pide un trato nuevo.",
  };
  return known[e.code] ?? (e.status === 409 ? "El trato cambió mientras tanto. Ya lo actualizamos." : e.message);
}

async function refresh(force = false) {
  if (!live) return;
  const prev = live.view;
  try {
    live.view = await api.get(live.dealId, live.token);
  } catch (e) {
    if (!prev) return renderError(e);
    return;
  }
  if (live.view.you) live.role = live.view.you;
  const changed = !prev || prev.version !== live.view.version || prev.status !== live.view.status;
  if (prev && prev.status !== live.view.status) document.getElementById("toast").hidden = true; // a new screen
  if (changed || force) renderDeal();
}

function renderDeal() {
  const { view, role } = live;
  live.cleanup.forEach((f) => f());
  live.cleanup = [];
  const screen = role ? pick(view, role) : outsider;
  app.replaceChildren(screen({ ...live }));
}

// The table: deal state -> screen, or role -> screen when buyer and seller see different things.
const SCREENS = {
  Draft: contract,
  Proposed: contract,
  PartiallySigned: contract,
  AwaitingFunds: { BUYER: pay, SELLER: waitForPayment },
  FundedInPerson: { BUYER: handover, SELLER: scan },
  Settling: settled,
  Closed: settled,
  Expired: expired,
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
      face(view.status)));

// ---------- screens ----------
const clause = (...text) => h("li", {}, h("span", {}, ...text));
function contract({ view, role, dealId, token }) {
  const session = sessions.get(dealId);
  const mine = (view.signedBy ?? []).includes(role);
  const sig = (party, label, cls) =>
    h("div", { class: `firma ${cls}` },
      h("div", { class: "chico" }, label),
      h("b", {}, (view.signedBy ?? []).includes(party) ? "Firmó ✓" : "Falta firmar"));
  const agree = h("input", { type: "checkbox", id: "acepto" });
  const signBtn = h("button", { class: "btn btn-principal btn-ancho" }, "Firmar trato");
  signBtn.addEventListener("click", () => {
    if (!agree.checked) return toast("Marca que leíste el trato para poder firmarlo.");
    act(signBtn, () => api.sign(dealId, token, view.termsHash));
  });
  const shareCard = role === "SELLER" && session?.invite ? inviteCard(dealId, session.invite) : null;
  return h("section", { class: "pila", style: "gap:var(--esp-6)" },
    h("div", { class: "tarjeta pila" }, head(view, role)),
    shareCard,
    h("div", { class: "tarjeta pila" },
      h("span", { class: "etiqueta suave" }, "Contrato de confianza"),
      h("ul", { class: "clausulas" },
        clause("La entrega es ", h("b", {}, "en persona"), ". Quien compra revisa el artículo ahí mismo."),
        clause("Quien compra paga con CoDi y el dinero queda ", h("b", {}, "guardado"), ". Nadie lo puede mover."),
        clause("Si todo cuadra, quien vende escanea el QR de quien compra y recibe su dinero."),
        clause("Si no se ven antes del plazo, el dinero ", h("b", {}, "regresa completo"), " a quien compra.")),
      h("div", { class: "firmas" }, sig("SELLER", "Vende", "chip-vendedor"), sig("BUYER", "Compra", "chip-comprador")),
      view.deadline ? h("p", { class: "chico suave" }, "La propuesta vence en ", countdown(view.deadline)) : null,
      h("p", { class: "mono suave" }, `HUELLA ${view.termsHash?.slice(0, 16) ?? ""}…`)),
    mine
      ? h("p", { class: "aviso aviso-custodia", role: "status" },
          `Ya firmaste. Falta que firme ${OTHER[role]}. Esta pantalla se actualiza sola.`)
      : h("div", { class: "pila" },
          h("label", { class: "check", for: "acepto" }, agree, "Leí el trato y estoy de acuerdo"),
          signBtn));
}

function inviteCard(dealId, invite) {
  const link = `${location.origin}${location.pathname}#deal=${dealId}&invite=${invite}`;
  const share = h("button", { class: "btn btn-principal btn-ancho" }, navigator.share ? "Compartir invitación" : "Copiar invitación");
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
  return h("div", { class: "tarjeta-tinta pila" },
    h("h2", {}, "Invita a quien compra"),
    h("p", { class: "chico" }, "Mándale este enlace. Sirve una sola vez: quien lo abra primero queda como comprador."),
    h("p", { class: "mono", style: "opacity:.85" }, link),
    share);
}

function pay({ view, dealId }) {
  const charge = view.charge;
  const partial = view.received && view.received !== "0.00";
  const body = charge
    ? h("div", { class: "tarjeta pila centro" },
        h("div", { class: "qr" },
          charge.qrImage
            ? h("img", { src: `data:image/png;base64,${charge.qrImage}`, alt: "Código QR de cobro CoDi" })
            : qrSvg(charge.qrString, "Código QR de cobro CoDi")),
        h("p", { class: "chico" }, "Escanéalo con la app de tu banco. El QR expira en ", countdown(charge.expiresAt), "."),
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
      face("SIGNED"),
      h("div", {}, h("div", { class: "chico suave" }, partial ? "Falta por pagar" : "Total a guardar"),
        h("div", { class: "monto" }, formatMxn(view.due ?? view.amount)),
        partial ? h("div", { class: "mono suave" }, `RECIBIDO ${formatMxn(view.received)}`) : null)),
    body,
    h("p", { class: "aviso aviso-alerta chico" },
      "Paga solo el QR que ves aquí. Si alguien te manda un QR de este trato por otro lado, no lo pagues."),
    view.deadline ? h("p", { class: "chico suave" }, "Si no se paga en ", countdown(view.deadline), ", el trato se cancela solo.") : null,
    devPay);
}

function waitForPayment({ view }) {
  return h("section", { class: "pila", style: "gap:var(--esp-6)" },
    h("div", { class: "tarjeta pila" }, head(view, "SELLER")),
    h("div", { class: "pila centro" },
      h("h1", {}, "Los dos firmaron"),
      h("p", {}, "Ahora quien compra paga con CoDi. En cuanto el dinero quede guardado te avisamos aquí."),
      h("p", { class: "cargando", role: "status", style: "padding:var(--esp-4) 0" },
        h("span", { class: "ojos", "aria-hidden": "true" }, h("i"), h("i")), "Esperando el pago")),
    view.deadline ? h("p", { class: "chico suave centro" }, "Tiene ", countdown(view.deadline), " para pagar.") : null);
}

function handover({ view, dealId, token, ui }) {
  if (ui.pass) {
    return h("section", { class: "pila", style: "gap:var(--esp-6)" },
      h("div", { class: "tarjeta-tinta pila centro" },
        h("div", { class: "fila", style: "justify-content:space-between;width:100%" },
          h("span", { class: "etiqueta" }, "Pase de entrega"), h("span", { class: "etiqueta" }, "Un solo uso")),
        h("div", { class: "qr", style: "width:248px;height:248px" }, qrSvg(ui.pass, "QR de entrega para que lo escanee quien vende")),
        h("h2", {}, "Que quien vende lo escanee"),
        h("p", { class: "chico" }, `En cuanto lo haga, recibe sus ${formatMxn(view.amount)}. No lo muestres antes de revisar el artículo.`),
        h("details", {}, h("summary", { class: "chico", style: "cursor:pointer" }, "¿No le funciona la cámara? Dicta este código"),
          h("p", { class: "mono", style: "margin-top:8px;font-size:14px" }, ui.pass))),
      h("button", { class: "btn btn-ancho", onClick: () => { ui.pass = null; live.rerender(); } }, "Ocultar QR"));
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
      if (r?.pass) ui.pass = r.pass;
    });
  });
  return h("section", { class: "pila", style: "gap:var(--esp-6)" },
    h("div", { class: "pila centro" },
      face("FUNDED", "candado-grande"), badge("FUNDED"),
      h("h1", {}, "Tu dinero está guardado"),
      h("p", {}, "Quien vende ya sabe que puede entregarte. Nadie toca tu dinero hasta que lo tengas en tus manos.")),
    h("div", { class: "pila" },
      h("h2", {}, "Al verse, antes de mostrar tu QR, revisa"),
      checks),
    show,
    view.deadline ? h("p", { class: "chico suave centro" }, "Si no se ven en ", countdown(view.deadline), ", tu dinero regresa completo.") : null);
}

function scan({ view, dealId, token, ui, cleanup }) {
  const code = h("input", { id: "pase", autocomplete: "off", spellcheck: "false", placeholder: "Código del pase" });
  const confirm = (pass) => act(null, () => api.confirmHandover(dealId, token, pass.trim()));
  const send = h("button", { class: "btn btn-ancho" }, "Confirmar con el código");
  send.addEventListener("click", () => (code.value.trim() ? confirm(code.value) : toast("Escribe el código que te dicta quien compra.")));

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
    h("p", { class: "aviso aviso-custodia" }, h("b", {}, "El dinero ya está guardado. "),
      "Entrega el artículo. Cuando quien compra lo revise, te mostrará un QR: escanéalo y el dinero es tuyo."),
    camera,
    canScan
      ? h("button", { class: "btn btn-principal btn-ancho", onClick: () => { ui.scanning = !ui.scanning; live.rerender(); } },
          ui.scanning ? "Cerrar cámara" : "Escanear QR de quien compra")
      : null,
    h("div", { class: "campo" }, h("label", { for: "pase" }, canScan ? "O escribe el código del pase" : "Código del pase"), code),
    send,
    view.passIssued ? null : h("p", { class: "chico suave" }, "Quien compra todavía no genera su pase."),
    view.deadline ? h("p", { class: "chico suave" }, "Tienen ", countdown(view.deadline), " para verse.") : null);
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

function settled({ view, role }) {
  const st = view.settlement ?? { toSeller: "0.00", toBuyer: "0.00", reason: "" };
  if (view.status === "REFUNDING" || view.status === "REFUNDED") return refunded(view, role, st);
  const line = role === "SELLER" ? `Recibes ${formatMxn(st.toSeller)}` : `Quien vende recibió ${formatMxn(st.toSeller)}`;
  return h("section", { class: "pila", style: "gap:var(--esp-6)" },
    h("div", { class: "fiesta" },
      h("div", { class: "arco", "aria-hidden": "true", style: "right:-90px;top:-60px;width:220px;height:170px;border-width:32px;border-color:#FF48B0;border-radius:120px 120px 0 0" }),
      h("div", { class: "arco", "aria-hidden": "true", style: "left:-50px;top:300px;width:170px;height:130px;border-width:28px;border-color:#3255A4;border-radius:85px 85px 0 0;transform:rotate(-12deg)" }),
      h("div", { class: "grano", "aria-hidden": "true" }),
      h("h1", { class: "cartel" }, "¡Trato", h("br"), "hecho!"),
      img("liberado", "Candado liberado", "candado salta"),
      h("div", { class: "nota pila", style: "gap:4px" },
        h("h2", {}, line),
        h("p", { class: "mono suave" }, view.status === "RELEASING" ? "LIBERANDO · SIMULADO (MODELO C)" : "LIBERADO · SIMULADO (MODELO C)"),
        h("p", { class: "chico" }, view.title))),
    h("a", { class: "btn btn-fiesta btn-ancho", href: "#/nuevo" }, "Crear otro trato"),
    h("a", { class: "btn btn-ancho", href: "#/" }, "Ver mis tratos"));
}

const REFUND_WHY = {
  FUNDING_LAPSED_PARTIAL: "El pago no se completó a tiempo, así que regresamos lo que se pagó.",
  MEETUP_DEADLINE_MISSED: "No se confirmó la entrega a tiempo, así que el dinero regresó a quien compra.",
};
function refunded(view, role, st) {
  return h("section", { class: "pila centro", style: "gap:var(--esp-4)" },
    face(view.status, "candado-grande"), badge(view.status),
    h("h1", {}, role === "BUYER" ? `Te regresamos ${formatMxn(st.toBuyer)}` : "El trato se canceló"),
    h("p", {}, REFUND_WHY[st.reason] ?? "El dinero regresó a quien compra."),
    h("p", { class: "mono suave" }, view.title.toUpperCase()),
    h("a", { class: "btn btn-principal btn-ancho", href: "#/nuevo" }, "Crear otro trato"));
}

function expired({ view }) {
  return h("section", { class: "pila centro", style: "gap:var(--esp-4)" },
    face("EXPIRED", "candado-grande"), badge("EXPIRED"),
    h("h1", {}, "Este trato venció"),
    h("p", {}, "No se completó a tiempo, así que nadie pagó nada. Pueden crear uno nuevo cuando quieran."),
    h("p", { class: "mono suave" }, view.title.toUpperCase()),
    h("a", { class: "btn btn-principal btn-ancho", href: "#/nuevo" }, "Crear otro trato"));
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

// ---------- pages without a live deal ----------
async function home() {
  const mine = sessions.all();
  const list = h("ul", { class: "lista-tratos", "aria-live": "polite" });
  const rows = mine.slice(0, 12).map((s) => {
    const row = h("a", { class: "trato-fila", href: `#/trato/${s.dealId}` },
      face("PROPOSED"),
      h("div", { class: "crece" }, h("div", { class: "titulo" }, s.title ?? "Trato"),
        h("div", { class: "mono suave" }, s.role === "BUYER" ? "TÚ COMPRAS" : "TÚ VENDES")),
      h("div", { style: "text-align:right" }, h("div", { style: "font-weight:800;font-size:18px" }, s.amount ? formatMxn(s.amount) : "")));
    list.append(h("li", {}, row));
    api.get(s.dealId, s.token).then((v) => {
      row.querySelector("img").replaceWith(face(v.status));
      row.lastChild.append(badge(v.status));
    }).catch(() => {});
    return row;
  });
  app.replaceChildren(h("section", { class: "pila", style: "gap:var(--esp-6)" },
    h("div", { class: "hero" },
      h("h1", {}, "Tu dinero, bien cuidado"),
      h("p", { class: "chico", style: "max-width:250px" }, "Compra y vende entre particulares sin miedo: el dinero queda guardado hasta que el artículo cambia de manos."),
      h("a", { class: "btn", href: "#/nuevo", style: "align-self:flex-start;background:var(--papel);border-color:var(--papel);color:var(--tinta)" }, "Crear trato")),
    h("div", { id: "instalar-slot" }),
    rows.length
      ? h("div", { class: "pila" }, h("h2", {}, "Tus tratos"), list)
      : h("div", { class: "pila" },
          h("h2", {}, "Así funciona"),
          h("ol", { class: "pasos" },
            h("li", {}, "Quien vende crea el trato y le manda la invitación a quien compra."),
            h("li", {}, "Los dos firman y quien compra paga con CoDi. El dinero queda guardado."),
            h("li", {}, "Se ven, quien compra revisa el artículo y muestra su QR."),
            h("li", {}, "Quien vende lo escanea y recibe su dinero.")))));
  showInstall();
}

function create() {
  const title = h("input", { id: "titulo", maxlength: "80", placeholder: "Bici de montaña rodada 29", autocomplete: "off", required: true });
  const amount = h("input", { id: "monto", class: "precio", inputmode: "decimal", placeholder: "$0.00", autocomplete: "off", required: true });
  const err = h("p", { class: "error", role: "alert" });
  const go = h("button", { class: "btn btn-principal btn-ancho", type: "submit" }, "Crear trato");
  const form = h("form", { class: "pila", style: "gap:var(--esp-6)", novalidate: true },
    h("div", { class: "pila" }, h("h1", {}, "Nuevo trato"),
      h("p", { class: "suave" }, "En menos de dos minutos quien compra recibe tu invitación.")),
    h("div", { class: "campo" }, h("label", { for: "titulo" }, "¿Qué vendes?"), title),
    h("div", { class: "campo" }, h("label", { for: "monto" }, "Precio"), amount,
      h("p", { class: "ayuda" }, `Hasta ${formatMxn(MAX_AMOUNT)} por trato, el límite de un cobro CoDi.`)),
    h("div", { class: "pila" }, h("span", { class: "lbl" }, "Entrega"),
      h("div", { class: "aviso aviso-vendedor" }, h("b", {}, "En persona con QR. "),
        "Quien compra revisa el artículo y te muestra un QR; al escanearlo recibes tu dinero.")),
    err, go);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const t = title.value.trim();
    const a = parseAmount(amount.value);
    err.textContent = "";
    if (t.length < 3) return (err.textContent = "Escribe qué vendes, por ejemplo “iPhone 13 de 128 GB”."), title.focus();
    if (!a || Number(a) <= 0) return (err.textContent = "Escribe el precio con números, por ejemplo 4300 o 0.01."), amount.focus();
    if (Number(a) > Number(MAX_AMOUNT)) return (err.textContent = `El precio pasa el límite de ${formatMxn(MAX_AMOUNT)}.`), amount.focus();
    go.disabled = true;
    try {
      const r = await api.create(t, a);
      sessions.save(r.dealId, { role: "SELLER", token: r.sellerToken, invite: r.invite, title: r.title, amount: r.amount });
      location.hash = `#/trato/${r.dealId}`;
    } catch (ex) {
      err.textContent = ex instanceof ApiError ? explain(ex) : "No pudimos crear el trato. Inténtalo de nuevo.";
      go.disabled = false;
    }
  });
  app.replaceChildren(form);
  title.focus();
}

async function join(dealId, invite) {
  const existing = sessions.get(dealId);
  if (existing?.role === "BUYER") return (location.hash = `#/trato/${dealId}`);
  try {
    const r = await api.join(dealId, invite);
    sessions.save(dealId, { role: "BUYER", token: r.buyerToken, title: r.title, amount: r.amount });
    location.replace(`#/trato/${dealId}`); // the invite is spent; keep only the buyer's token
  } catch (e) {
    if (e.code !== "INVITE_USED") return renderError(e);
    app.replaceChildren(h("section", { class: "pila centro", style: "gap:var(--esp-4)" },
      face("EXPIRED", "candado-grande"),
      h("h1", {}, "Esta invitación ya se usó"),
      h("p", { class: "aviso aviso-alerta" }, h("b", {}, "No pagues nada para este trato. "),
        "Alguien más ya abrió esta invitación. Pide a quien vende que cree un trato nuevo."),
      h("a", { class: "btn btn-ancho", href: "#/" }, "Ir a inicio")));
  }
}

async function openDeal(dealId) {
  const s = sessions.get(dealId);
  const { dev } = await getConfig();
  live = { dealId, token: s?.token ?? "", role: s?.role ?? null, view: null, ui: {}, cleanup: [], dev, rerender: renderDeal };
  app.replaceChildren(h("p", { class: "cargando", role: "status" }, h("span", { class: "ojos", "aria-hidden": "true" }, h("i"), h("i")), "Abriendo el trato"));
  await refresh(true);
  live.timer = setInterval(() => document.visibilityState === "visible" && refresh(), POLL_MS);
}

// ---------- router ----------
async function route() {
  stopLive();
  document.getElementById("toast").hidden = true;
  const hash = location.hash.slice(1);
  const params = new URLSearchParams(hash);
  if (params.get("deal") && params.get("invite")) return join(params.get("deal"), params.get("invite"));
  if (params.get("deal") && params.get("t")) {
    sessions.save(params.get("deal"), { token: params.get("t") }); // links from the first prototype
    return location.replace(`#/trato/${params.get("deal")}`);
  }
  const m = hash.match(/^\/trato\/([0-9a-f]{32})$/);
  if (m) return openDeal(m[1]);
  if (hash === "/nuevo") return create();
  return home();
}
window.addEventListener("hashchange", () => { route(); app.focus(); });

// ---------- installable app: service worker + the browser's install offer ----------
let installOffer = null;
window.addEventListener("beforeinstallprompt", (e) => {
  e.preventDefault();
  installOffer = e;
  showInstall();
});
window.addEventListener("appinstalled", () => { installOffer = null; document.getElementById("instalar")?.remove(); });
function showInstall() {
  const slot = document.getElementById("instalar-slot");
  if (!installOffer || !slot || slot.firstChild) return;
  slot.append(h("button", { id: "instalar", class: "btn btn-ancho", onClick: async () => {
    const offer = installOffer;
    installOffer = null;
    document.getElementById("instalar")?.remove();
    await offer.prompt();
  } }, "Instalar app"));
}
if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {}); // the app works without it

route(); // last: home() reads installOffer, declared above
