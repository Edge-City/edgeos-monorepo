import { beforeEach, describe, expect, it } from "vitest"

import { kioskAuthorization, kioskCredentials } from "./kiosk-auth"

const API = "https://api.example.com"
const POPUP = "11111111-1111-1111-1111-111111111111"
const url = (path: string, base = API) => `${base}/api/v1${path}`
const auth = (method: string, path: string, base = API) =>
  kioskAuthorization(method, url(path, base), API)

describe("kiosk request allowlist", () => {
  beforeEach(() => {
    kioskCredentials.clearAll()
    const gen = kioskCredentials.generation()
    kioskCredentials.setStaff("staff-t", gen)
    kioskCredentials.setDevice("device-t", gen)
    kioskCredentials.setGrant("grant-t", gen)
  })

  it("maps each kiosk route to exactly its own credential", () => {
    expect(auth("GET", "/popups/check-in/list")).toBe("Bearer staff-t")
    expect(auth("POST", `/waivers/${POPUP}/kiosk/session`)).toBe(
      "Bearer staff-t",
    )
    for (const path of [
      "kiosk/unlock",
      "kiosk/revoke",
      "kiosk/attendees",
      "door",
      "kiosk/handoff",
    ]) {
      expect(auth("POST", `/waivers/${POPUP}/${path}`)).toBe("Bearer device-t")
    }
    expect(auth("GET", `/waivers/${POPUP}/kiosk/handoff`)).toBe(
      "Bearer grant-t",
    )
    expect(auth("POST", `/waivers/${POPUP}/kiosk/handoff/cancel`)).toBe(
      "Bearer grant-t",
    )
    expect(auth("POST", `/waivers/${POPUP}/kiosk/abc/sign`)).toBe(
      "Bearer grant-t",
    )
  })

  it("gives no bearer to anything else, staff routes included", () => {
    expect(auth("GET", `/waivers/${POPUP}/roster`)).toBeNull()
    expect(auth("POST", `/waivers/${POPUP}/roster/search`)).toBeNull()
    expect(auth("GET", `/waivers/${POPUP}/kiosk/session`)).toBeNull()
    expect(auth("DELETE", `/waivers/${POPUP}/kiosk/handoff`)).toBeNull()
    expect(auth("POST", "/users/me")).toBeNull()
    expect(auth("POST", `/waivers/${POPUP}/kiosk/a/b/sign`)).toBeNull()
  })

  it("gives no bearer to another origin, even on an allowlisted path", () => {
    expect(
      auth(
        "POST",
        `/waivers/${POPUP}/kiosk/unlock`,
        "https://evil.example.net",
      ),
    ).toBeNull()
    expect(
      kioskAuthorization("GET", "https://evil.example.net/x", API),
    ).toBeNull()
  })

  it("setters refuse a stale generation", () => {
    const gen = kioskCredentials.generation()
    kioskCredentials.invalidate()
    expect(kioskCredentials.setStaff("late", gen)).toBe(false)
    expect(kioskCredentials.isCurrent(gen)).toBe(false)
  })
})

describe("background revoke", () => {
  it("uses the detached device token and never clears a later owner's slot", () => {
    kioskCredentials.clearAll()
    kioskCredentials.setDevice("device-a", kioskCredentials.generation())
    const first = kioskCredentials.detachDeviceForRevoke()
    expect(first).toBe("device-a")
    expect(kioskCredentials.hasDevice()).toBe(false)
    expect(auth("POST", `/waivers/${POPUP}/kiosk/revoke`)).toBe(
      "Bearer device-a",
    )
    // The page is torn down; the revoke still has its credential.
    kioskCredentials.clearAll()
    expect(auth("POST", `/waivers/${POPUP}/kiosk/revoke`)).toBe(
      "Bearer device-a",
    )

    // A later activation locks again before the first revoke settles.
    kioskCredentials.setDevice("device-b", kioskCredentials.generation())
    kioskCredentials.detachDeviceForRevoke()
    kioskCredentials.clearRevoke(first)
    expect(auth("POST", `/waivers/${POPUP}/kiosk/revoke`)).toBe(
      "Bearer device-b",
    )
    kioskCredentials.clearRevoke("device-b")
    expect(auth("POST", `/waivers/${POPUP}/kiosk/revoke`)).toBeNull()
  })
})
