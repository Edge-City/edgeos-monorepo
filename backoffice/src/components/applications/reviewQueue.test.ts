import { describe, expect, it } from "vitest"
import {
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
