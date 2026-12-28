import { cleanup, screen } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { renderWithQueryClient } from "@/test/query"
import ConsentGate from "./ConsentGate"

const mocks = vi.hoisted(() => ({
  user: null as unknown,
  replace: vi.fn(),
}))

vi.mock("next/navigation", async () => {
  const { createRouterMock } = await import("@/test/navigation")
  const router = createRouterMock({ replace: mocks.replace })
  return { useRouter: () => router }
})
vi.mock("@/hooks/useAuth", () => ({
  default: () => ({ user: mocks.user }),
}))

const owing = {
  consent: { needs_terms: true, terms_version: "v1" },
}

function setup(user: unknown) {
  mocks.user = user
  renderWithQueryClient(
    <ConsentGate>
      <p>portal content</p>
    </ConsentGate>,
  )
}

afterEach(cleanup)
beforeEach(() => {
  vi.clearAllMocks()
  window.history.replaceState(null, "", "/portal/summit/events?day=2#list")
})

describe("ConsentGate", () => {
  it("sends someone who owes consent to login with the page preserved, without showing it", () => {
    setup(owing)
    expect(screen.queryByText("portal content")).toBeNull()
    expect(mocks.replace).toHaveBeenCalledExactlyOnceWith(
      `/auth?redirect=${encodeURIComponent("/portal/summit/events?day=2#list")}`,
    )
  })

  it.each([
    ["accepted", { consent: { needs_terms: false, terms_version: "v1" } }],
    ["a tenant with the prompt off", { consent: undefined }],
    ["a profile that did not load", null],
  ])("shows the page for %s", (_name, user) => {
    setup(user)
    expect(screen.getByText("portal content")).toBeTruthy()
    expect(mocks.replace).not.toHaveBeenCalled()
  })
})
