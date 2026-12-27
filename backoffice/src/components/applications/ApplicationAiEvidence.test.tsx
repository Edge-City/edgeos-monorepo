import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import type { ReactNode } from "react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { ApplicationAiEvidence } from "./ApplicationAiEvidence"
import { formatScore } from "./ApplicationAiEvidenceView"
import {
  type EvidenceReport,
  followUps,
  safeHttpUrl,
} from "./applicationAiEvidenceModel"

vi.mock("@/hooks/useAuth", () => ({
  default: () => ({ user: { id: "user-1" } }),
}))
vi.mock("@/contexts/WorkspaceContext", () => ({
  useWorkspace: () => ({ effectiveTenantId: "tenant-1" }),
}))

const report: EvidenceReport = {
  version: "application-evidence-v1",
  revision: "r1",
  created: Date.UTC(2026, 11, 17, 12),
  expires: Date.UTC(2026, 11, 24, 12),
  state: "Reviewed",
  project: {
    name: "Thimble Ferry",
    status: "reported",
    description: "Runs repair clinics.",
    quote: "<b>We run clinics.</b>",
    source: "Application · Plans",
    url: "",
    question: "Who attends the clinics?",
  },
  lead: "Lead text.",
  read: "Read text.",
  ask: "who attends the  clinics?",
  notice: "Check each source.",
  sources: [
    { label: "About page", url: "https://example.org/about", note: "Public." },
    { label: "Bad link", url: "javascript:alert(1)", note: "" },
  ],
  questions: [
    { question: "Practical offer?", value: 0, evidence: "Offers nothing yet." },
    { question: "Uses feedback?", value: null, evidence: "" },
    { question: "Shares tools?", value: 7.5, evidence: "Brings tools." },
  ],
  overall: { score: 7.5, scored_count: 2, question_count: 3, min_scored: 5 },
}

function renderPanel(client?: QueryClient) {
  const qc = client ?? new QueryClient()
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={qc}>{children}</QueryClientProvider>
  )
  return render(<ApplicationAiEvidence applicationId="app" popupId="pop" />, {
    wrapper,
  })
}

const fetchMock = vi.fn()
beforeEach(() => {
  fetchMock.mockReset()
  vi.stubGlobal("fetch", fetchMock)
})
afterEach(() => vi.unstubAllGlobals())

const ok = (body: unknown) =>
  Promise.resolve({ ok: true, status: 200, json: async () => body })
const status = (code: number) =>
  Promise.resolve({ ok: false, status: code, json: async () => ({}) })

describe("helpers", () => {
  it("treats 0 as a score and null as unknown", () => {
    expect(formatScore(0)).toBe("0/10")
    expect(formatScore(7.5)).toBe("7.5/10")
    expect(formatScore(null)).toBe("Not rated")
  })

  it("only links http(s)", () => {
    expect(safeHttpUrl("https://example.org/a")).toBe("https://example.org/a")
    expect(safeHttpUrl("javascript:alert(1)")).toBeNull()
    expect(safeHttpUrl("")).toBeNull()
  })

  it("dedupes the project question and the ask", () => {
    expect(followUps(report)).toEqual(["Who attends the clinics?"])
    expect(followUps({ ...report, ask: "Bring tools?" })).toEqual([
      "Who attends the clinics?",
      "Bring tools?",
    ])
    expect(
      followUps({
        ...report,
        ask: "",
        project: { ...report.project, question: "" },
      }),
    ).toEqual([])
  })
})

describe("ApplicationAiEvidence", () => {
  it("resolves brief citations without treating a link or form answer as verification", async () => {
    fetchMock.mockReturnValue(
      ok({
        ...report,
        project: {
          ...report.project,
          status: "verified",
          url: "https://example.org/project",
        },
        brief: {
          who: { text: "Runs the ferry.", evidence_ids: ["project"] },
          plans: { text: "Bring tools.", evidence_ids: ["form"] },
          done: { text: "Hosted a workshop.", evidence_ids: ["source:1"] },
          missing: { text: "No dates.", evidence_ids: [] },
        },
      }),
    )
    renderPanel()
    expect(await screen.findByText("Runs the ferry.")).toBeInTheDocument()
    expect(screen.getByText("Bring tools.")).toBeInTheDocument()
    expect(screen.getByText("Hosted a workshop.")).toBeInTheDocument()
    expect(screen.getByText("No dates.")).toBeInTheDocument()
    expect(
      screen.getByRole("link", { name: /Thimble Ferry · Verified/ }),
    ).toHaveAttribute("href", "https://example.org/project")
    expect(screen.getByRole("link", { name: "About page" })).toHaveAttribute(
      "href",
      "https://example.org/about",
    )
    expect(screen.getByText("Application answers").closest("a")).toBeNull()
    expect(screen.getAllByText("Unverified")).toHaveLength(2)
    expect(screen.queryByText(report.lead)).toBeNull()
    fireEvent.click(screen.getByRole("button", { name: /Show questions/ }))
    expect(screen.getByText(report.lead)).toBeInTheDocument()
    expect(screen.getByText(report.read)).toBeInTheDocument()
  })

  it("keeps legacy context distinct from plans and discloses questions and sources on demand", async () => {
    fetchMock.mockReturnValue(ok(report))
    renderPanel()

    expect(await screen.findByText("Who they are")).toBeInTheDocument()
    expect(screen.getByText(report.lead)).toBeInTheDocument()
    expect(screen.getByText(report.read)).toBeInTheDocument()
    expect(screen.queryByText(/What they want/)).toBeNull()
    expect(screen.getByText(report.state)).toBeInTheDocument()
    expect(screen.getByText(report.notice)).toBeInTheDocument()
    expect(
      screen.getByText("Thimble Ferry · Self-reported").closest("a"),
    ).toBeNull()
    expect(screen.getByText("Unverified")).toBeInTheDocument()
    expect(screen.queryByText("Practical offer?")).toBeNull()
    expect(screen.queryByText(/Expires/)).toBeNull()
    const toggle = screen.getByRole("button", {
      name: /AI score: 7.5 out of 10.*from 2 of 3 questions/,
    })
    expect(toggle).toHaveAttribute("aria-expanded", "false")
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute("aria-expanded", "true")
    expect(screen.getByText(/Generated .*Expires/)).toBeInTheDocument()
    expect(screen.getByText("Practical offer?")).toBeInTheDocument()
    expect(screen.getByText("0/10")).toBeInTheDocument()
    expect(screen.getByText("7.5/10")).toBeInTheDocument()
    expect(screen.getByText("Not rated")).toBeInTheDocument()
    expect(screen.queryByText("Verified")).toBeNull()
    expect(screen.queryByText(/checked/i)).toBeNull()
    expect(screen.getByText("<b>We run clinics.</b>")).toBeInTheDocument()
    expect(screen.getByText("Offers nothing yet.")).toBeInTheDocument()
    expect(screen.getAllByText("Who attends the clinics?")).toHaveLength(1)

    const link = screen.getByRole("link", { name: "About page" })
    expect(link).toHaveAttribute("target", "_blank")
    expect(link).toHaveAttribute("rel", "noopener noreferrer")
    expect(screen.queryByRole("link", { name: "Bad link" })).toBeNull()
    expect(screen.getByText("Bad link")).toBeInTheDocument()
    fireEvent.click(toggle)
    expect(screen.queryByText("Practical offer?")).toBeNull()

    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe("/api/ai/applications/app/evidence?popup_id=pop")
    expect(init.headers["X-Tenant-Id"]).toBe("tenant-1")
  })

  it("shows an unknown project as unknown, with no description or verified claim", async () => {
    fetchMock.mockReturnValue(
      ok({
        ...report,
        project: {
          ...report.project,
          status: "unknown",
          description: "",
          quote: "",
          source: "",
        },
        overall: {
          score: null,
          scored_count: 2,
          question_count: 3,
          min_scored: 5,
        },
      }),
    )
    renderPanel()
    expect(
      await screen.findByRole("button", {
        name: /not enough information.*from 2 of 3 questions/,
      }),
    ).toBeInTheDocument()
    expect(screen.queryByText("Verified")).toBeNull()
    expect(screen.getByText(/Thimble Ferry · Unknown/)).toBeInTheDocument()
    expect(screen.queryByText("Who they are")).toBeNull()
  })

  it("aborts the request on unmount and does not reuse an earlier report on reopen", async () => {
    const client = new QueryClient()
    let aborted = false
    fetchMock.mockImplementationOnce(
      (_url: string, init: { signal: AbortSignal }) =>
        new Promise(() => {
          init.signal.addEventListener("abort", () => {
            aborted = true
          })
        }),
    )
    const first = renderPanel(client)
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1))
    first.unmount()
    await waitFor(() => expect(aborted).toBe(true))

    fetchMock.mockReturnValueOnce(ok(report))
    const second = renderPanel(client)
    await screen.findByText(report.lead)
    second.unmount()

    fetchMock.mockReturnValueOnce(new Promise(() => {}))
    renderPanel(client)
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3))
    expect(screen.queryByText(report.lead)).toBeNull()
    expect(screen.getByText("Loading…")).toBeInTheDocument()
  })

  it("shows a quiet empty state for a null report", async () => {
    fetchMock.mockReturnValue(ok(null))
    renderPanel()
    expect(await screen.findByText("No report yet.")).toBeInTheDocument()
  })

  it("offers a retry on a service error", async () => {
    fetchMock.mockReturnValue(status(502))
    renderPanel()
    expect(
      await screen.findByText("Unable to load AI evidence."),
    ).toBeInTheDocument()
  })

  for (const code of [403, 404]) {
    it(`hides on ${code}`, async () => {
      fetchMock.mockReturnValue(status(code))
      const { container } = renderPanel()
      await waitFor(() => expect(container).toBeEmptyDOMElement())
    })
  }
})
