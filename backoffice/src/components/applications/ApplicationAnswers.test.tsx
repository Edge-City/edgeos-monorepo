import { render, screen } from "@testing-library/react"
import { describe, expect, it } from "vitest"
import { ApplicationAnswers, isLongAnswer } from "./ApplicationAnswers"

describe("isLongAnswer", () => {
  it("keeps short answers compact", () => {
    expect(isLongAnswer("Yes")).toBe(false)
    expect(isLongAnswer("1 Week")).toBe(false)
  })
  it("gives paragraphs, line breaks and unbreakable strings the full row", () => {
    expect(isLongAnswer("word ".repeat(20))).toBe(true)
    expect(isLongAnswer("one\ntwo")).toBe(true)
    expect(isLongAnswer("https://example.com/".padEnd(30, "x"))).toBe(true)
  })
})

describe("ApplicationAnswers", () => {
  const long =
    "I build small tools.\nMostly in Rust, sometimes in TypeScript. ".repeat(3)
  it("renders answers verbatim, preserving line breaks, without case transforms", () => {
    render(
      <ApplicationAnswers
        answers={[
          { key: "a", label: "Dates", value: "1 Week" },
          { key: "b", label: "About", value: long },
        ]}
      />,
    )
    const answer = screen.getByText(/I build small tools/)
    expect(answer.textContent).toBe(long)
    expect(answer.className).toContain("whitespace-pre-line")
    expect(answer.closest(".capitalize")).toBeNull()
    expect(answer.parentElement?.className).toContain("sm:col-span-2")
    expect(screen.getByText("1 Week").parentElement?.className).not.toContain(
      "sm:col-span-2",
    )
  })
})
