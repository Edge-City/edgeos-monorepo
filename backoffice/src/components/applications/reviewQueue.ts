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

/** Where the queue should point once its data has settled. */
export type QueueTarget =
  | { kind: "empty" }
  | { kind: "show"; id: string; linkMissing: boolean }

export function resolveQueueTarget(
  applications: { id: string }[],
  linkedId: string | undefined,
): QueueTarget {
  if (applications.length === 0) return { kind: "empty" }
  const index = findQueueIndex(applications, linkedId)
  return index >= 0
    ? { kind: "show", id: applications[index].id, linkMissing: false }
    : { kind: "show", id: applications[0].id, linkMissing: Boolean(linkedId) }
}

/** Fetch every page of the reviewer's pending queue, in order. */
export async function fetchAllPages<T>(
  fetchPage: (skip: number) => Promise<{ results: T[]; total: number }>,
  pageSize: number,
): Promise<T[]> {
  const all: T[] = []
  for (;;) {
    const { results, total } = await fetchPage(all.length)
    all.push(...results)
    if (results.length < pageSize || all.length >= total) return all
  }
}
