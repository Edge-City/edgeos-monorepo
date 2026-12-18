import { describe, expect, it } from "vitest"
import {
  fetchAllPages,
  findQueueIndex,
  idAfterReview,
  resolveQueueTarget,
  validateReviewQueueSearch,
} from "./reviewQueue"

const ID = "7e038736-1f2a-4b6c-8d9e-0a1b2c3d4e5f"

describe("validateReviewQueueSearch", () => {
  it("keeps a valid application_id", () => {
    expect(validateReviewQueueSearch({ application_id: ID })).toEqual({
      application_id: ID,
    })
  })
  it("normalises case", () => {
    expect(
      validateReviewQueueSearch({ application_id: ID.toUpperCase() }),
    ).toEqual({
      application_id: ID,
    })
  })
  it.each([
    undefined,
    "",
    "not-a-uuid",
    42,
    ["x"],
  ])("drops %j", (application_id) => {
    expect(validateReviewQueueSearch({ application_id })).toEqual({})
  })
})

describe("queue position", () => {
  const apps = [{ id: "a" }, { id: "b" }, { id: "c" }]
  it("finds a linked application anywhere in the queue", () => {
    expect(findQueueIndex(apps, "b")).toBe(1)
    expect(findQueueIndex(apps, "zzz")).toBe(-1)
    expect(findQueueIndex(apps, undefined)).toBe(-1)
  })
  it("moves to the next application after a review, or the previous at the end", () => {
    expect(idAfterReview(apps, 0)).toBe("b")
    expect(idAfterReview(apps, 2)).toBe("b")
    expect(idAfterReview([{ id: "a" }], 0)).toBeUndefined()
  })
})

describe("resolveQueueTarget", () => {
  const apps = [{ id: "a" }, { id: "b" }]
  it("keeps a linked application that is in the queue", () => {
    expect(resolveQueueTarget(apps, "b")).toEqual({
      kind: "show",
      id: "b",
      linkMissing: false,
    })
  })
  it("falls back to the first application and flags a missing link", () => {
    expect(resolveQueueTarget(apps, "zzz")).toEqual({
      kind: "show",
      id: "a",
      linkMissing: true,
    })
    expect(resolveQueueTarget(apps, undefined)).toMatchObject({
      linkMissing: false,
    })
  })
  it("reports an emptied queue even when a link is still set", () => {
    expect(resolveQueueTarget([], "a")).toEqual({ kind: "empty" })
  })
})

describe("fetchAllPages", () => {
  it("pages until the reported total, so a link past page one is found", async () => {
    const all = Array.from({ length: 5 }, (_, i) => ({ id: String(i) }))
    const skips: number[] = []
    const result = await fetchAllPages(async (skip) => {
      skips.push(skip)
      return { results: all.slice(skip, skip + 2), total: 5 }
    }, 2)
    expect(result).toEqual(all)
    expect(skips).toEqual([0, 2, 4])
  })
})
