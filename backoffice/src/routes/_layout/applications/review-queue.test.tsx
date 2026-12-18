import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { act, render, screen, waitFor } from "@testing-library/react"
import { useSyncExternalStore } from "react"
import { beforeEach, describe, expect, it, vi } from "vitest"

const ids = (...list: string[]) =>
  list.map((id) => ({ id, status: "in review" }))

const h = vi.hoisted(() => {
  const store = {
    search: {} as { application_id?: string },
    listeners: new Set<() => void>(),
    replaceCalls: [] as unknown[],
  }
  return {
    store,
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
  ApplicationReviewsService: {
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
  useWorkspace: () => h.workspace,
}))
vi.mock("@/hooks/useAuth", () => ({
  default: () => h.auth,
}))
vi.mock("@/components/ApplicationDetail", () => ({
  ApplicationDetail: (props: {
    application: { id: string }
    onReviewSuccess: () => void
    onReviewComplete?: (id: string) => void
  }) => {
    h.detail = props
    return <div data-testid="current">{props.application.id}</div>
  },
}))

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
    expect(current()).toBe("a")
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

  it("falls back once, with a notice, for a link that isn't in the queue", async () => {
    h.store.search = { application_id: "zzz" }
    mount()
    await waitFor(() => expect(current()).toBe("a"))
    expect(h.store.search.application_id).toBe("a")
    expect(screen.getByText(/isn't in your queue/)).toBeTruthy()
  })
})
