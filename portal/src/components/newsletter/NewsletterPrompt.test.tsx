import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { ApiError } from "@/client"
import "@/i18n/config"
import { renderWithQueryClient } from "@/test/query"
import NewsletterPrompt, {
  NEWSLETTER_PROMPT_DELAY_MS,
} from "./NewsletterPrompt"

const mocks = vi.hoisted(() => ({
  user: null as unknown,
  submit: vi.fn(),
}))

vi.mock("@/client", () => ({
  ApiError: class ApiError extends Error {
    status = 409
    body = { detail: { code: "reauth_required" } }
  },
  HumansService: { submitNewsletter: mocks.submit },
}))
vi.mock("@/hooks/useAuth", () => ({
  default: () => ({ user: mocks.user }),
}))
vi.mock("@/providers/tenantProvider", () => ({
  useTenant: () => ({ tenant: { name: "Acme" } }),
}))

const TEXT =
  "Hey! Looks like member@example.com isn't signed up for the main Acme newsletter on Substack. Want to subscribe?"
const asking = { newsletter: { ask: true, email: "member@example.com" } }
const notAsking = { newsletter: { ask: false, email: null } }

const actions = () =>
  mocks.submit.mock.calls.map(([arg]) => arg.requestBody.action)
const click = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }))
// The address has its own element, so the sentence is read off the paragraph.
const sentence = (_: string, el: Element | null) =>
  el?.tagName === "P" && el.textContent === TEXT
const open = () => screen.findByText(sentence)

afterEach(cleanup)
beforeEach(() => {
  vi.clearAllMocks()
  mocks.user = asking
  mocks.submit.mockResolvedValue(undefined)
})

describe("NewsletterPrompt", () => {
  it("shows once, sends seen once, and stays when the profile stops asking", async () => {
    const before = document.activeElement
    const view = renderWithQueryClient(<NewsletterPrompt suppressed={false} />)
    await open()
    expect(document.activeElement).toBe(before)
    mocks.user = notAsking
    view.rerender(<NewsletterPrompt suppressed={false} />)
    expect(screen.getByText(sentence)).toBeTruthy()
    expect(actions()).toEqual(["seen"])
  })

  it.each([
    ["does not ask", notAsking, false],
    ["is on a page it stays off", asking, true],
  ])("shows nothing when the profile %s", async (_name, user, suppressed) => {
    mocks.user = user
    renderWithQueryClient(<NewsletterPrompt suppressed={suppressed} />)
    await new Promise((r) => setTimeout(r, NEWSLETTER_PROMPT_DELAY_MS + 100))
    expect(screen.queryByText(sentence)).toBeNull()
    expect(mocks.submit).not.toHaveBeenCalled()
  })

  it.each([
    ["Yes", ["seen", "yes"]],
    ["No", ["seen", "no"]],
    ["Close", ["seen"]],
  ])("%s closes it", async (name, expected) => {
    renderWithQueryClient(<NewsletterPrompt suppressed={false} />)
    await open()
    click(name)
    await waitFor(() => expect(screen.queryByText(sentence)).toBeNull())
    expect(actions()).toEqual(expected)
  })

  it("closes on Escape only from inside", async () => {
    renderWithQueryClient(<NewsletterPrompt suppressed={false} />)
    await open()
    fireEvent.keyDown(document.body, { key: "Escape" })
    expect(screen.getByText(sentence)).toBeTruthy()
    fireEvent.keyDown(screen.getByRole("button", { name: "Yes" }), {
      key: "Escape",
    })
    expect(screen.queryByText(sentence)).toBeNull()
    expect(actions()).toEqual(["seen"])
  })

  it.each([
    ["Couldn't save. Please try again.", new Error("down")],
    ["Please sign in again.", new (ApiError as unknown as new () => Error)()],
  ])("says %s when yes fails and can still be closed", async (text, error) => {
    mocks.submit.mockImplementation(({ requestBody }) =>
      requestBody.action === "yes" ? Promise.reject(error) : Promise.resolve(),
    )
    renderWithQueryClient(<NewsletterPrompt suppressed={false} />)
    await open()
    click("Yes")
    await screen.findByText(text)
    click("Close")
    expect(screen.queryByText(sentence)).toBeNull()
  })
})
