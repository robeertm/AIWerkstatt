/**
 * Passkey helpers without React or the DOM, so `node --test frontend/tests/` can pin them.
 * The server sends and expects every binary field as base64url text; the browser API wants ArrayBuffers.
 */

export function b64urlToBytes(s: string): Uint8Array {
  const pad = '='.repeat((4 - (s.length % 4)) % 4)
  const bin = atob(s.replace(/-/g, '+').replace(/_/g, '/') + pad)
  const out = new Uint8Array(bin.length)
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i)
  return out
}

export function bytesToB64url(b: ArrayBuffer | Uint8Array | null | undefined): string {
  if (!b) return ''
  const u = b instanceof Uint8Array ? b : new Uint8Array(b)
  let bin = ''
  for (let i = 0; i < u.length; i++) bin += String.fromCharCode(u[i])
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

const buf = (s: string): ArrayBuffer => {
  const u = b64urlToBytes(s)
  return u.buffer.slice(u.byteOffset, u.byteOffset + u.byteLength) as ArrayBuffer
}

type Json = Record<string, unknown>
type Descriptor = { id: string; [k: string]: unknown }
const descriptors = (list: unknown): Json[] | undefined =>
  Array.isArray(list) ? (list as Descriptor[]).map((d) => ({ ...d, id: buf(d.id) })) : undefined

/** The server answers `{publicKey: {...}}` or the bare options; both come out as plain options. */
const inner = (o: unknown): Json => {
  const x = (o || {}) as Json
  return (x.publicKey && typeof x.publicKey === 'object' ? x.publicKey : x) as Json
}

/** Creation options (registration): challenge, user.id and excludeCredentials[].id become ArrayBuffers. */
export function decodeCreationOptions(o: unknown): Json {
  const p = { ...inner(o) }
  p.challenge = buf(String(p.challenge || ''))
  if (p.user && typeof p.user === 'object') p.user = { ...(p.user as Json), id: buf(String((p.user as Json).id || '')) }
  const ex = descriptors(p.excludeCredentials)
  if (ex) p.excludeCredentials = ex
  return p
}

/** Request options (sign-in, confirmation): challenge and allowCredentials[].id become ArrayBuffers. */
export function decodeRequestOptions(o: unknown): Json {
  const p = { ...inner(o) }
  p.challenge = buf(String(p.challenge || ''))
  const al = descriptors(p.allowCredentials)
  if (al) p.allowCredentials = al
  return p
}

type Cred = {
  id: string; rawId: ArrayBuffer; type: string
  response: { clientDataJSON: ArrayBuffer; attestationObject?: ArrayBuffer; authenticatorData?: ArrayBuffer; signature?: ArrayBuffer; userHandle?: ArrayBuffer | null }
}

/** A registration credential as the JSON the server expects. */
export function encodeAttestation(c: Cred) {
  return {
    id: c.id, rawId: bytesToB64url(c.rawId), type: c.type,
    response: { clientDataJSON: bytesToB64url(c.response.clientDataJSON), attestationObject: bytesToB64url(c.response.attestationObject) },
  }
}

/** A sign-in credential as the JSON the server expects. */
export function encodeAssertion(c: Cred) {
  return {
    id: c.id, rawId: bytesToB64url(c.rawId), type: c.type,
    response: {
      clientDataJSON: bytesToB64url(c.response.clientDataJSON),
      authenticatorData: bytesToB64url(c.response.authenticatorData),
      signature: bytesToB64url(c.response.signature),
      userHandle: c.response.userHandle ? bytesToB64url(c.response.userHandle) : null,
    },
  }
}
