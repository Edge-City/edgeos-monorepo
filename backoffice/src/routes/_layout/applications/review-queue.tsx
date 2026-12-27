import { useQuery, useQueryClient } from "@tanstack/react-query"
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router"
import { ArrowLeft, ArrowRight, Inbox } from "lucide-react"
import { useEffect, useRef } from "react"

import {
  type ApplicationPublic,
  ApplicationReviewsService,
  ApplicationsService,
} from "@/client"
import { ApplicationDetail } from "@/components/ApplicationDetail"
import {
  fetchAllPages,
  findQueueIndex,
  idAfterReview,
  validateReviewQueueSearch,
} from "@/components/applications/reviewQueue"
import { EmptyState } from "@/components/Common/EmptyState"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { useWorkspace } from "@/contexts/WorkspaceContext"
import useAuth from "@/hooks/useAuth"
import { popupListQueryOptions } from "@/lib/popupQueries"

export const Route = createFileRoute("/_layout/applications/review-queue")({
  component: ReviewQueuePage,
  validateSearch: validateReviewQueueSearch,
  head: () => ({
    meta: [{ title: "Review Queue - EdgeOS" }],
  }),
})

const PAGE_SIZE = 1000

function ReviewQueuePage() {
  const {
    isContextReady,
    selectedPopupId,
    setSelectedPopupId,
    effectiveTenantId,
  } = useWorkspace()
  const { isOperatorOrAbove, user } = useAuth()
  const { application_id: linkedId } = Route.useSearch()
  const navigate = useNavigate({ from: Route.fullPath })
  const queryClient = useQueryClient()
  const enabled = isContextReady && isOperatorOrAbove

  const {
    data: applications = [],
    isLoading,
    isFetching,
    isError,
  } = useQuery({
    queryKey: ["pending-reviews", selectedPopupId, user?.id],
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
    enabled,
  })

  const total = applications.length
  const currentIndex = findQueueIndex(applications, linkedId)
  const outside = linkedId !== undefined && currentIndex < 0
  const linked = useQuery({
    queryKey: [
      "applications",
      "review-link",
      effectiveTenantId,
      user?.id,
      linkedId,
    ],
    queryFn: () =>
      ApplicationsService.getApplication({ applicationId: linkedId ?? "" }),
    enabled: enabled && outside && !!linkedId && !isLoading,
    retry: false,
  })
  const otherPopup =
    outside && linked.data?.popup_id !== selectedPopupId
      ? linked.data?.popup_id
      : undefined
  const popups = useQuery({
    ...popupListQueryOptions(effectiveTenantId),
    enabled: enabled && !!otherPopup,
  })
  const canSwitch = popups.data?.results.some((p) => p.id === otherPopup)
  useEffect(() => {
    if (
      enabled &&
      otherPopup &&
      canSwitch &&
      !linked.isError &&
      !popups.isError
    ) {
      setSelectedPopupId(otherPopup)
    }
  }, [
    enabled,
    otherPopup,
    canSwitch,
    linked.isError,
    popups.isError,
    setSelectedPopupId,
  ])

  const current = outside ? linked.data : applications[currentIndex]
  const summary = useQuery({
    queryKey: ["review-summary", linkedId],
    queryFn: () =>
      ApplicationReviewsService.getReviewSummary({
        applicationId: linkedId ?? "",
      }),
    enabled:
      enabled && outside && !otherPopup && current?.status === "in review",
  })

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

  // Only the bare queue URL may select a default applicant.
  useEffect(() => {
    if (enabled && !isFetching && !isError && linkedId === undefined && total) {
      showApplication(applications[0].id)
    }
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
    showApplication(next)
  }

  const backToQueue = (
    <Button variant="outline" onClick={() => showApplication(undefined)}>
      Go to queue
    </Button>
  )
  if (
    linkedId === "" ||
    (user && !isOperatorOrAbove && linkedId) ||
    (outside &&
      (linked.isError ||
        (linked.data && linked.data.id !== linkedId) ||
        (otherPopup && (popups.isError || (popups.isSuccess && !canSwitch)))))
  ) {
    return (
      <div className="space-y-4">
        <h1 className="text-2xl font-bold">Application unavailable</h1>
        <p>We couldn’t find this application or you don’t have access.</p>
        {backToQueue}
      </div>
    )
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

  if (isError && linkedId === undefined) {
    return <p>Couldn’t load the review queue.</p>
  }

  if (
    isLoading ||
    otherPopup ||
    (!current && (outside || total || isFetching))
  ) {
    return (
      <div className="flex flex-col gap-6">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Review Queue</h1>
          <p className="text-muted-foreground">Loading applications...</p>
        </div>
        <Skeleton className="h-96 w-full" />
      </div>
    )
  }

  if (!current) {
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

  const detail = (
    <ApplicationDetail
      key={current.id}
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
  )

  if (outside) {
    const reviewed = summary.data?.reviews.some(
      (r) => r.reviewer_id === user?.id,
    )
    const reason =
      current.status !== "in review"
        ? `Application status: ${current.status}.`
        : reviewed
          ? "You already reviewed this application."
          : current.skipped_by_me
            ? "You skipped this application."
            : "This application isn’t in your queue."
    return (
      <div className="flex flex-col gap-6">
        <div className="flex items-center justify-between">
          <p className="text-muted-foreground">{reason}</p>
          {backToQueue}
        </div>
        {detail}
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
          onClick={() => showApplication(applications[currentIndex + 1]?.id)}
          disabled={currentIndex >= total - 1}
        >
          Next
          <ArrowRight className="ml-1 h-4 w-4" />
        </Button>
      </div>

      {detail}
    </div>
  )
}
