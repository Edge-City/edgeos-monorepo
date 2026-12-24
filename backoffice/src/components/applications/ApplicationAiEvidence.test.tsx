import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import type { ReactNode } from "react"
import { describe, expect, it, vi } from "vitest"

import {
  ApiError,
  type ApplicationEvidencePublic,
  ApplicationEvidenceService,
} from "@/client"
import { ApplicationAiEvidence } from "@/components/applications/ApplicationAiEvidence"
import {
  formatCoverage,
  formatScore,
  formatScoreLine,
} from "@/components/applications/ApplicationAiEvidenceView"
import {
  groupQuestions,
  safeHttpUrl,
} from "@/components/applications/applicationAiEvidenceModel"

vi.mock("@/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/client")>()
  return {
    ...actual,
    ApplicationEvidenceService: { getApplicationEvidence: vi.fn() },
    PopupsService: {
      getPopup: vi.fn().mockResolvedValue({ name: "Edge City NY 2027" }),
    },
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
      source_url: null,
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

const withBrief: ApplicationEvidencePublic = {
  ...report,
  brief: {
    who: { text: "Sam runs repair clinics.", evidence_ids: ["org", "form"] },
    plans: { text: "Teach a clinic.", evidence_ids: ["form"] },
    done: null,
    missing: { text: "No teaching history found.", evidence_ids: [] },
  },
  evidence_model: "Sample text, written by hand",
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
  it("treats 0 as a score and null as not rated", () => {
    expect(formatScore(0)).toBe("0/10")
    expect(formatScore(7.5)).toBe("7.5/10")
    expect(formatScore(null)).toBe("Not rated")
  })

  it("never turns a missing score into a low one", () => {
    const base = { total: 20, minScored: 5 }
    expect(formatScoreLine({ ...base, score: 8.14, scored: 12 })).toBe(
      "AI score: 8.1 out of 10",
    )
    expect(formatScoreLine({ ...base, score: 0, scored: 6 })).toBe(
      "AI score: 0.0 out of 10",
    )
    expect(formatScoreLine({ ...base, score: null, scored: 2 })).toBe(
      "AI score: not enough information",
    )
    expect(formatCoverage({ ...base, score: null, scored: 2 })).toBe(
      "from 2 of 20 questions",
    )
  })

  it("only links http(s)", () => {
    expect(safeHttpUrl("https://example.org/a")).toBe("https://example.org/a")
    expect(safeHttpUrl("javascript:alert(1)")).toBeNull()
    expect(safeHttpUrl(null)).toBeNull()
  })

  it("groups by name in order of first appearance, keeping question order", () => {
    const groups = groupQuestions(report.questions)
    expect(groups.map((g) => g.group)).toEqual(["Contribution", "Learning"])
    expect(groups[0].questions.map((q) => q.key)).toEqual(["a", "c"])
  })
})

describe("ApplicationAiEvidence", () => {
  it("shows the brief, with sources only for outside facts", async () => {
    get.mockResolvedValue(withBrief as never)
    renderPanel()

    expect(await screen.findByText("Who they are")).toBeInTheDocument()
    expect(
      screen.getByText("What they want to do at Edge City NY 2027"),
    ).toBeInTheDocument()
    expect(screen.getByText("Sam runs repair clinics.")).toBeInTheDocument()
    expect(screen.getByText("What we couldn't find")).toBeInTheDocument()
    expect(screen.getByText("What to ask them")).toBeInTheDocument()
    expect(screen.getByText("AI score: 7.5 out of 10")).toBeInTheDocument()
    expect(
      screen.getByText(/Evidence: Sample text, written by hand/),
    ).toBeInTheDocument()

    // Outside source is linked; the applicant's own answers are not listed.
    const link = screen.getByRole("link", { name: "About page" })
    expect(link).toHaveAttribute("target", "_blank")
    expect(link).toHaveAttribute("rel", "noopener noreferrer")
    expect(screen.queryByText("Application · Plans")).toBeNull()
    // Rubric content stays out of the main view.
    expect(screen.queryByText("Practical offer?")).toBeNull()
    expect(screen.queryByText("Contribution")).toBeNull()
  })

  it("marks an unverified outside source", async () => {
    const unverified = {
      ...withBrief,
      items: withBrief.items.map((i) =>
        i.id === "org" ? { ...i, verified: false } : i,
      ),
      questions: [],
    }
    get.mockResolvedValue(unverified as never)
    renderPanel()
    expect(await screen.findByText("Unverified")).toBeInTheDocument()
  })

  it("opens the questions from the score line with the keyboard", async () => {
    get.mockResolvedValue(withBrief as never)
    renderPanel()
    const toggle = await screen.findByRole("button", { name: /AI score/ })
    expect(toggle).toHaveAttribute("aria-expanded", "false")
    expect(screen.queryByText("Practical offer?")).toBeNull()

    toggle.focus()
    await userEvent.keyboard("{Enter}")
    expect(toggle).toHaveAttribute("aria-expanded", "true")
    expect(screen.getByText(/The AI rates each question/)).toBeInTheDocument()
    expect(screen.getByText("Practical offer?")).toBeInTheDocument()
    expect(screen.getAllByText("Contribution")).toHaveLength(1)
    expect(screen.getByText("0/10")).toBeInTheDocument()
    expect(screen.getByText("Not rated")).toBeInTheDocument()
    expect(screen.getByText("Brings tools.")).toBeInTheDocument()
    expect(screen.getByText("<b>I can teach a clinic.</b>")).toBeInTheDocument()
    expect(
      screen.getByText("from 2 of 3 questions", { exact: false }),
    ).toBeInTheDocument()
    expect(screen.queryByRole("link", { name: /Plans/ })).toBeNull()
  })

  it("falls back to organization and plans for reports without a brief", async () => {
    get.mockResolvedValue({
      ...report,
      plans: { summary: "Teach a clinic.", evidence_ids: ["form"] },
    } as never)
    renderPanel()
    expect(await screen.findByText("Runs repair clinics.")).toBeInTheDocument()
    expect(screen.getByText("Teach a clinic.")).toBeInTheDocument()
    expect(screen.getByText("What to ask them")).toBeInTheDocument()
    expect(screen.queryByText("What we couldn't find")).toBeNull()
    expect(screen.queryByText("What they've done before")).toBeNull()
  })

  it("omits empty sections and reads a missing score as not enough information", async () => {
    get.mockResolvedValue({
      ...report,
      organization: null,
      plans: null,
      follow_ups: [],
      overall: {
        score: null,
        scored_count: 2,
        question_count: 20,
        min_scored: 5,
      },
    } as never)
    renderPanel()
    expect(
      await screen.findByText("AI score: not enough information"),
    ).toBeInTheDocument()
    expect(screen.getByText("(from 2 of 20 questions)")).toBeInTheDocument()
    expect(screen.queryByText("Who they are")).toBeNull()
    expect(screen.queryByText("What to ask them")).toBeNull()
    expect(screen.queryByText(/out of 10/)).toBeNull()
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
    expect(await screen.findByText("Runs repair clinics.")).toBeInTheDocument()
    second.unmount()

    // Open 3 does not show the report from open 2 while it refetches.
    get.mockReturnValueOnce(
      Object.assign(new Promise<never>(() => {}), {
        cancel: vi.fn(),
      }) as never,
    )
    renderPanel(client)
    await waitFor(() => expect(get).toHaveBeenCalledTimes(3))
    expect(screen.queryByText("Runs repair clinics.")).toBeNull()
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
