import { useQuery, useQueryClient } from "@tanstack/react-query"
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router"
import { ArrowLeft, ArrowRight, Inbox } from "lucide-react"
import { useEffect, useRef, useState } from "react"

import { type ApplicationPublic, ApplicationReviewsService } from "@/client"
import { ApplicationDetail } from "@/components/ApplicationDetail"
import {
  findQueueIndex,
  idAfterReview,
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

function ReviewQueuePage() {
  const { isContextReady, selectedPopupId } = useWorkspace()
  const { isOperatorOrAbove } = useAuth()
  const { application_id: linkedId } = Route.useSearch()
  const navigate = useNavigate({ from: Route.fullPath })
  const [linkNotFound, setLinkNotFound] = useState(false)
  const linkChecked = useRef(false)
  const queryClient = useQueryClient()

  const { data: pendingData, isLoading } = useQuery({
    queryKey: ["pending-reviews", selectedPopupId],
    queryFn: () =>
      ApplicationReviewsService.listPendingReviews({
        popupId: selectedPopupId || undefined,
        skip: 0,
        limit: 1000,
      }),
    enabled: isContextReady && isOperatorOrAbove,
  })

  const applications = (pendingData?.results ??
    []) as unknown as ApplicationPublic[]
  const loaded = applications.length
  const total = pendingData?.paging?.total ?? loaded
  const linkedIndex = findQueueIndex(applications, linkedId)
  const currentIndex = Math.max(0, linkedIndex)
  const current = applications[currentIndex]

  // Replace, not push: the queue advances on every vote or skip, and each of
  // those would otherwise add a Back-button stop the reviewer never chose.
  const showApplication = (id: string | undefined) =>
    navigate({ search: { application_id: id }, replace: true })

  // Keep the URL on the application being shown, and fall back to the head of
  // the queue when the linked one isn't in this reviewer's pending list.
  useEffect(() => {
    if (!pendingData || !current) return
    if (linkedId && linkedIndex < 0 && !linkChecked.current) {
      setLinkNotFound(true)
    }
    linkChecked.current = true
    if (linkedId !== current.id) showApplication(current.id)
  })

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

  const handleReviewed = () => {
    queryClient.invalidateQueries({ queryKey: ["pending-reviews"] })
    queryClient.invalidateQueries({ queryKey: ["applications"] })
    setLinkNotFound(false)
    showApplication(idAfterReview(applications, currentIndex))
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
            setLinkNotFound(false)
            showApplication(applications[currentIndex + 1]?.id)
          }}
          disabled={currentIndex >= loaded - 1}
        >
          Next
          <ArrowRight className="ml-1 h-4 w-4" />
        </Button>
      </div>

      {linkNotFound && (
        <p className="text-sm text-muted-foreground">
          That application isn't in your queue.
        </p>
      )}

      <ApplicationDetail
        application={current}
        onReviewSuccess={handleReviewed}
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
