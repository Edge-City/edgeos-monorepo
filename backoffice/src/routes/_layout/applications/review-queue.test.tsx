import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react"
import { useSyncExternalStore } from "react"
import { beforeEach, describe, expect, it, vi } from "vitest"
import type * as DetailModule from "@/components/ApplicationDetail"

const ids = (...list: string[]) =>
  list.map((id) => ({
    id,
    status: "in review",
    popup_id: "popup-1",
    human: { first_name: id },
  }))

const h = vi.hoisted(() => {
  const store = {
    search: {} as { application_id?: string },
    listeners: new Set<() => void>(),
    replaceCalls: [] as unknown[],
  }
  return {
    store,
    realDetail: false,
    canVote: true,
    submit: vi.fn(async () => ({})),
    get: vi.fn(),
    select: vi.fn(),
    reviews: [] as { reviewer_id: string }[],
    auth: { isOperatorOrAbove: true },
    workspace: {
      isContextReady: true,
      selectedPopupId: "popup-1" as string | null,
    },
    queue: [] as { id: string }[],
    gate: null as Promise<void> | null,
    detail: {} as Record<string, unknown>,
  }
})

vi.mock("@/client", () => ({
  ApplicationsService: { getApplication: h.get },
  PopupsService: {
    listPopups: async () => ({ results: ids("popup-1", "popup-2") }),
    getPopup: async () => ({}),
  },
  FormFieldsService: { getApplicationSchema: async () => ({}) },
  ApprovalStrategiesService: { getApprovalStrategy: async () => ({}) },
  ApplicationReviewsService: {
    submitReview: h.submit,
    getReviewSummary: async () => ({
      reviews: h.reviews,
      total_reviews: h.reviews.length,
      can_vote: h.canVote,
    }),
    listPendingReviews: vi.fn(async () => {
      await h.gate
      return { results: h.queue, paging: { total: h.queue.length } }
    }),
  },
}))

vi.mock("@tanstack/react-router", () => ({
  createFileRoute: () => (options: object) => ({
    ...options,
    fullPath: "/applications/review-queue",
    useSearch: () =>
      useSyncExternalStore(
        (cb) => {
          h.store.listeners.add(cb)
          return () => h.store.listeners.delete(cb)
        },
        () => h.store.search,
      ),
  }),
  useNavigate: () => (opts: { search: { application_id?: string } }) => {
    h.store.replaceCalls.push(opts)
    h.store.search = opts.search.application_id
      ? { application_id: opts.search.application_id }
      : {}
    for (const l of h.store.listeners) l()
  },
  Link: ({ children }: { children: React.ReactNode }) => (
    <span>{children}</span>
  ),
}))

vi.mock("@/contexts/WorkspaceContext", () => ({
  useWorkspace: () => ({ ...h.workspace, setSelectedPopupId: h.select }),
}))
vi.mock("@/hooks/useAuth", () => ({
  default: () => ({ ...h.auth, user: { id: "me" } }),
}))
vi.mock("@/components/applications/ApplicationCommentThread", () => ({
  ApplicationCommentThread: () => null,
}))
vi.mock("@/components/applications/ApplicationRelatedRecords", () => ({
  ApplicationRelatedRecords: () => null,
}))
vi.mock("@/components/ApplicationDetail", async (importOriginal) => {
  const { ApplicationDetail } = await importOriginal<typeof DetailModule>()
  return {
    ApplicationDetail: (
      props: React.ComponentProps<typeof ApplicationDetail>,
    ) => {
      h.detail = { ...props }
      return h.realDetail ? (
        <ApplicationDetail {...props} />
      ) : (
        <div data-testid="current">{props.application.id}</div>
      )
    },
  }
})

import { ApplicationReviewsService } from "@/client"
import { Route } from "./review-queue"

const Page = (Route as unknown as { component: () => React.ReactElement })
  .component

function mount() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity } },
  })
  harnessClient = client
  const view = render(<Harness />)
  return {
    client,
    unmount: view.unmount,
    rerender: () => view.rerender(<Harness />),
  }
}

function Harness() {
  return (
    <QueryClientProvider client={harnessClient}>
      <Page />
    </QueryClientProvider>
  )
}
let harnessClient: QueryClient

const current = () => screen.getByTestId("current").textContent
const detail = () =>
  h.detail as {
    onReviewSuccess: () => void
    onReviewComplete: (id: string) => void
  }

beforeEach(() => {
  h.store.search = {}
  h.realDetail = false
  h.get.mockReset()
  h.select.mockClear()
  h.submit.mockClear()
  h.canVote = true
  h.reviews = []
  h.store.replaceCalls = []
  h.queue = ids("a", "b", "c")
  h.gate = null
  h.auth = { isOperatorOrAbove: true }
  h.workspace = { isContextReady: true, selectedPopupId: "popup-1" }
  vi.mocked(ApplicationReviewsService.listPendingReviews).mockClear()
})

describe("review queue deep link", () => {
  it("keeps the link through a cold start until the gathering and user are known", async () => {
    h.store.search = { application_id: "b" }
    // Persisted selection present but the signed-in user (role) not loaded yet:
    // the queue query is disabled and must not read as an empty queue.
    h.auth = { isOperatorOrAbove: false }
    const view = mount()
    await new Promise((r) => setTimeout(r, 50))
    expect(h.store.replaceCalls).toEqual([])
    expect(h.store.search.application_id).toBe("b")
    // Gathering not selected yet either.
    h.workspace = { isContextReady: false, selectedPopupId: null }
    view.rerender()
    expect(h.store.replaceCalls).toEqual([])
    // Both arrive.
    h.auth = { isOperatorOrAbove: true }
    h.workspace = { isContextReady: true, selectedPopupId: "popup-1" }
    view.rerender()
    await waitFor(() => expect(current()).toBe("b"))
    expect(h.store.replaceCalls).toEqual([])
    expect(h.store.search.application_id).toBe("b")
  })

  it("opens the linked application and keeps the URL on it", async () => {
    h.store.search = { application_id: "b" }
    mount()
    await waitFor(() => expect(current()).toBe("b"))
    expect(h.store.search.application_id).toBe("b")
  })

  it("saving a scholarship decision refreshes without leaving the application", async () => {
    h.store.search = { application_id: "b" }
    const { client } = mount()
    await waitFor(() => expect(current()).toBe("b"))
    const invalidate = vi.spyOn(client, "invalidateQueries")
    act(() => detail().onReviewSuccess())
    expect(invalidate).toHaveBeenCalled()
    expect(current()).toBe("b")
    expect(h.store.search.application_id).toBe("b")
  })

  it("moves to the next application after a vote or skip", async () => {
    h.store.search = { application_id: "b" }
    mount()
    await waitFor(() => expect(current()).toBe("b"))
    act(() => detail().onReviewComplete("b"))
    await waitFor(() => expect(h.store.search.application_id).toBe("c"))
  })

  it("clears the link when the last application is reviewed, even while the queue refetches", async () => {
    h.queue = ids("a")
    h.store.search = { application_id: "a" }
    mount()
    await waitFor(() => expect(current()).toBe("a"))
    let release = () => {}
    h.gate = new Promise<void>((resolve) => {
      release = resolve
    })
    h.queue = []
    act(() => {
      detail().onReviewSuccess()
      detail().onReviewComplete("a")
    })
    // Cached data still lists "a" while the refetch is in flight.
    await waitFor(() => expect(h.store.search.application_id).toBeUndefined())
    expect(screen.queryByTestId("current")).toBeNull()
    await act(async () => {
      release()
    })
    await waitFor(() => expect(screen.getByText("All caught up!")).toBeTruthy())
    expect(h.store.search.application_id).toBeUndefined()
  })

  it("does not navigate for a review that finishes after the reviewer moved on", async () => {
    h.store.search = { application_id: "a" }
    mount()
    await waitFor(() => expect(current()).toBe("a"))
    const staleComplete = detail().onReviewComplete
    act(() => {
      h.store.search = { application_id: "b" }
      for (const l of h.store.listeners) l()
    })
    await waitFor(() => expect(current()).toBe("b"))
    const before = h.store.replaceCalls.length
    act(() => staleComplete("a"))
    expect(h.store.replaceCalls.length).toBe(before)
    expect(h.store.search.application_id).toBe("b")
  })

  it("does not navigate for a review that finishes after leaving the queue", async () => {
    h.store.search = { application_id: "a" }
    const { unmount } = mount()
    await waitFor(() => expect(current()).toBe("a"))
    const complete = detail().onReviewComplete
    const before = h.store.replaceCalls.length
    unmount()
    complete("a")
    expect(h.store.replaceCalls.length).toBe(before)
  })

  it("opens a skipped application, even with an empty queue", async () => {
    h.queue = []
    h.store.search = { application_id: "s" }
    h.get.mockResolvedValue({ ...ids("s")[0], skipped_by_me: true })
    mount()
    await waitFor(() => expect(current()).toBe("s"))
    expect(screen.getByText(/You skipped/)).toBeTruthy()
    expect(h.store.replaceCalls).toEqual([])
  })

  it("shows a teammate’s link outside my pending queue", async () => {
    h.store.search = { application_id: "t" }
    h.get.mockResolvedValue(ids("t")[0])
    h.reviews = [{ reviewer_id: "me" }]
    mount()
    await screen.findByText(/already reviewed/)
    expect(current()).toBe("t")
    expect(h.store.replaceCalls).toEqual([])
  })

  it("opens a decided application without voting controls", async () => {
    h.realDetail = true
    h.store.search = { application_id: "t" }
    h.get.mockResolvedValue({ ...ids("t")[0], status: "rejected" })
    mount()
    await screen.findByText("Application status: rejected.")
    expect(screen.queryByText("Approve")).toBeNull()
    expect(screen.queryByText("Skip")).toBeNull()
  })

  it("never substitutes a pending applicant for an unknown id", async () => {
    h.store.search = { application_id: "zzz" }
    h.get.mockRejectedValue(new Error("Not found"))
    mount()
    await screen.findByText("Application unavailable")
    expect(screen.queryByTestId("current")).toBeNull()
    expect(h.store.replaceCalls).toEqual([])
    fireEvent.click(screen.getByText("Go to queue"))
    await waitFor(() => expect(current()).toBe("a"))
  })

  it("switches to the linked gathering before rendering", async () => {
    h.store.search = { application_id: "x" }
    h.get.mockResolvedValue({ ...ids("x")[0], popup_id: "popup-2" })
    const view = mount()
    await waitFor(() => expect(h.select).toHaveBeenCalledWith("popup-2"))
    expect(screen.queryByTestId("current")).toBeNull()
    h.workspace.selectedPopupId = "popup-2"
    h.queue = ids("y", "x")
    view.rerender()
    await waitFor(() => expect(current()).toBe("x"))
    expect(h.store.replaceCalls).toEqual([])
  })

  it("does not select an inaccessible gathering", async () => {
    h.store.search = { application_id: "x" }
    h.get.mockResolvedValue({ ...ids("x")[0], popup_id: "private" })
    mount()
    await screen.findByText("Application unavailable")
    expect(h.select).not.toHaveBeenCalled()
    expect(screen.queryByTestId("current")).toBeNull()
  })

  it("keeps skip but hides voting for a non-reviewer on an override flow", async () => {
    h.realDetail = true
    h.canVote = false
    h.store.search = { application_id: "x" }
    h.get.mockResolvedValue(ids("x")[0])
    const { client } = mount()
    await screen.findAllByText("Skip")
    await waitFor(() => expect(client.isFetching()).toBe(0))
    expect(screen.queryByText("Approve")).toBeNull()
    expect(screen.queryByText("Reject")).toBeNull()
  })

  it("submits for the displayed applicant even when the queue refetches during confirmation", async () => {
    h.realDetail = true
    h.store.search = { application_id: "b" }
    const { client } = mount()
    fireEvent.click((await screen.findAllByText("Approve"))[0])
    const dialog = await screen.findByRole("dialog")
    expect(dialog.textContent).toContain('"b')
    h.queue = ids("c", "a", "b")
    await act(() => client.invalidateQueries({ queryKey: ["pending-reviews"] }))
    await screen.findByText("3 / 3")
    fireEvent.click(within(dialog).getByText("Approve"))
    await waitFor(() =>
      expect(h.submit).toHaveBeenCalledWith({
        applicationId: "b",
        requestBody: { decision: "yes" },
      }),
    )
  })

  it("keeps the same person when a refetch removes them from pending", async () => {
    h.store.search = { application_id: "b" }
    h.get.mockResolvedValue({ ...ids("b")[0], skipped_by_me: true })
    const { client } = mount()
    await waitFor(() => expect(current()).toBe("b"))
    h.queue = ids("c", "a")
    await act(() => client.invalidateQueries({ queryKey: ["pending-reviews"] }))
    await screen.findByText(/You skipped/)
    expect(current()).toBe("b")
    expect(h.store.replaceCalls).toEqual([])
  })
})
