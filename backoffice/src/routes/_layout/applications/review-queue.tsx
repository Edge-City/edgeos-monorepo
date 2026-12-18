import { useQuery, useQueryClient } from "@tanstack/react-query"
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router"
import { ArrowLeft, ArrowRight, Inbox } from "lucide-react"
import { useEffect, useRef, useState } from "react"

import { type ApplicationPublic, ApplicationReviewsService } from "@/client"
import { ApplicationDetail } from "@/components/ApplicationDetail"
import {
  fetchAllPages,
  findQueueIndex,
  idAfterReview,
  resolveQueueTarget,
  validateReviewQueueSearch,
} from "@/components/applications/reviewQueue"
import { EmptyState } from "@/components/Common/EmptyState"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { useWorkspace } from "@/contexts/WorkspaceContext"
import useAuth from "@/hooks/useAuth"

export const Route = createFileRoute("/_layout/applications/review-queue")({
  component: ReviewQueuePage,
  validateSearch: validateReviewQueueSearch,
  head: () => ({
    meta: [{ title: "Review Queue - EdgeOS" }],
  }),
})

const PAGE_SIZE = 1000

function ReviewQueuePage() {
  const { isContextReady, selectedPopupId } = useWorkspace()
  const { isOperatorOrAbove } = useAuth()
  const { application_id: linkedId } = Route.useSearch()
  const navigate = useNavigate({ from: Route.fullPath })
  const queryClient = useQueryClient()
  // Links already resolved, per gathering, so the notice shows once per link.
  const handledLinks = useRef(new Set<string>())
  const [missingLink, setMissingLink] = useState<string | null>(null)

  const {
    data: applications = [],
    isLoading,
    isFetching,
    isSuccess,
  } = useQuery({
    queryKey: ["pending-reviews", selectedPopupId],
    queryFn: async () =>
      await fetchAllPages(async (skip) => {
        const page = await ApplicationReviewsService.listPendingReviews({
          popupId: selectedPopupId || undefined,
          skip,
          limit: PAGE_SIZE,
        })
        return {
          results: page.results as unknown as ApplicationPublic[],
          total: page.paging?.total ?? page.results.length,
        }
      }, PAGE_SIZE),
    enabled: isContextReady && isOperatorOrAbove,
  })

  const total = applications.length
  const linkedIndex = findQueueIndex(applications, linkedId)
  const currentIndex = Math.max(0, linkedIndex)
  const current = applications[currentIndex]

  // Replace, not push: the queue advances on every vote or skip, and each of
  // those would otherwise add a Back-button stop the reviewer never chose.
  const showApplication = (id: string | undefined) =>
    navigate({ search: { application_id: id }, replace: true })

  // Callbacks fired by a finished request can outlive this page or the
  // application they were for; they read the latest state through refs.
  const latest = useRef({ applications, currentId: current?.id })
  latest.current = { applications, currentId: current?.id }
  const mounted = useRef(true)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])

  // Decide only from settled data for the selected gathering. A query that is
  // disabled (user, role or gathering still unknown) reports no data, which is
  // "not ready", never "empty"; a cached list that is refetching can hold
  // applications that were just reviewed.
  const queueReady =
    isContextReady && isOperatorOrAbove && isSuccess && !isFetching
  useEffect(() => {
    if (!queueReady) return
    const target = resolveQueueTarget(applications, linkedId)
    if (target.kind === "empty") {
      if (linkedId) showApplication(undefined)
      return
    }
    if (linkedId === target.id) return
    const key = `${selectedPopupId}:${linkedId}`
    if (target.linkMissing && !handledLinks.current.has(key)) {
      handledLinks.current.add(key)
      setMissingLink(key)
    }
    showApplication(target.id)
  })

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["pending-reviews"] })
    queryClient.invalidateQueries({ queryKey: ["applications"] })
  }

  const advance = (reviewedId: string) => {
    const { applications: list, currentId } = latest.current
    if (!mounted.current || currentId !== reviewedId) return
    const next = idAfterReview(
      list,
      list.findIndex((a) => a.id === reviewedId),
    )
    setMissingLink(null)
    if (next) handledLinks.current.add(`${selectedPopupId}:${next}`)
    showApplication(next)
  }

  if (!isContextReady || !isOperatorOrAbove) {
    return (
      <div className="flex flex-col gap-6">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Review Queue</h1>
          <p className="text-muted-foreground">
            Select a gathering and sign in as admin to review applications
          </p>
        </div>
      </div>
    )
  }

  if (isLoading) {
    return (
      <div className="flex flex-col gap-6">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Review Queue</h1>
          <p className="text-muted-foreground">
            Loading pending applications...
          </p>
        </div>
        <Skeleton className="h-96 w-full" />
      </div>
    )
  }

  if (total === 0) {
    return (
      <div className="flex flex-col gap-6">
        <div className="flex items-center justify-between">
          <div>
            <h1 className="text-2xl font-bold tracking-tight">Review Queue</h1>
            <p className="text-muted-foreground">
              Review applications one by one
            </p>
          </div>
          <Button variant="outline" asChild>
            <Link to="/applications" search={{}}>
              Back to Applications
            </Link>
          </Button>
        </div>
        <EmptyState
          icon={Inbox}
          title="All caught up!"
          description="There are no applications pending your review."
          action={
            <Button variant="outline" asChild>
              <Link to="/applications" search={{}}>
                View All Applications
              </Link>
            </Button>
          }
        />
      </div>
    )
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Review Queue</h1>
          <p className="text-muted-foreground">
            Application {currentIndex + 1} of {total} pending review
          </p>
        </div>
        <Button variant="outline" asChild>
          <Link to="/applications" search={{}}>
            Back to List
          </Link>
        </Button>
      </div>

      <div className="flex items-center justify-between rounded-lg border bg-muted/50 px-4 py-2">
        <Button
          variant="ghost"
          size="sm"
          onClick={() => showApplication(applications[currentIndex - 1]?.id)}
          disabled={currentIndex === 0}
        >
          <ArrowLeft className="mr-1 h-4 w-4" />
          Previous
        </Button>
        <div className="flex items-center gap-2">
          <span className="text-sm font-medium">
            {currentIndex + 1} / {total}
          </span>
          <div className="h-1.5 w-32 rounded-full bg-muted">
            <div
              className="h-1.5 rounded-full bg-primary transition-all"
              style={{ width: `${((currentIndex + 1) / total) * 100}%` }}
            />
          </div>
        </div>
        <Button
          variant="ghost"
          size="sm"
          onClick={() => {
            setMissingLink(null)
            showApplication(applications[currentIndex + 1]?.id)
          }}
          disabled={currentIndex >= total - 1}
        >
          Next
          <ArrowRight className="ml-1 h-4 w-4" />
        </Button>
      </div>

      {missingLink?.startsWith(`${selectedPopupId}:`) && (
        <p className="text-sm text-muted-foreground">
          That application isn't in your queue.
        </p>
      )}

      <ApplicationDetail
        application={current}
        onReviewSuccess={refresh}
        onReviewComplete={advance}
        headerExtra={
          current.submitted_at ? (
            <p className="text-xs text-muted-foreground">
              Submitted {new Date(current.submitted_at).toLocaleDateString()}
            </p>
          ) : null
        }
      />
    </div>
  )
}
