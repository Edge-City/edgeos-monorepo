import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { render, screen, waitFor } from "@testing-library/react"
import type { ReactNode } from "react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import {
  ApplicationAiEvidence,
  type EvidenceReport,
  followUps,
  formatOverall,
  formatScore,
  safeHttpUrl,
} from "@/components/applications/ApplicationAiEvidence"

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
    expect(formatScore(null)).toBe("Unknown")
  })

  it("always shows overall with its coverage", () => {
    const base = { question_count: 20, min_scored: 5 }
    expect(formatOverall({ ...base, score: 6.8, scored_count: 12 })).toBe(
      "6.8/10 from 12 of 20 questions",
    )
    expect(formatOverall({ ...base, score: null, scored_count: 2 })).toBe(
      "Unknown from 2 of 20 questions",
    )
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
  it("renders exactly what the report says, as plain text with safe links", async () => {
    fetchMock.mockReturnValue(ok(report))
    renderPanel()

    expect(await screen.findByText("Practical offer?")).toBeInTheDocument()
    expect(screen.getByText("0/10")).toBeInTheDocument()
    expect(screen.getByText("7.5/10")).toBeInTheDocument()
    expect(screen.getByText("Unknown")).toBeInTheDocument()
    expect(screen.getByText("7.5/10 from 2 of 3 questions")).toBeInTheDocument()
    expect(screen.getByText("Self-reported")).toBeInTheDocument()
    expect(screen.queryByText(/checked/i)).toBeNull()
    expect(screen.getByText("<b>We run clinics.</b>")).toBeInTheDocument()
    expect(screen.getByText("Offers nothing yet.")).toBeInTheDocument()
    expect(screen.getAllByText("Who attends the clinics?")).toHaveLength(1)

    const link = screen.getByRole("link", { name: "About page" })
    expect(link).toHaveAttribute("target", "_blank")
    expect(link).toHaveAttribute("rel", "noopener noreferrer")
    expect(screen.queryByRole("link", { name: "Bad link" })).toBeNull()
    expect(screen.getByText("Bad link")).toBeInTheDocument()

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
      await screen.findByText("Unknown from 2 of 3 questions"),
    ).toBeInTheDocument()
    expect(screen.queryByText("Verified")).toBeNull()
    expect(screen.getAllByText("Unknown").length).toBeGreaterThan(0)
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
    await screen.findByText("Practical offer?")
    second.unmount()

    fetchMock.mockReturnValueOnce(new Promise(() => {}))
    renderPanel(client)
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3))
    expect(screen.queryByText("Practical offer?")).toBeNull()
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
