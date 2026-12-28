import { cleanup, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const mocks = vi.hoisted(() => ({
  role: "admin",
  status: vi.fn(),
  tenant: vi.fn(),
  subscribers: vi.fn(),
  optOuts: vi.fn(),
  queue: vi.fn(),
  downloadCsv: vi.fn(),
  errorToast: vi.fn(),
  successToast: vi.fn(),
}))

vi.mock("@/client", () => ({
  HumansService: {
    getNewsletterStatus: mocks.status,
    uploadNewsletterSubscribers: mocks.subscribers,
    uploadNewsletterOptOuts: mocks.optOuts,
    exportNewsletterQueue: mocks.queue,
  },
  TenantsService: { getTenant: mocks.tenant },
}))
vi.mock("@/hooks/useAuth", () => ({
  default: () => ({ user: { role: mocks.role, tenant_id: "t1" } }),
}))
vi.mock("@/hooks/useCustomToast", () => ({
  default: () => ({
    showSuccessToast: mocks.successToast,
    showErrorToast: mocks.errorToast,
  }),
}))
vi.mock("@/lib/export", () => ({ downloadCsv: mocks.downloadCsv }))

import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { render } from "@testing-library/react"
import { NewsletterDialog } from "./NewsletterDialog"

const status = (overrides = {}) => ({
  subscribers: 12,
  opted_out: 3,
  list_updated_at: "2026-12-20T12:00:00Z",
  opt_outs_updated_at: "2026-12-20T12:00:00Z",
  queued: 2,
  ready: true,
  ...overrides,
})

async function open() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  render(
    <QueryClientProvider client={client}>
      <NewsletterDialog />
    </QueryClientProvider>,
  )
  await userEvent.click(screen.getByRole("button", { name: "Newsletter" }))
}

afterEach(cleanup)
beforeEach(() => {
  vi.clearAllMocks()
  mocks.role = "admin"
  mocks.status.mockResolvedValue(status())
  mocks.tenant.mockResolvedValue({ newsletter_url: "https://news.example.com" })
})

describe("NewsletterDialog", () => {
  it.each(["superadmin", "operator", "viewer"])("is hidden for %s", (role) => {
    mocks.role = role
    render(<NewsletterDialog />)
    expect(screen.queryByRole("button")).toBeNull()
  })

  it.each([
    ["On", {}, "https://news.example.com", null],
    ["Off", {}, null, "Add a Newsletter URL to the organization."],
    [
      "Off",
      { list_updated_at: null, ready: false },
      "https://news.example.com",
      "Upload the subscriber list.",
    ],
    [
      "Off",
      { opt_outs_updated_at: null, ready: false },
      "https://news.example.com",
      "Upload the opt-out list.",
    ],
    [
      "Off",
      { ready: false },
      "https://news.example.com",
      "The subscriber list is more than 14 days old.",
    ],
  ])("says the popup is %s", async (state, overrides, url, reason) => {
    mocks.status.mockResolvedValue(status(overrides))
    mocks.tenant.mockResolvedValue({ newsletter_url: url })
    await open()
    expect(await screen.findByText(`Popup: ${state}`)).toBeTruthy()
    if (reason) expect(screen.getByText(`· ${reason}`)).toBeTruthy()
  })

  it("uploads each list and shows the returned counts", async () => {
    mocks.subscribers.mockResolvedValue({
      ...status({ subscribers: 40 }),
      skipped: 2,
    })
    mocks.optOuts.mockResolvedValue({
      ...status({ opted_out: 9 }),
      skipped: 0,
    })
    await open()
    const file = new File(["email\n"], "list.csv", { type: "text/csv" })
    await userEvent.upload(
      await screen.findByLabelText("Upload subscriber list", {
        selector: "input",
      }),
      file,
    )
    expect(await screen.findByText("Subscribers: 40")).toBeTruthy()
    expect(mocks.subscribers).toHaveBeenCalledWith({ formData: { file } })
    expect(mocks.successToast).toHaveBeenCalledWith(
      "Subscribers uploaded. Skipped 2 invalid or blank rows.",
    )
    await userEvent.upload(
      screen.getByLabelText("Upload opt-out list", { selector: "input" }),
      file,
    )
    expect(await screen.findByText("Opted out: 9")).toBeTruthy()
  })

  it("explains a rejected file", async () => {
    mocks.subscribers.mockRejectedValue({
      body: { detail: { code: "empty_subscribers" } },
    })
    await open()
    await userEvent.upload(
      await screen.findByLabelText("Upload subscriber list", {
        selector: "input",
      }),
      new File(["email\n"], "list.csv", { type: "text/csv" }),
    )
    await waitFor(() =>
      expect(mocks.errorToast).toHaveBeenCalledWith(
        "The file has no email addresses.",
      ),
    )
  })

  it("downloads the queue CSV", async () => {
    mocks.queue.mockResolvedValue("email\nmember@example.com\n")
    await open()
    await userEvent.click(
      await screen.findByRole("button", { name: "Download CSV" }),
    )
    await waitFor(() =>
      expect(mocks.downloadCsv).toHaveBeenCalledWith(
        "newsletter-queue",
        "email\nmember@example.com\n",
      ),
    )
  })
})
