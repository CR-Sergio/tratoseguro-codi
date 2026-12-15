// The boundary: HTTP calls to the deal API and the capability tokens this browser holds.
// A token is the only proof of who you are in a deal, so it lives in localStorage and never in a log.

const KEY = "tratoseguro:v1";
const config = fetch("config.json", { cache: "no-store" })
  .then((r) => (r.ok ? r.json() : {}))
  .catch(() => ({}))
  .then((c) => ({ apiUrl: c.apiUrl ?? "", dev: c.dev === true, demo: c.demo === true, disputes: c.disputes === true, maxAmount: typeof c.maxAmount === "string" ? c.maxAmount : null, privacyVersion: typeof c.privacyVersion === "string" ? c.privacyVersion : null, contactEmail: typeof c.contactEmail === "string" ? c.contactEmail : null }));

export const getConfig = () => config;

export class ApiError extends Error {
  constructor(status, code, detail, maxAmount, fields = {}, title = null) {
    super(detail || code);
    this.status = status;
    this.code = code;
    this.maxAmount = maxAmount;
    this.fields = fields; // FIELDS_INVALID: { key: code } for every bad field
    this.title = title; // FIELDS_INVALID: the title's own code, when the template asks for one
  }
}

// Ids and invites that come from a link or the page are checked before they reach a URL: a crafted
// link must never steer the browser (and the session it carries) to another route.
const DEAL_ID = /^[0-9a-f]{32}$/;
const INVITE = /^[A-Za-z0-9_-]{16,64}$/;
export const isDealId = (v) => typeof v === "string" && DEAL_ID.test(v);
export const isInvite = (v) => typeof v === "string" && INVITE.test(v);
const checked = (dealId) => {
  if (!isDealId(dealId)) throw new ApiError(0, "BAD_LINK", "Ese enlace no es válido.");
  return dealId;
};
const dealPath = (dealId, tail = "") => `/deals/${checked(dealId)}${tail}`;

// The session ended on the server: the app listens and sends the person to sign in, visibly.
let onSessionEnded = () => {};
export const whenSessionEnds = (fn) => { onSessionEnded = fn; };

async function call(method, path, { body, token } = {}) {
  const { apiUrl } = await config;
  const session = account.session();
  let r;
  try {
    r = await fetch(apiUrl + path, {
      method,
      body: body === undefined ? undefined : JSON.stringify(body),
      headers: {
        "content-type": "application/json",
        ...(token ? { authorization: `Bearer ${token}` } : {}),
        ...(session ? { "x-trato-session": session } : {}),
      },
    });
  } catch {
    throw new ApiError(0, "NETWORK", "Sin conexión. Revisa tu señal e inténtalo de nuevo.");
  }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    if (data.error === "SESSION_INVALID" && session && account.session() === session) {
      account.clear(); // expired or revoked
      onSessionEnded();
    }
    throw new ApiError(r.status, data.error ?? "HTTP_" + r.status, data.detail, data.maxAmount, data.fields ?? {}, data.title ?? null);
  }
  if (data.noop) return null; // a repeated action changed nothing; the caller re-reads the deal
  if (typeof data.device === "string") device.save(data.device);
  return data;
}

// ---- sessions: one entry per deal this browser takes part in ----
function readAll() {
  try {
    return JSON.parse(localStorage.getItem(KEY) ?? "{}").deals ?? {};
  } catch {
    return {};
  }
}
function writeAll(deals) {
  try {
    localStorage.setItem(KEY, JSON.stringify({ deals }));
  } catch {
    /* private mode: the session still lives in the URL hash */
  }
}
export const sessions = {
  all: () =>
    Object.entries(readAll())
      .map(([dealId, s]) => ({ dealId, ...s }))
      .sort((a, b) => b.at - a.at),
  get: (dealId) => readAll()[dealId] ?? null,
  hidden: (dealId) => readAll()[dealId]?.hiddenAt != null,
  hide: (dealId, version) => sessions.save(dealId, { hiddenAt: Date.now(), hiddenAtVersion: version }),
  unhide: (dealId) => sessions.save(dealId, { hiddenAt: null, hiddenAtVersion: null }),
  save(dealId, patch) {
    const deals = readAll();
    deals[dealId] = { at: Date.now(), ...deals[dealId], ...patch };
    writeAll(deals);
    return deals[dealId];
  },
};

// ---- the account on this phone: the session token (sent as X-Trato-Session) and the "no account" choice ----
const ACCOUNT_KEY = "tratoseguro:account";
const readAccount = () => {
  try {
    return JSON.parse(localStorage.getItem(ACCOUNT_KEY) ?? "{}");
  } catch {
    return {};
  }
};
const writeAccount = (a) => {
  try {
    localStorage.setItem(ACCOUNT_KEY, JSON.stringify(a));
  } catch {
    /* private mode: the session lasts until the tab closes */
  }
};
export const account = {
  session: () => readAccount().session ?? "",
  name: () => readAccount().name ?? "",
  guest: () => readAccount().guest === true,
  signedIn: () => Boolean(readAccount().session),
  signIn: (session, name) => writeAccount({ session, name }),
  setName: (name) => writeAccount({ ...readAccount(), name }),
  continueAsGuest: () => writeAccount({ guest: true }),
  clear: () => writeAccount({ guest: readAccount().guest === true }),
};

// ---- this phone's device token: a phone that signed in with the password before keeps its own login limit,
// so strangers typing wrong passwords cannot lock it out. It outlives sign-out on purpose. ----
const DEVICE_KEY = "tratoseguro:device";
const device = {
  get: () => {
    try {
      return localStorage.getItem(DEVICE_KEY) ?? "";
    } catch {
      return "";
    }
  },
  save: (token) => {
    try {
      localStorage.setItem(DEVICE_KEY, token);
    } catch {
      /* private mode: this phone just has no device limit of its own */
    }
  },
};

// ---- API ----
export const api = {
  templates: () => call("GET", "/deals/templates"),
  create: (body) => call("POST", "/deals", { body }),
  uploadPhoto: (data) => call("POST", "/photos", { body: { data } }), // base64 JPEG -> { sha256 }
  join: (dealId, invite, token) => call("POST", dealPath(dealId, "/join"), { token, body: { invite } }),
  get: (dealId, token) => call("GET", dealPath(dealId), { token }),
  sign: (dealId, token, termsHash, name) => call("POST", dealPath(dealId, "/sign"), { token, body: { termsHash, agreed: true, name } }),
  cancel: (dealId, token) => call("POST", dealPath(dealId, "/cancel"), { token, body: {} }),
  dispute: (dealId, token, statement, photos) => call("POST", dealPath(dealId, "/dispute"), { token, body: { statement, photos } }),
  evidence: (dealId, token, statement, photos) => call("POST", dealPath(dealId, "/evidence"), { token, body: { statement, photos } }),
  issuePass: (dealId, token) => call("POST", dealPath(dealId, "/handover-pass"), { token, body: {} }),
  confirmHandover: (dealId, token, pass) => call("POST", dealPath(dealId, "/handover"), { token, body: { pass } }),
  devPay: (dealId) => call("POST", `/dev/pay/${checked(dealId)}`),
  me: () => call("GET", "/me"),
  mediationList: () => call("GET", "/mediation/disputes"),
  mediationCase: (dealId) => call("GET", `/mediation/disputes/${checked(dealId)}`),
  rule: (dealId, outcome, note, proof) => call("POST", `/mediation/disputes/${checked(dealId)}/rule`, { body: { outcome, note, proof } }),
  setProfile: (legalName, phone) => call("PATCH", "/me/profile", { body: { legalName, phone } }),
  setPayout: (clabe, proof) => call("PUT", "/me/payout", { body: { clabe, proof } }),
  removePayout: (proof) => call("DELETE", "/me/payout", { body: { proof } }),
  acceptPrivacy: (version) => call("POST", "/me/privacy", { body: { version } }),
  tourDone: () => call("POST", "/me/tour", { body: { done: true } }),
  rename: (displayName) => call("POST", "/me", { body: { displayName } }),
  myDeals: (hidden = false) => call("GET", hidden ? "/me/deals?hidden=1" : "/me/deals"),
  hideDeal: (dealId) => call("POST", `/me/deals/${checked(dealId)}/hide`, { body: {} }),
  unhideDeal: (dealId) => call("POST", `/me/deals/${checked(dealId)}/unhide`, { body: {} }),
  claim: (dealId, token) => call("POST", "/me/deals/claim", { body: { dealId, token } }),
  logout: () => call("POST", "/auth/logout", { body: {} }),
  registerOptions: (displayName) => call("POST", "/auth/register/options", { body: { displayName } }),
  registerVerify: (challengeId, credential) => call("POST", "/auth/register/verify", { body: { challengeId, credential } }),
  loginOptions: () => call("POST", "/auth/login/options", { body: {} }),
  loginVerify: (challengeId, credential) => call("POST", "/auth/login/verify", { body: { challengeId, credential } }),
  emailRegister: (email, password, displayName) => call("POST", "/auth/email/register", { body: { email, password, displayName } }),
  emailVerify: (email, pendingId, code) => call("POST", "/auth/email/verify", { body: { email, pendingId, code } }),
  emailResend: (email, pendingId) => call("POST", "/auth/email/resend", { body: { email, pendingId } }),
  emailLogin: (email, password) => call("POST", "/auth/email/login", { body: { email, password, ...(device.get() ? { device: device.get() } : {}) } }),
  passwordForgot: (email) => call("POST", "/auth/password/forgot", { body: { email } }),
  passwordReset: (token, password) => call("POST", "/auth/password/reset", { body: { token, password } }),
  // `proof` is { password } or a passkey assertion from passkeys.proof(): a session alone changes no way in.
  addEmail: (email, password, proof) => call("POST", "/me/email", { body: { email, password, proof } }),
  changeEmail: (email, password, proof) => call("POST", "/me/email/change", { body: { email, password, proof } }),
  removeEmail: (proof) => call("POST", "/me/email/remove", { body: { proof } }),
  emailConfirm: (token) => call("POST", "/auth/email/confirm", { body: { token } }),
  devices: () => call("GET", "/me/devices"),
  removeDevice: (id, proof) => call("POST", "/me/devices/remove", { body: { id, proof } }),
  deviceOptions: () => call("POST", "/me/devices/options", { body: {} }),
  deviceVerify: (challengeId, credential, proof) => call("POST", "/me/devices/verify", { body: { challengeId, credential, proof } }),
};

// ---- passkeys: the browser speaks ArrayBuffers, the API speaks base64url ----
export const passkeysSupported = () => Boolean(window.PublicKeyCredential && navigator.credentials);
const b64 = {
  enc: (buf) => window.btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, ""),
  dec: (s) => Uint8Array.from(window.atob(s.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0)),
};
const fromOptions = (pk) => ({
  ...pk,
  challenge: b64.dec(pk.challenge),
  ...(pk.user ? { user: { ...pk.user, id: b64.dec(pk.user.id) } } : {}),
  ...(pk.excludeCredentials ? { excludeCredentials: pk.excludeCredentials.map((c) => ({ ...c, id: b64.dec(c.id) })) } : {}),
});
function toWire(cred) {
  const r = cred.response;
  const response = { clientDataJSON: b64.enc(r.clientDataJSON) };
  if (r.attestationObject) response.attestationObject = b64.enc(r.attestationObject);
  if (r.authenticatorData) response.authenticatorData = b64.enc(r.authenticatorData);
  if (r.signature) response.signature = b64.enc(r.signature);
  if (r.userHandle) response.userHandle = b64.enc(r.userHandle);
  return { id: cred.id, rawId: b64.enc(cred.rawId), type: cred.type, response };
}
async function ceremony(start, finish, browser) {
  const { challengeId, publicKey } = await start();
  const cred = await browser(fromOptions(publicKey));
  if (!cred) throw new ApiError(0, "PASSKEY_CANCELLED", "No se completó la huella.");
  return finish(challengeId, toWire(cred));
}
export const passkeys = {
  async register(name) {
    const r = await ceremony(() => api.registerOptions(name), api.registerVerify, (publicKey) => navigator.credentials.create({ publicKey }));
    account.signIn(r.session, r.account.displayName);
    return r.account;
  },
  async login() {
    const r = await ceremony(api.loginOptions, api.loginVerify, (publicKey) => navigator.credentials.get({ publicKey }));
    account.signIn(r.session, r.account.displayName);
    return r.account;
  },
  async addDevice(proof) {
    const verify = (challengeId, credential) => api.deviceVerify(challengeId, credential, proof);
    const r = await ceremony(api.deviceOptions, verify, (publicKey) => navigator.credentials.create({ publicKey }));
    return r.account;
  },
  // A passkey the account already holds, asserted now, as the proof of a change to how someone gets in.
  proof: () => ceremony(api.loginOptions, async (challengeId, credential) => ({ challengeId, credential }), (publicKey) => navigator.credentials.get({ publicKey })),
};

// After signing in, tie each deal this browser holds a token for to the account, once.
export async function claimLocalDeals() {
  for (const s of sessions.all()) {
    if (!s.token || s.claimed) continue;
    try {
      await api.claim(s.dealId, s.token);
      sessions.save(s.dealId, { claimed: true });
    } catch (e) {
      if (e.status === 409 || e.status === 403) sessions.save(s.dealId, { claimed: true }); // someone else's, or gone: do not retry
    }
  }
}

// ---- money: the API speaks decimal strings ("1234.50"); never parse them as floats for math ----
// Reads a price the way people type it in Mexico. Returns { amount: "1234.50" } or { hint: "..." }.
// A comma followed by one or two digits at the end is the decimal separator ("0,50"); a comma before
// exactly three digits is a thousands separator ("1,500"). Anything else that mixes them is refused.
export function parseAmount(input) {
  const clean = String(input).replace(/[$\s]/g, "");
  const pad = (v) => (/\.\d$/.test(v) ? `${v}0` : v);
  if (/^\d{1,7}(\.\d{1,2})?$/.test(clean)) return { amount: pad(clean), typed: clean };
  if (/^\d{1,7},\d{1,2}$/.test(clean)) return { amount: pad(clean.replace(",", ".")), typed: clean, comma: true };
  if (/^[1-9]\d{0,2}(,\d{3})+(\.\d{1,2})?$/.test(clean) && clean.replace(/,/g, "").split(".")[0].length <= 7)
    return { amount: pad(clean.replace(/,/g, "")), typed: clean, comma: true };
  return { hint: "No entendimos ese precio. Escríbelo solo con números, por ejemplo 4300 o 4300.50 (con punto para los centavos)." };
}
export function formatMxn(decimal) {
  const [pesos, cts = "00"] = String(decimal).split(".");
  const miles = pesos.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return cts === "00" ? `$${miles}` : `$${miles}.${cts.padEnd(2, "0")}`;
}
