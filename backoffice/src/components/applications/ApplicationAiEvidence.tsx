import { useQuery } from "@tanstack/react-query"

import {
  ApiError,
  type ApplicationEvidencePublic,
  ApplicationEvidenceService,
  PopupsService,
} from "@/client"
import { Button } from "@/components/ui/button"
import { Separator } from "@/components/ui/separator"
import { useWorkspace } from "@/contexts/WorkspaceContext"
import useAuth from "@/hooks/useAuth"

import { EvidenceBrief, EvidencePanelFrame } from "./ApplicationAiEvidenceView"
import { fromEdgeosReport } from "./applicationAiEvidenceModel"

/** The API answers 404 when the panel is off for this application, 403 when the role is refused. */
function isHiddenStatus(error: unknown): boolean {
  return (
    error instanceof ApiError && (error.status === 404 || error.status === 403)
  )
}

/**
 * Reviewer-only evidence report. The parent decides whether to mount it
 * (popup flag on, operator role, submitted application); the API's 404/403
 * hide it again. Fetched once on open: no polling, no generation.
 */
export function ApplicationAiEvidence({
  applicationId,
  popupId,
}: {
  applicationId: string
  popupId: string
}) {
  const { user } = useAuth()
  const { effectiveTenantId } = useWorkspace()
  // A report is never shown from an earlier mount: access is re-checked by the
  // server every time the panel opens, and nothing is kept once it closes.
  const { data, error, isLoading, isError, isFetching, refetch } = useQuery({
    queryKey: [
      "application-ai-evidence",
      user?.id,
      effectiveTenantId,
      applicationId,
      popupId,
    ],
    enabled: Boolean(user?.id),
    queryFn: ({ signal }) => {
      const request = ApplicationEvidenceService.getApplicationEvidence({
        applicationId,
        popupId,
      })
      // Unmounting aborts the query; cancel the HTTP request with it.
      signal.addEventListener("abort", () => request.cancel())
      return request
    },
    retry: false,
    refetchOnWindowFocus: false,
    staleTime: 0,
    gcTime: 0,
    refetchOnMount: "always",
  })

  // Same key as ApplicationDetail's popup query, so this is normally cached.
  const { data: popup } = useQuery({
    queryKey: ["popups", popupId],
    queryFn: () => PopupsService.getPopup({ popupId }),
  })

  if (isError && isHiddenStatus(error)) return null

  const report = (data ?? null) as ApplicationEvidencePublic | null

  return (
    <>
      <Separator />
      <EvidencePanelFrame>
        {isLoading || isFetching ? (
          <p className="text-sm text-muted-foreground">Loading…</p>
        ) : isError ? (
          <div className="flex items-center justify-between gap-3">
            <span className="text-sm text-muted-foreground">
              Unable to load AI evidence.
            </span>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => refetch()}
            >
              Retry
            </Button>
          </div>
        ) : report ? (
          <EvidenceBrief
            view={fromEdgeosReport(report, applicationId)}
            gathering={popup?.name ?? null}
          />
        ) : (
          <p className="text-sm text-muted-foreground">No report yet.</p>
        )}
      </EvidencePanelFrame>
    </>
  )
}
