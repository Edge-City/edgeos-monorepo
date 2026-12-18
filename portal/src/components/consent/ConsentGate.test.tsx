import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { queryKeys } from "@/lib/query-keys"
import { createTestQueryClient, renderWithQueryClient } from "@/test/query"
import ConsentGate from "./ConsentGate"

const mocks = vi.hoisted(() => ({
  user: null as unknown,
  logout: vi.fn(),
  record: vi.fn(),
}))

vi.mock("@/client", () => {
  class ApiError extends Error {
    status: number
    body: unknown
    constructor(status: number, body: unknown) {
      super("api error")
      this.status = status
      this.body = body
    }
  }
  return {
    ApiError,
    HumansService: { submitConsent: mocks.record },
  }
})
vi.mock("@/hooks/useAuth", () => ({
  default: () => ({ user: mocks.user, logout: mocks.logout }),
}))
vi.mock("@/providers/tenantProvider", () => ({
  useTenant: () => ({ tenant: { name: "Acme" } }),
}))
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}))

const consent = (overrides: Record<string, unknown> = {}) => ({
  terms_version: "v1",
  terms_url: "https://example.com/terms",
  needs_terms: true,
  ask_updates: true,
  ...overrides,
})

function setup(consentValue: unknown) {
  mocks.user = { id: "h1", consent: consentValue }
  const queryClient = createTestQueryClient()
  const invalidate = vi.spyOn(queryClient, "invalidateQueries")
  const view = renderWithQueryClient(<ConsentGate />, { queryClient })
  return { invalidate, rerender: view.rerender }
}

const terms = () =>
  screen.getByRole("checkbox", { name: "consent.terms_label" })
const updates = () =>
  screen.getByRole("checkbox", { name: "consent.updates_label" })
const cont = () => screen.getByRole("button", { name: "consent.continue" })

afterEach(cleanup)
beforeEach(() => {
  vi.clearAllMocks()
  mocks.record.mockResolvedValue({})
})

describe("ConsentGate", () => {
  it("renders nothing when terms are not needed or consent is absent", () => {
    setup(consent({ needs_terms: false }))
    expect(screen.queryByRole("dialog")).toBeNull()
    cleanup()
    setup(undefined)
    expect(screen.queryByRole("dialog")).toBeNull()
  })

  it("shows a labelled dialog that Escape does not dismiss", () => {
    setup(consent())
    const dialog = screen.getByRole("dialog", { name: "consent.title" })
    fireEvent.keyDown(dialog, { key: "Escape" })
    expect(screen.getByRole("dialog")).toBeTruthy()
    const link = screen.getByRole("link", { name: /consent.terms_link/ })
    expect(link.getAttribute("href")).toBe("https://example.com/terms")
    expect(link.getAttribute("target")).toBe("_blank")
    expect(link.getAttribute("rel")).toContain("noopener")
  })

  it("keeps Continue disabled until the terms are checked", () => {
    setup(consent())
    expect((cont() as HTMLButtonElement).disabled).toBe(true)
    fireEvent.click(terms())
    expect((cont() as HTMLButtonElement).disabled).toBe(false)
  })

  it("hides the updates box when not asked and submits null", async () => {
    const { invalidate } = setup(consent({ ask_updates: false }))
    expect(
      screen.queryByRole("checkbox", { name: "consent.updates_label" }),
    ).toBeNull()
    fireEvent.click(terms())
    fireEvent.click(cont())
    await waitFor(() =>
      expect(mocks.record).toHaveBeenCalledWith({
        requestBody: { terms_version: "v1", updates_opt_in: null },
      }),
    )
    await waitFor(() =>
      expect(invalidate).toHaveBeenCalledWith({
        queryKey: queryKeys.profile.current,
      }),
    )
  })

  it("leaves the updates box unchecked by default and submits false", async () => {
    setup(consent())
    expect(updates().getAttribute("aria-checked")).toBe("false")
    fireEvent.click(terms())
    fireEvent.click(cont())
    await waitFor(() =>
      expect(mocks.record).toHaveBeenCalledWith({
        requestBody: { terms_version: "v1", updates_opt_in: false },
      }),
    )
  })

  it("submits true when the updates box is ticked", async () => {
    setup(consent())
    fireEvent.click(terms())
    fireEvent.click(updates())
    fireEvent.click(cont())
    await waitFor(() =>
      expect(mocks.record).toHaveBeenCalledWith({
        requestBody: { terms_version: "v1", updates_opt_in: true },
      }),
    )
  })

  it("on a stale-terms 409 refetches, keeps the modal and asks again", async () => {
    const { ApiError } = await import("@/client")
    mocks.record.mockRejectedValue(
      new (ApiError as unknown as new (s: number, b: unknown) => Error)(409, {
        detail: { code: "terms_version_stale" },
      }),
    )
    const { invalidate } = setup(consent())
    fireEvent.click(terms())
    fireEvent.click(cont())
    const alert = await screen.findByText("consent.error_stale")
    expect(alert.closest('[role="alert"]')).toBeTruthy()
    expect(invalidate).toHaveBeenCalledWith({
      queryKey: queryKeys.profile.current,
    })
    expect(screen.getByRole("dialog")).toBeTruthy()
    expect(terms().getAttribute("aria-checked")).toBe("false")
    expect((cont() as HTMLButtonElement).disabled).toBe(true)
  })

  it("resets the checkbox and submits the new version after a refresh", async () => {
    const { rerender } = setup(consent())
    fireEvent.click(terms())
    expect(terms().getAttribute("aria-checked")).toBe("true")
    mocks.user = { id: "h1", consent: consent({ terms_version: "v2" }) }
    rerender(<ConsentGate />)
    expect(terms().getAttribute("aria-checked")).toBe("false")
    expect((cont() as HTMLButtonElement).disabled).toBe(true)
    fireEvent.click(terms())
    fireEvent.click(cont())
    await waitFor(() =>
      expect(mocks.record).toHaveBeenCalledWith({
        requestBody: { terms_version: "v2", updates_opt_in: false },
      }),
    )
  })

  it("on terms_not_configured refetches and closes once needs_terms is false", async () => {
    const { ApiError } = await import("@/client")
    mocks.record.mockRejectedValue(
      new (ApiError as unknown as new (s: number, b: unknown) => Error)(409, {
        detail: { code: "terms_not_configured" },
      }),
    )
    const { invalidate, rerender } = setup(consent())
    fireEvent.click(terms())
    fireEvent.click(cont())
    await waitFor(() =>
      expect(invalidate).toHaveBeenCalledWith({
        queryKey: queryKeys.profile.current,
      }),
    )
    mocks.user = { id: "h1", consent: consent({ needs_terms: false }) }
    rerender(<ConsentGate />)
    expect(screen.queryByRole("dialog")).toBeNull()
  })

  it("on reauth_required shows the sign-in message and keeps Sign out", async () => {
    const { ApiError } = await import("@/client")
    mocks.record.mockRejectedValue(
      new (ApiError as unknown as new (s: number, b: unknown) => Error)(409, {
        detail: { code: "reauth_required" },
      }),
    )
    setup(consent())
    fireEvent.click(terms())
    fireEvent.click(cont())
    const msg = await screen.findByText("consent.error_reauth")
    expect(msg.closest('[role="alert"]')).toBeTruthy()
    fireEvent.click(screen.getByRole("button", { name: "consent.sign_out" }))
    expect(mocks.logout).toHaveBeenCalled()
  })

  it("signs out from the secondary action", () => {
    setup(consent())
    fireEvent.click(screen.getByRole("button", { name: "consent.sign_out" }))
    expect(mocks.logout).toHaveBeenCalled()
  })
})
