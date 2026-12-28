import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import "@/i18n/config"
import { renderWithQueryClient } from "@/test/query"

const mocks = vi.hoisted(() => ({
  replace: vi.fn(),
  getMe: vi.fn(),
  submitConsent: vi.fn(),
  redirect: "" as string,
}))

vi.mock("next/navigation", async () => {
  const { createRouterMock } = await import("@/test/navigation")
  const router = createRouterMock({ replace: mocks.replace })
  return {
    useRouter: () => router,
    useSearchParams: () =>
      new URLSearchParams(mocks.redirect ? { redirect: mocks.redirect } : {}),
  }
})
vi.mock("@/client", () => ({
  ApiError: class ApiError extends Error {
    constructor(
      readonly status: number,
      readonly body: unknown,
    ) {
      super("api error")
    }
  },
  AuthService: {},
  HumansService: {
    getCurrentHumanInfo: mocks.getMe,
    submitConsent: mocks.submitConsent,
  },
}))
vi.mock("@/providers/tenantProvider", () => ({
  useTenant: () => ({ tenantId: "tenant-1", tenant: { name: "Acme" } }),
}))
vi.mock("@/providers/themeProvider", () => ({
  useResolvedTheme: () => ({ layout: { login_layout: "minimal" } }),
}))
vi.mock("@/components/ThemeBackgroundLayer", () => ({
  ThemeBackgroundLayer: () => null,
}))

import { ApiError } from "@/client"
import AuthPage from "./page"

const consent = (overrides: Record<string, unknown> = {}) => ({
  terms_version: "v1",
  terms_url: "https://example.com/terms",
  privacy_url: "https://example.com/privacy",
  needs_terms: true,
  ...overrides,
})
const me = (overrides?: Record<string, unknown>) => ({
  id: "h1",
  consent: consent(overrides),
})
const conflict = (code: string) =>
  new (ApiError as unknown as new (s: number, b: unknown) => Error)(409, {
    detail: { code },
  })

const box = () =>
  screen.findByRole("checkbox", {
    name: /^I agree to the Acme Terms of Service ?\.$/,
  })
const cont = () =>
  screen.getByRole("button", { name: "Continue" }) as HTMLButtonElement

afterEach(cleanup)
beforeEach(() => {
  vi.clearAllMocks()
  localStorage.setItem("token", "session")
  mocks.redirect = "/portal/summit/events?day=2"
  mocks.getMe.mockResolvedValue(me())
  mocks.submitConsent.mockResolvedValue(consent({ needs_terms: false }))
})

describe("login page terms step", () => {
  it("shows the unchecked box, linked documents and Sign out, and stays put", async () => {
    renderWithQueryClient(<AuthPage />)
    expect((await box()).getAttribute("aria-checked")).toBe("false")
    expect(cont().disabled).toBe(true)
    for (const [name, href] of [
      ["Acme Terms of Service", "https://example.com/terms"],
      ["Privacy Policy", "https://example.com/privacy"],
    ]) {
      const link = screen.getByRole("link", { name })
      expect(link.getAttribute("href")).toBe(href)
      expect(link.getAttribute("target")).toBe("_blank")
    }
    expect(screen.getByRole("button", { name: "Sign out" })).toBeTruthy()
    expect(screen.queryByRole("heading")).toBeNull()
    expect(screen.getByRole("form").textContent).toBe(
      "I agree to the Acme Terms of Service.Privacy PolicyContinueSign out",
    )
    expect(mocks.replace).not.toHaveBeenCalled()
  })

  it("saves the version and returns to the original page", async () => {
    mocks.getMe.mockResolvedValueOnce(me())
    // The refetch failing must not keep them on the step.
    mocks.getMe.mockRejectedValue(new Error("offline"))
    renderWithQueryClient(<AuthPage />)
    fireEvent.click(await box())
    fireEvent.click(cont())
    await waitFor(() =>
      expect(mocks.replace).toHaveBeenCalledWith("/portal/summit/events?day=2"),
    )
    expect(mocks.submitConsent).toHaveBeenCalledExactlyOnceWith({
      requestBody: { terms_version: "v1" },
    })
  })

  it("asks again, unchecked, when the version changed while open", async () => {
    mocks.getMe.mockResolvedValueOnce(me())
    mocks.getMe.mockResolvedValue(me({ terms_version: "v2" }))
    mocks.submitConsent.mockRejectedValueOnce(conflict("terms_version_stale"))
    renderWithQueryClient(<AuthPage />)
    fireEvent.click(await box())
    fireEvent.click(cont())
    await screen.findByText("The terms changed. Please review them again.")
    await waitFor(() => expect(mocks.getMe).toHaveBeenCalledTimes(2))
    expect((await box()).getAttribute("aria-checked")).toBe("false")
    expect(cont().disabled).toBe(true)
    fireEvent.click(await box())
    fireEvent.click(cont())
    await waitFor(() =>
      expect(mocks.submitConsent).toHaveBeenLastCalledWith({
        requestBody: { terms_version: "v2" },
      }),
    )
  })

  it.each([
    ["reauth_required", "Please sign in again."],
    ["something_else", "Couldn't save. Please try again."],
  ])("explains a %s failure", async (code, message) => {
    mocks.submitConsent.mockRejectedValue(conflict(code))
    renderWithQueryClient(<AuthPage />)
    fireEvent.click(await box())
    fireEvent.click(cont())
    expect((await screen.findByText(message)).getAttribute("role")).toBe(
      "alert",
    )
    expect(mocks.replace).not.toHaveBeenCalled()
  })

  it.each([
    [
      "someone already accepted",
      () => mocks.getMe.mockResolvedValue(me({ needs_terms: false })),
    ],
    [
      "a profile that fails to load",
      () => mocks.getMe.mockRejectedValue(new Error("down")),
    ],
  ])("sends %s on to the requested page", async (_name, arrange) => {
    arrange()
    renderWithQueryClient(<AuthPage />)
    await waitFor(() =>
      expect(mocks.replace).toHaveBeenCalledWith("/portal/summit/events?day=2"),
    )
    expect(screen.queryByRole("checkbox")).toBeNull()
  })

  it("does not follow an outside return address", async () => {
    mocks.redirect = "//evil.example"
    mocks.getMe.mockResolvedValue(me({ needs_terms: false }))
    renderWithQueryClient(<AuthPage />)
    await waitFor(() => expect(mocks.replace).toHaveBeenCalledWith("/portal"))
  })
})
