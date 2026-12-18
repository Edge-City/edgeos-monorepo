const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

export interface ReviewQueueSearch {
  application_id?: string
}

export function validateReviewQueueSearch(
  raw: Record<string, unknown>,
): ReviewQueueSearch {
  const value = raw.application_id
  return typeof value === "string" && UUID_PATTERN.test(value)
    ? { application_id: value.toLowerCase() }
    : {}
}

/** Index of the linked application in the queue, or -1 when it isn't there. */
export function findQueueIndex(
  applications: { id: string }[],
  applicationId: string | undefined,
): number {
  return applicationId
    ? applications.findIndex((a) => a.id === applicationId)
    : -1
}

/** The application to show once the one at `index` leaves the queue. */
export function idAfterReview(
  applications: { id: string }[],
  index: number,
): string | undefined {
  return (applications[index + 1] ?? applications[index - 1])?.id
}
