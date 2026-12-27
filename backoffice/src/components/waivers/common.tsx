import { ApiError, OpenAPI, type WaiverStatus } from "@/client"
import { Badge } from "@/components/ui/badge"
import { cn } from "@/lib/utils"

/** Attendee waiver status, including live evidence whose seal cannot be verified. */
export type WaiverStatusKey = WaiverStatus | "unverifiable"

export const STATUS_LABELS: Record<WaiverStatusKey, string> = {
  signed: "Signed",
  missing: "Missing",
  outdated: "Outdated",
  legacy: "Imported",
  unverifiable: "Needs staff review",
}

const STATUS_CLASSES: Record<WaiverStatusKey, string> = {
  signed: "border-transparent bg-success-soft text-success",
  missing: "border-transparent bg-destructive/10 text-destructive",
  outdated: "border-transparent bg-warning-soft text-warning",
  legacy: "border-transparent bg-secondary text-secondary-foreground",
  unverifiable: "border-transparent bg-warning-soft text-warning",
}

export function StatusBadge({
  status,
  className,
}: {
  status: WaiverStatusKey
  className?: string
}) {
  return (
    <Badge className={cn(STATUS_CLASSES[status], className)}>
      {STATUS_LABELS[status]}
    </Badge>
  )
}

export function formatDateTime(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  })
}

export function apiStatus(error: unknown): number | null {
  return error instanceof ApiError ? error.status : null
}

export type ConflictCode =
  | "version_changed"
  | "already_signed"
  | "evidence_unverifiable"
  | "draft_changed"
  | "resign_unchanged"
  | "review_changed"
  | "guardian_required"
  | "dob_attempts_exhausted"
  | "grant_expired"

/** Machine-readable `detail.code` of a waiver 409/423 response; never message text. */
export function conflictCode(error: unknown): ConflictCode | null {
  if (!(error instanceof ApiError)) return null
  const body: unknown = error.body
  if (!body || typeof body !== "object" || !("detail" in body)) return null
  const detail = body.detail
  if (!detail || typeof detail !== "object" || !("code" in detail)) return null
  return typeof detail.code === "string" ? (detail.code as ConflictCode) : null
}

/** Authenticated GET for responses the generated client cannot read as bytes. */
export async function authedFetch(path: string): Promise<Response> {
  const token =
    typeof OpenAPI.TOKEN === "function"
      ? await OpenAPI.TOKEN({ method: "GET", url: "" })
      : OpenAPI.TOKEN
  const tenantId = localStorage.getItem("workspace_tenant_id")
  const headers: Record<string, string> = {}
  if (token) headers.Authorization = `Bearer ${token}`
  if (tenantId) headers["X-Tenant-Id"] = tenantId
  const response = await fetch(`${OpenAPI.BASE}${path}`, { headers })
  if (!response.ok) throw new Error(`Request failed (${response.status})`)
  return response
}

export function fetchWaiverPdf(
  popupId: string,
  signatureId: string,
): Promise<Blob> {
  return authedFetch(
    `/api/v1/waivers/${popupId}/signatures/${signatureId}/pdf`,
  ).then((response) => response.blob())
}

export function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement("a")
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  URL.revokeObjectURL(url)
}

export const ROLE_CANNOT_READ_ROSTER = "check_in_controller"
