import { describe, expect, it } from "vitest"
import {
  fetchAllPages,
  findQueueIndex,
  idAfterReview,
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
  it("leaves the plain queue unlinked", () => {
    expect(validateReviewQueueSearch({})).toEqual({})
  })
  it.each([
    "",
    "not-a-uuid",
    42,
    ["x"],
  ])("flags invalid %j", (application_id) => {
    expect(validateReviewQueueSearch({ application_id })).toEqual({
      application_id: "",
    })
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
