// Credentials for the waiver kiosk live in module memory only. Nothing is ever
// written to localStorage or sessionStorage: a reload or a closed tab ends the
// kiosk session and the next person must sign in as staff again.
//
// Three independent bearer credentials exist and each API route accepts only
// its own audience, so the request interceptor picks one by method and path:
//   staff  - bootstrap only (list gatherings, POST kiosk/session), then dropped
//   device - search, door, handoff creation, unlock, revoke
//   grant  - read handoff, sign, cancel (one attendee, one published version)

type Credentials = {
  staff: string | null
  device: string | null
  grant: string | null
  // Grant being spent by a background cancel; outlives clearGrant until settled.
  cancel: string | null
  // Device credential being spent by a background revoke (Lock kiosk).
  revoke: string | null
}

const credentials: Credentials = {
  staff: null,
  device: null,
  grant: null,
  cancel: null,
  revoke: null,
}

// Generation token. Every async kiosk callback captures it before its request
// and must find it unchanged afterwards before writing state or credentials.
// It moves on unmount, session end, and every lock (handoff end), so a late
// reply can never resurrect a credential or a screen that was already torn down.
let generation = 0

export const isKioskPath = (pathname: string) =>
  pathname === "/waiver-kiosk" || pathname.startsWith("/waiver-kiosk/")

export const kioskCredentials = {
  generation: () => generation,
  isCurrent: (token: number) => token === generation,
  /** Invalidate every in-flight callback without touching credentials. */
  invalidate() {
    generation += 1
  },
  hasStaff: () => credentials.staff !== null,
  hasDevice: () => credentials.device !== null,
  hasGrant: () => credentials.grant !== null,
  /** Setters refuse a stale generation and report whether they stored. */
  setStaff(token: string, gen: number) {
    if (gen !== generation) return false
    credentials.staff = token
    return true
  },
  setDevice(token: string, gen: number) {
    if (gen !== generation) return false
    credentials.device = token
    return true
  },
  setGrant(token: string, gen: number) {
    if (gen !== generation) return false
    credentials.grant = token
    return true
  },
  clearStaff() {
    credentials.staff = null
  },
  clearGrant() {
    credentials.grant = null
  },
  /** Move the grant aside so a background cancel can still use it. */
  detachGrantForCancel() {
    credentials.cancel = credentials.grant
    credentials.grant = null
  },
  clearCancel() {
    credentials.cancel = null
  },
  /**
   * Move the device credential aside for a background revoke and return it.
   * clearAll leaves it alone: it is spent by exactly one request.
   */
  detachDeviceForRevoke() {
    const token = credentials.device
    credentials.revoke = token
    credentials.device = null
    return token
  },
  /** Only the revoke that owns the slot may clear it (a later one may hold it). */
  clearRevoke(token: string | null) {
    if (credentials.revoke === token) credentials.revoke = null
  },
  clearAll() {
    generation += 1
    credentials.staff = null
    credentials.device = null
    credentials.grant = null
    credentials.cancel = null
  },
}

const STAFF_SESSION_KEYS = ["access_token", "waiver_kiosk_token"]

/**
 * Remove every persistent staff credential from this browser. The kiosk calls
 * this on page mount and on every entry path, so a backoffice session can
 * never survive in storage while the kiosk runs.
 */
export function removeStoredStaffSessions() {
  for (const key of STAFF_SESSION_KEYS) {
    localStorage.removeItem(key)
    sessionStorage.removeItem(key)
  }
}

type Kind = "staff" | "device" | "grant" | "cancel" | "revoke"

const SEG = "[^/]+"
const W = `^/api/v1/waivers/${SEG}`

// The only requests the kiosk page may authenticate, by method and exact path.
const ALLOWLIST: { method: string; path: RegExp; kind: Kind }[] = [
  { method: "GET", path: /^\/api\/v1\/popups\/check-in\/list$/, kind: "staff" },
  { method: "POST", path: new RegExp(`${W}/kiosk/session$`), kind: "staff" },
  { method: "POST", path: new RegExp(`${W}/kiosk/unlock$`), kind: "device" },
  { method: "POST", path: new RegExp(`${W}/kiosk/revoke$`), kind: "revoke" },
  { method: "POST", path: new RegExp(`${W}/kiosk/attendees$`), kind: "device" },
  { method: "POST", path: new RegExp(`${W}/door$`), kind: "device" },
  { method: "POST", path: new RegExp(`${W}/kiosk/handoff$`), kind: "device" },
  { method: "GET", path: new RegExp(`${W}/kiosk/handoff$`), kind: "grant" },
  {
    method: "POST",
    path: new RegExp(`${W}/kiosk/handoff/cancel$`),
    kind: "cancel",
  },
  {
    method: "POST",
    path: new RegExp(`${W}/kiosk/${SEG}/sign$`),
    kind: "grant",
  },
]

/**
 * Which credential a request on the kiosk page carries. Requests to any
 * origin other than the configured API origin, and requests that match no
 * allowlist entry, get no bearer at all.
 */
export function kioskAuthorization(
  method: string,
  url: string,
  apiBase: string,
): string | null {
  let target: URL
  let api: URL
  try {
    target = new URL(url, window.location.origin)
    api = new URL(apiBase || window.location.origin, window.location.origin)
  } catch {
    return null
  }
  if (target.origin !== api.origin) return null
  const verb = method.toUpperCase()
  const entry = ALLOWLIST.find(
    (item) => item.method === verb && item.path.test(target.pathname),
  )
  if (!entry) return null
  const token =
    entry.kind === "cancel"
      ? (credentials.cancel ?? credentials.grant)
      : entry.kind === "revoke"
        ? (credentials.revoke ?? credentials.device)
        : credentials[entry.kind]
  return token ? `Bearer ${token}` : null
}
