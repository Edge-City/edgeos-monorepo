import { cleanup, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

const state = vi.hoisted(() => ({
  pathname: "/portal/summit",
  data: undefined as unknown,
}))
vi.mock("next/navigation", () => ({ usePathname: () => state.pathname }))
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, opts?: { count?: number }) =>
      opts?.count === undefined ? key : `${key}:${opts.count}`,
  }),
}))
vi.mock("@/providers/cityProvider", () => ({
  useCityProvider: () => ({
    getCity: () => ({ slug: "summit", name: "Summit", waivers_enabled: true }),
  }),
}))
vi.mock("@/hooks/useWaiverStatus", () => ({
  useWaiverStatus: () => ({ data: state.data }),
}))

import WaiverReminder from "./WaiverReminder"

const status = (attendees: { status: string; required: boolean }[]) => ({
  version: { id: "v1" },
  attendees: attendees.map((a, i) => ({ attendee_id: String(i), ...a })),
})

describe("WaiverReminder", () => {
  afterEach(cleanup)

  it("shows while a required attendee is missing or outdated", () => {
    state.data = status([
      { status: "signed", required: true },
      { status: "outdated", required: true },
    ])
    render(<WaiverReminder />)
    expect(screen.getByText("waivers.banner_body:1")).toBeTruthy()
    expect(screen.getByRole("link").getAttribute("href")).toBe(
      "/portal/summit/waivers",
    )
  })

  it("hides when everyone is signed, not required, or on the waiver page", () => {
    state.data = status([
      { status: "signed", required: true },
      { status: "missing", required: false },
    ])
    const { container, rerender } = render(<WaiverReminder />)
    expect(container.firstChild).toBeNull()
    state.data = status([{ status: "missing", required: true }])
    state.pathname = "/portal/summit/waivers"
    rerender(<WaiverReminder />)
    expect(container.firstChild).toBeNull()
    state.pathname = "/portal/summit"
  })
})
