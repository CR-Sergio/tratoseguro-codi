// The boundary: HTTP calls to the deal API and the capability tokens this browser holds.
// A token is the only proof of who you are in a deal, so it lives in localStorage and never in a log.

const KEY = "tratoseguro:v1";
const ACCOUNT_KEY = "tratoseguro:account:v1";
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
  if (r.status === 401 && data.error === "SESSION_INVALID") account.clear(); // expired or logged out elsewhere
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

// ---- the signed-in account: only the session token lives here, never a credential ----
export const account = {
  session() {
    try {
      return JSON.parse(localStorage.getItem(ACCOUNT_KEY) ?? "{}").session ?? "";
    } catch {
      return "";
    }
  },
  save(session, who) {
    try {
      localStorage.setItem(ACCOUNT_KEY, JSON.stringify({ session, who }));
    } catch {
      /* private mode: signed in until the page closes is not possible; they sign in again */
    }
  },
  who() {
    try {
      return JSON.parse(localStorage.getItem(ACCOUNT_KEY) ?? "{}").who ?? null;
    } catch {
      return null;
    }
  },
  clear() {
    try {
      localStorage.removeItem(ACCOUNT_KEY);
    } catch {
      /* nothing stored */
    }
  },
  skipped: () => localStorage.getItem("tratoseguro:sin-cuenta") === "1",
  skip() {
    try {
      localStorage.setItem("tratoseguro:sin-cuenta", "1");
    } catch {
      /* the choice only lasts this visit */
    }
  },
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

// ---- passkeys: the browser's WebAuthn, base64url on the wire ----
export const passkeysSupported = () => typeof window !== "undefined" && "PublicKeyCredential" in window && !!navigator.credentials;
const toBuf = (b64) => Uint8Array.from(window.atob(b64.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(b64.length / 4) * 4, "=")), (c) => c.charCodeAt(0)).buffer;
const toB64 = (buf) => window.btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");

export async function createPasskey(publicKey) {
  const cred = await navigator.credentials.create({
    publicKey: {
      ...publicKey,
      challenge: toBuf(publicKey.challenge),
      user: { ...publicKey.user, id: toBuf(publicKey.user.id) },
      excludeCredentials: (publicKey.excludeCredentials ?? []).map((c) => ({ ...c, id: toBuf(c.id) })),
    },
  });
  return {
    id: cred.id,
    rawId: toB64(cred.rawId),
    type: cred.type,
    response: { clientDataJSON: toB64(cred.response.clientDataJSON), attestationObject: toB64(cred.response.attestationObject) },
  };
}

export async function usePasskey(publicKey) {
  const cred = await navigator.credentials.get({ publicKey: { ...publicKey, challenge: toBuf(publicKey.challenge) } });
  const r = cred.response;
  return {
    id: cred.id,
    rawId: toB64(cred.rawId),
    type: cred.type,
    response: {
      clientDataJSON: toB64(r.clientDataJSON),
      authenticatorData: toB64(r.authenticatorData),
      signature: toB64(r.signature),
      userHandle: r.userHandle ? toB64(r.userHandle) : "",
    },
  };
}

// Claim each deal this browser holds a token for, once, after signing in. Failures stay quiet and retry next time.
export async function claimLocalDeals() {
  for (const s of sessions.all()) {
    if (!s.token || s.claimed) continue;
    try {
      await api.claim(s.dealId, s.token);
      sessions.save(s.dealId, { claimed: true });
    } catch (e) {
      if (e.status === 409) sessions.save(s.dealId, { claimed: true }); // already on an account: nothing to retry
    }
  }
}
