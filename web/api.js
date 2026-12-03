// The boundary: HTTP calls to the deal API and the capability tokens this browser holds.
// A token is the only proof of who you are in a deal, so it lives in localStorage and never in a log.

const KEY = "tratoseguro:v1";
const config = fetch("config.json", { cache: "no-store" })
  .then((r) => (r.ok ? r.json() : {}))
  .catch(() => ({}))
  .then((c) => ({ apiUrl: c.apiUrl ?? "", dev: c.dev === true }));

export const getConfig = () => config;

export class ApiError extends Error {
  constructor(status, code, detail) {
    super(detail || code);
    this.status = status;
    this.code = code;
  }
}

async function call(method, path, { body, token } = {}) {
  const { apiUrl } = await config;
  let r;
  try {
    r = await fetch(apiUrl + path, {
      method,
      body: body === undefined ? undefined : JSON.stringify(body),
      headers: {
        "content-type": "application/json",
        ...(token ? { authorization: `Bearer ${token}` } : {}),
        ...(account.session() ? { "x-trato-session": account.session() } : {}),
      },
    });
  } catch {
    throw new ApiError(0, "NETWORK", "Sin conexión. Revisa tu señal e inténtalo de nuevo.");
  }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new ApiError(r.status, data.error ?? "HTTP_" + r.status, data.detail);
  if (data.noop) return null; // a repeated action changed nothing; the caller re-reads the deal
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
  save(dealId, patch) {
    const deals = readAll();
    deals[dealId] = { at: Date.now(), ...deals[dealId], ...patch };
    writeAll(deals);
    return deals[dealId];
  },
};

// ---- the account: the passkey session lives apart from the per-deal tokens ----
const ACCOUNT_KEY = "tratoseguro:account";
function readAccount() {
  try {
    return JSON.parse(localStorage.getItem(ACCOUNT_KEY) ?? "{}");
  } catch {
    return {};
  }
}
function patchAccount(patch) {
  try {
    localStorage.setItem(ACCOUNT_KEY, JSON.stringify({ ...readAccount(), ...patch }));
  } catch {
    /* private mode: the person signs in again next visit */
  }
}
export const account = {
  session: () => readAccount().session ?? null,
  guest: () => readAccount().guest === true,
  start: (session, name) => patchAccount({ session, name, guest: false, claimed: {} }),
  end: () => patchAccount({ session: null, name: null }),
  continueAsGuest: () => patchAccount({ guest: true }),
  name: () => readAccount().name ?? "",
  isClaimed: (dealId) => Boolean(readAccount().claimed?.[dealId]),
  markClaimed: (dealId) => patchAccount({ claimed: { ...readAccount().claimed, [dealId]: true } }),
};

// ---- API ----
export const api = {
  create: (title, amount) => call("POST", "/deals", { body: { title, amount } }),
  join: (dealId, invite) => call("POST", `/deals/${dealId}/join`, { body: { invite } }),
  get: (dealId, token) => call("GET", `/deals/${dealId}`, { token }),
  sign: (dealId, token, termsHash) => call("POST", `/deals/${dealId}/sign`, { token, body: { termsHash } }),
  issuePass: (dealId, token) => call("POST", `/deals/${dealId}/handover-pass`, { token, body: {} }),
  confirmHandover: (dealId, token, pass) => call("POST", `/deals/${dealId}/handover`, { token, body: { pass } }),
  registerOptions: (displayName) => call("POST", "/auth/register/options", { body: { displayName } }),
  registerVerify: (challengeId, credential) => call("POST", "/auth/register/verify", { body: { challengeId, credential } }),
  loginOptions: () => call("POST", "/auth/login/options", { body: {} }),
  loginVerify: (challengeId, credential) => call("POST", "/auth/login/verify", { body: { challengeId, credential } }),
  logout: () => call("POST", "/auth/logout", { body: {} }),
  me: () => call("GET", "/me"),
  rename: (displayName) => call("POST", "/me", { body: { displayName } }),
  myDeals: () => call("GET", "/me/deals"),
  claim: (dealId, token) => call("POST", "/me/deals/claim", { body: { dealId, token } }),
  deviceOptions: () => call("POST", "/me/devices/options", { body: {} }),
  deviceVerify: (challengeId, credential) => call("POST", "/me/devices/verify", { body: { challengeId, credential } }),
  devPay: (dealId) => call("POST", `/dev/pay/${dealId}`),
};

// ---- money: the API speaks decimal strings ("1234.50"); never parse them as floats for math ----
export function parseAmount(input) {
  const clean = String(input).replace(/[$,\s]/g, "");
  return /^\d{1,7}(\.\d{1,2})?$/.test(clean) ? clean : null;
}
export function formatMxn(decimal) {
  const [pesos, cts = "00"] = String(decimal).split(".");
  const miles = pesos.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return cts === "00" ? `$${miles}` : `$${miles}.${cts.padEnd(2, "0")}`;
}
