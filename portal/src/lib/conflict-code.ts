import { ApiError } from "@/client"

/** The `detail.code` of a 409 response, if the error is one. */
export function conflictCode(error: unknown): string | undefined {
  if (!(error instanceof ApiError) || error.status !== 409) return undefined
  const detail = (error.body as { detail?: { code?: string } } | null)?.detail
  return detail?.code
}
