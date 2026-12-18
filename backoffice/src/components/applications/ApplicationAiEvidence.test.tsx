import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { render, screen, waitFor } from "@testing-library/react"
import type { ReactNode } from "react"
import { describe, expect, it, vi } from "vitest"

import {
  ApiError,
  type ApplicationEvidencePublic,
  ApplicationEvidenceService,
} from "@/client"
import {
  ApplicationAiEvidence,
  formatOverall,
  formatScore,
  groupQuestions,
  safeHttpUrl,
} from "@/components/applications/ApplicationAiEvidence"

vi.mock("@/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/client")>()
  return {
    ...actual,
    ApplicationEvidenceService: { getApplicationEvidence: vi.fn() },
  }
})

vi.mock("@/hooks/useAuth", () => ({
  default: () => ({ user: { id: "user-1" } }),
}))
vi.mock("@/contexts/WorkspaceContext", () => ({
  useWorkspace: () => ({ effectiveTenantId: "tenant-1" }),
}))

const report: ApplicationEvidencePublic = {
  overall: { score: 7.5, scored_count: 2, question_count: 3, min_scored: 5 },
  organization: { summary: "Runs repair clinics.", evidence_ids: ["org"] },
  plans: null,
  items: [
    {
      id: "org",
      claim: "Runs repair clinics.",
      source_title: "About page",
      source_url: "https://example.org/about",
      excerpt: null,
      verified: true,
    },
    {
      id: "form",
      claim: "Offers a clinic.",
      source_title: "Application · Plans",
      source_url: "javascript:alert(1)",
      excerpt: "<b>I can teach a clinic.</b>",
      verified: false,
    },
  ],
  questions: [
    {
      key: "a",
      group: "Contribution",
      question: "Practical offer?",
      score: 0,
      rationale: null,
      evidence_ids: ["form"],
    },
    {
      key: "b",
      group: "Learning",
      question: "Uses feedback?",
      score: null,
      rationale: null,
      evidence_ids: [],
    },
    {
      key: "c",
      group: "Contribution",
      question: "Shares tools?",
      score: 7.5,
      rationale: "Brings tools.",
      evidence_ids: ["org", "missing"],
    },
  ],
  follow_ups: ["What tools should people bring?"],
  rubric_version: "ec-contribution-v1",
  generated_at: "2026-12-17T12:00:00Z",
  evidence_model: "Fictional demo",
  scoring_model: "Fictional demo",
}

function newClient() {
  return new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
}

function renderPanel(client = newClient()) {
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  return render(<ApplicationAiEvidence applicationId="app" popupId="pop" />, {
    wrapper,
  })
}

const get = vi.mocked(ApplicationEvidenceService.getApplicationEvidence)

describe("helpers", () => {
  it("treats 0 as a score and null as unknown", () => {
    expect(formatScore(0)).toBe("0/10")
    expect(formatScore(7.5)).toBe("7.5/10")
    expect(formatScore(9.96)).toBe("9.96/10")
    expect(formatScore(8)).toBe("8/10")
    expect(formatScore(null)).toBe("Unknown")
  })

  it("always shows overall with its coverage", () => {
    const base = { question_count: 20, min_scored: 5 }
    expect(formatOverall({ ...base, score: 6.8, scored_count: 12 })).toBe(
      "6.8/10 from 12 of 20 questions",
    )
    expect(formatOverall({ ...base, score: 0, scored_count: 6 })).toBe(
      "0.0/10 from 6 of 20 questions",
    )
    expect(formatOverall({ ...base, score: null, scored_count: 2 })).toBe(
      "Unknown from 2 of 20 questions",
    )
  })

  it("only links http(s)", () => {
    expect(safeHttpUrl("https://example.org/a")).toBe("https://example.org/a")
    expect(safeHttpUrl("javascript:alert(1)")).toBeNull()
    expect(safeHttpUrl("data:text/html,x")).toBeNull()
    expect(safeHttpUrl(null)).toBeNull()
  })

  it("groups only consecutive runs, keeping supplied order", () => {
    expect(groupQuestions(report.questions).map((g) => g.group)).toEqual([
      "Contribution",
      "Learning",
      "Contribution",
    ])
  })
})

describe("ApplicationAiEvidence", () => {
  it("renders the report as plain text with safe links", async () => {
    get.mockResolvedValue(report as never)
    renderPanel()

    expect(await screen.findByText("Practical offer?")).toBeInTheDocument()
    expect(screen.getByText("0/10")).toBeInTheDocument()
    expect(screen.getByText("7.5/10 from 2 of 3 questions")).toBeInTheDocument()
    expect(
      screen.getByText("Unknown", { selector: "span" }),
    ).toBeInTheDocument()
    expect(screen.getByText("<b>I can teach a clinic.</b>")).toBeInTheDocument()

    const link = screen.getByRole("link", { name: "About page" })
    expect(link).toHaveAttribute("target", "_blank")
    expect(link).toHaveAttribute("rel", "noopener noreferrer")
    expect(screen.queryByRole("link", { name: /Plans/ })).toBeNull()
    expect(screen.getByText("Unverified")).toBeInTheDocument()
    expect(get).toHaveBeenCalledWith({ applicationId: "app", popupId: "pop" })
  })

  it("cancels an in-flight request on unmount and never reuses it or an earlier report on reopen", async () => {
    get.mockClear()
    const client = newClient()

    // Open 1 is still loading when the panel closes.
    const cancelFirst = vi.fn()
    get.mockReturnValueOnce(
      Object.assign(new Promise<never>(() => {}), {
        cancel: cancelFirst,
      }) as never,
    )
    const first = renderPanel(client)
    await waitFor(() => expect(get).toHaveBeenCalledTimes(1))
    first.unmount()
    expect(cancelFirst).toHaveBeenCalledTimes(1)

    // Open 2 makes a fresh request and shows loading, then its own result.
    let release: (value: never) => void = () => {}
    get.mockReturnValueOnce(
      Object.assign(
        new Promise<never>((resolve) => {
          release = resolve
        }),
        { cancel: vi.fn() },
      ) as never,
    )
    const second = renderPanel(client)
    await waitFor(() => expect(get).toHaveBeenCalledTimes(2))
    expect(screen.getByText("Loading…")).toBeInTheDocument()
    release(report as never)
    expect(await screen.findByText("Practical offer?")).toBeInTheDocument()
    second.unmount()

    // Open 3 does not show the report from open 2 while it refetches.
    get.mockReturnValueOnce(
      Object.assign(new Promise<never>(() => {}), {
        cancel: vi.fn(),
      }) as never,
    )
    renderPanel(client)
    await waitFor(() => expect(get).toHaveBeenCalledTimes(3))
    expect(screen.queryByText("Practical offer?")).toBeNull()
    expect(screen.getByText("Loading…")).toBeInTheDocument()
  })

  it("shows a quiet empty state for a null report", async () => {
    get.mockResolvedValue(null as never)
    renderPanel()
    expect(await screen.findByText("No report yet.")).toBeInTheDocument()
  })

  for (const status of [403, 404]) {
    it(`hides on ${status}`, async () => {
      get.mockRejectedValue(
        new ApiError(
          { method: "GET", url: "/x" },
          { url: "/x", ok: false, status, statusText: "", body: {} },
          "refused",
        ),
      )
      const { container } = renderPanel()
      await waitFor(() => expect(container).toBeEmptyDOMElement())
    })
  }
})
