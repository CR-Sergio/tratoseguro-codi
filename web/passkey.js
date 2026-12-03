// Passkeys in the browser: the WebAuthn ceremony, base64url on the wire (the server's contract in
// docs/design/accounts.md). No state here; app.js decides what to do with the result.

export const passkeysSupported = () => Boolean(window.PublicKeyCredential && navigator.credentials?.create);

const toBytes = (s) => Uint8Array.from(window.atob(s.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
const toB64 = (buf) => window.btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");

function creationOptions(pk) {
  return {
    ...pk,
    challenge: toBytes(pk.challenge),
    user: { ...pk.user, id: toBytes(pk.user.id) },
    excludeCredentials: (pk.excludeCredentials ?? []).map((c) => ({ ...c, id: toBytes(c.id) })),
  };
}

// What the server reads: the same fields the browser gives, every binary one as base64url.
function wire(cred) {
  const r = cred.response;
  const response = { clientDataJSON: toB64(r.clientDataJSON) };
  if (r.attestationObject) response.attestationObject = toB64(r.attestationObject);
  if (r.authenticatorData) response.authenticatorData = toB64(r.authenticatorData);
  if (r.signature) response.signature = toB64(r.signature);
  if (r.userHandle) response.userHandle = toB64(r.userHandle);
  return { id: cred.id, rawId: toB64(cred.rawId), type: cred.type, response };
}

export async function createPasskey(publicKey) {
  const cred = await navigator.credentials.create({ publicKey: creationOptions(publicKey) });
  return wire(cred);
}

export async function getPasskey(publicKey) {
  const cred = await navigator.credentials.get({ publicKey: { ...publicKey, challenge: toBytes(publicKey.challenge) } });
  return wire(cred);
}

// The person closed the sheet or the phone has no passkey for this site: not an error worth shouting about.
export const cancelled = (e) => e?.name === "NotAllowedError" || e?.name === "AbortError";
