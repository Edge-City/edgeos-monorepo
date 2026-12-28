import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import type { ReactNode } from "react"
import { beforeEach, describe, expect, it, vi } from "vitest"

vi.mock("@/client", () => ({
  TenantsService: {
    createTenant: vi.fn(),
    updateTenant: vi.fn(),
    deleteTenant: vi.fn(),
  },
  PopupsService: { listPopups: vi.fn() },
}))
vi.mock("@tanstack/react-router", () => ({ useNavigate: () => vi.fn() }))
const mockUseAuth = vi.fn()
vi.mock("@/hooks/useAuth", () => ({ default: () => mockUseAuth() }))
vi.mock("@/hooks/useCustomToast", () => ({
  default: () => ({ showSuccessToast: vi.fn(), showErrorToast: vi.fn() }),
}))
vi.mock("@/hooks/useUnsavedChanges", () => ({
  useUnsavedChanges: () => ({ state: "unblocked" }),
  UnsavedChangesDialog: () => null,
}))
vi.mock("@/components/ui/image-upload", () => ({ ImageUpload: () => null }))

import { TenantsService } from "@/client"
import { TenantForm, validateConsentTermsUrl } from "./TenantForm"

const update = vi.mocked(TenantsService.updateTenant)
const tenant = {
  id: "tenant-1",
  name: "Acme",
  slug: "acme",
  custom_domain: null,
  custom_domain_active: false,
  landing_mode: "portal" as const,
  consent_terms_version: "v1",
  consent_terms_url: "https://example.com/terms",
  consent_privacy_url: null,
  newsletter_url: null,
  deleted: false,
}

function wrapper() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
}

const renderForm = () =>
  render(<TenantForm defaultValues={tenant} onSuccess={vi.fn()} />, {
    wrapper: wrapper(),
  })

beforeEach(() => {
  vi.clearAllMocks()
  update.mockResolvedValue(tenant as never)
})

describe("validateConsentTermsUrl", () => {
  it.each([
    "http://example.com",
    "https:example.com",
    "https://",
    "javascript:alert(1)",
    "/terms",
  ])("rejects %s", (value) => {
    expect(validateConsentTermsUrl(value)).toBeTruthy()
  })
  it("accepts empty and https URLs", () => {
    expect(validateConsentTermsUrl("")).toBeUndefined()
    expect(validateConsentTermsUrl("https://example.com/terms")).toBeUndefined()
  })
})

describe("TenantForm consent fields", () => {
  it("is hidden from non-admins", () => {
    mockUseAuth.mockReturnValue({ isAdmin: false, isSuperadmin: false })
    renderForm()
    expect(screen.queryByText("Terms version")).toBeNull()
  })

  it("prefills, and clearing both sends null to turn the prompt off", async () => {
    mockUseAuth.mockReturnValue({ isAdmin: true, isSuperadmin: false })
    const user = userEvent.setup()
    renderForm()
    const version = screen.getByPlaceholderText("e.g. 2026-12")
    const url = screen.getByPlaceholderText("https://example.com/terms")
    expect(version).toHaveValue("v1")
    expect(url).toHaveValue("https://example.com/terms")
    await user.clear(version)
    await user.clear(url)
    await user.click(screen.getByRole("button", { name: /save changes/i }))
    await waitFor(() => expect(update).toHaveBeenCalled())
    expect(update.mock.calls[0][0].requestBody).toMatchObject({
      consent_terms_version: null,
      consent_terms_url: null,
    })
  })

  it("omits unchanged consent fields from the update", async () => {
    mockUseAuth.mockReturnValue({ isAdmin: true, isSuperadmin: false })
    const user = userEvent.setup()
    renderForm()
    await user.click(screen.getByRole("button", { name: /save changes/i }))
    await waitFor(() => expect(update).toHaveBeenCalled())
    const body = update.mock.calls[0][0].requestBody
    expect(body).not.toHaveProperty("consent_terms_version")
    expect(body).not.toHaveProperty("consent_terms_url")
    expect(body).not.toHaveProperty("consent_privacy_url")
    expect(body).not.toHaveProperty("newsletter_url")
  })

  it("saves the privacy and newsletter URLs", async () => {
    mockUseAuth.mockReturnValue({ isAdmin: true, isSuperadmin: false })
    const user = userEvent.setup()
    renderForm()
    await user.type(
      screen.getByPlaceholderText("https://example.com/privacy"),
      "https://example.com/privacy",
    )
    await user.type(
      screen.getByPlaceholderText("https://news.example.com"),
      "https://news.example.com",
    )
    await user.click(screen.getByRole("button", { name: /save changes/i }))
    await waitFor(() => expect(update).toHaveBeenCalled())
    expect(update.mock.calls[0][0].requestBody).toMatchObject({
      consent_privacy_url: "https://example.com/privacy",
      newsletter_url: "https://news.example.com",
    })
  })

  it("blocks saving a non-https link", async () => {
    mockUseAuth.mockReturnValue({ isAdmin: true, isSuperadmin: false })
    const user = userEvent.setup()
    renderForm()
    const url = screen.getByPlaceholderText("https://example.com/terms")
    await user.clear(url)
    await user.type(url, "http://example.com/terms")
    await user.click(screen.getByRole("button", { name: /save changes/i }))
    expect(await screen.findByText(/starting with https:\/\//)).toBeTruthy()
    expect(update).not.toHaveBeenCalled()
  })
})
