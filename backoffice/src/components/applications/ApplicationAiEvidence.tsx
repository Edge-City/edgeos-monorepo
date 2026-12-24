import { useQuery } from "@tanstack/react-query"

import { Button } from "@/components/ui/button"
import { Separator } from "@/components/ui/separator"
import { useWorkspace } from "@/contexts/WorkspaceContext"
import useAuth from "@/hooks/useAuth"

import { type EvidenceReport, fromV1Report } from "./applicationAiEvidenceModel"
import { EvidenceBrief, EvidencePanelFrame } from "./ApplicationAiEvidenceView"

/** The service answers 404 when the panel is off for this application, 403 when the role is refused. */
class HiddenError extends Error {}

async function fetchEvidence({
  applicationId,
  popupId,
  tenantId,
  signal,
}: {
  applicationId: string
  popupId: string
  tenantId: string | null
  signal: AbortSignal
}): Promise<EvidenceReport | null> {
  const headers: Record<string, string> = {
    Authorization: `Bearer ${localStorage.getItem("access_token") ?? ""}`,
  }
  if (tenantId) headers["X-Tenant-Id"] = tenantId
  const response = await fetch(
    `/api/ai/applications/${encodeURIComponent(applicationId)}/evidence?popup_id=${encodeURIComponent(popupId)}`,
    { headers, signal, cache: "no-store", redirect: "error" },
  )
  if (response.status === 403 || response.status === 404) {
    throw new HiddenError()
  }
  if (!response.ok)
    throw new Error(`Evidence request failed (${response.status})`)
  return (await response.json()) as EvidenceReport | null
}

/**
 * Reviewer-only evidence report. The parent decides whether to mount it
 * (popup flag on, operator role, submitted application); the service's 404/403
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
    // Unmounting aborts the query's signal, which cancels the request.
    queryFn: ({ signal }) =>
      fetchEvidence({
        applicationId,
        popupId,
        tenantId: effectiveTenantId ?? null,
        signal,
      }),
    retry: false,
    refetchOnWindowFocus: false,
    staleTime: 0,
    gcTime: 0,
    refetchOnMount: "always",
  })

  if (isError && error instanceof HiddenError) return null

  const report = data ?? null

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
          <>
            <p className="text-sm font-medium">{report.state}</p>
            {report.notice && (
              <p className="text-xs text-muted-foreground">{report.notice}</p>
            )}
            {!report.brief && (
              <div className="space-y-1 text-sm">
                <p>{report.lead}</p>
                {report.read && <p>{report.read}</p>}
              </div>
            )}
            <EvidenceBrief
              view={fromV1Report(report, applicationId)}
              gathering={null}
            />
          </>
        ) : (
          <p className="text-sm text-muted-foreground">No report yet.</p>
        )}
      </EvidencePanelFrame>
    </>
  )
}
