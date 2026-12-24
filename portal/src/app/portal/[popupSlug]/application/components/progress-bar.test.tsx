import { cleanup, render } from "@testing-library/react"
import { afterEach, describe, expect, it } from "vitest"
import { ProgressBar } from "./progress-bar"

afterEach(cleanup)

describe("ProgressBar", () => {
  it("shows nothing for a form with no required fields", () => {
    const { container } = render(<ProgressBar progress={null} />)
    expect(container.firstChild).toBeNull()
  })

  it("shows completion once there are required fields", () => {
    const { container } = render(<ProgressBar progress={40} />)
    expect(
      container.querySelector("[data-application-progress]"),
    ).not.toBeNull()
  })
})
