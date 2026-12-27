/**
 * The kiosk never leaves a staff session behind: entering it by any path
 * removes the persistent backoffice token and the legacy kiosk token, and
 * drops cached staff data.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react"
import type { ReactNode } from "react"
import { beforeEach, describe, expect, it, vi } from "vitest"

const scannerLogin = vi.fn()
const scannerAuthenticate = vi.fn()
const listCheckInPopups = vi.fn()
const createWaiverKioskSession = vi.fn()
const revokeWaiverKiosk = vi.fn()

vi.mock("@/client", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  AuthService: {
    scannerLogin: (...args: unknown[]) => scannerLogin(...args),
    scannerAuthenticate: (...args: unknown[]) => scannerAuthenticate(...args),
  },
  WaiversService: {
    createWaiverKioskSession: (...args: unknown[]) =>
      createWaiverKioskSession(...args),
    revokeWaiverKiosk: (...args: unknown[]) => revokeWaiverKiosk(...args),
  },
  PopupsService: {
    listCheckInPopups: (...args: unknown[]) => listCheckInPopups(...args),
  },
}))

vi.mock("@tanstack/react-router", async () => {
  const actual = await vi.importActual<object>("@tanstack/react-router")
  return {
    ...actual,
    createFileRoute: () => (options: unknown) => ({ options }),
    Link: ({ children }: { children: ReactNode }) => <a href="/">{children}</a>,
  }
})

import { kioskCredentials } from "@/lib/kiosk-auth"
import { Route } from "@/routes/waiver-kiosk"

const KioskPage = (
  Route as unknown as { options: { component: () => ReactNode } }
).options.component

// Frontend CI runs on Node 20, which lacks Promise.withResolvers.
function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((resolvePromise) => {
    resolve = resolvePromise
  })
  return { promise, resolve }
}

function renderKiosk() {
  const queryClient = new QueryClient()
  queryClient.setQueryData(["attendees", "p1"], [{ name: "Staff-only data" }])
  render(
    <QueryClientProvider client={queryClient}>
      <KioskPage />
    </QueryClientProvider>,
  )
  return queryClient
}

describe("waiver kiosk entry", () => {
  beforeEach(() => {
    localStorage.clear()
    sessionStorage.clear()
    kioskCredentials.clearAll()
    vi.clearAllMocks()
    listCheckInPopups.mockResolvedValue({ results: [], total: 0 })
  })

  it("removes an existing admin session and cached staff data on mount", () => {
    localStorage.setItem("access_token", "admin-session")
    localStorage.setItem("waiver_kiosk_token", "legacy")
    const queryClient = renderKiosk()

    expect(localStorage.getItem("access_token")).toBeNull()
    expect(localStorage.getItem("waiver_kiosk_token")).toBeNull()
    expect(queryClient.getQueryData(["attendees", "p1"])).toBeUndefined()
    expect(
      screen.getByText(
        "Starting the kiosk signs this browser out of the backoffice.",
      ),
    ).toBeInTheDocument()
  })

  it("leaves no staff session after scanner OTP sign-in", async () => {
    localStorage.setItem("access_token", "admin-session")
    scannerLogin.mockResolvedValue({})
    scannerAuthenticate.mockImplementation(async () => {
      // Another tab signs the backoffice back in mid-flow.
      localStorage.setItem("access_token", "admin-session-again")
      return { access_token: "scanner-token" }
    })
    const queryClient = renderKiosk()

    fireEvent.change(screen.getByLabelText("Staff email"), {
      target: { value: "door@example.com" },
    })
    fireEvent.click(screen.getByRole("button", { name: "Send code" }))
    const code = await screen.findByLabelText(/Code sent to/)
    queryClient.setQueryData(["attendees", "p1"], ["again"])
    fireEvent.change(code, { target: { value: "123456" } })
    fireEvent.click(screen.getByRole("button", { name: "Continue" }))

    await waitFor(() => expect(listCheckInPopups).toHaveBeenCalled())
    expect(localStorage.getItem("access_token")).toBeNull()
    expect(localStorage.getItem("waiver_kiosk_token")).toBeNull()
    expect(queryClient.getQueryData(["attendees", "p1"])).toBeUndefined()
    expect(kioskCredentials.hasStaff()).toBe(true)
  })

  it("drops a late OTP result after the page is left, and a new mount starts at sign-in", async () => {
    scannerLogin.mockResolvedValue({})
    const pending = deferred<{ access_token: string }>()
    scannerAuthenticate.mockImplementation(() => pending.promise)
    const first = renderKiosk()
    expect(first).toBeDefined()
    fireEvent.change(screen.getByLabelText("Staff email"), {
      target: { value: "door@example.com" },
    })
    fireEvent.click(screen.getByRole("button", { name: "Send code" }))
    const code = await screen.findByLabelText(/Code sent to/)
    fireEvent.change(code, { target: { value: "123456" } })
    fireEvent.click(screen.getByRole("button", { name: "Continue" }))
    await waitFor(() => expect(scannerAuthenticate).toHaveBeenCalled())

    cleanup()
    pending.resolve({ access_token: "late-scanner-token" })
    await Promise.resolve()
    await Promise.resolve()
    expect(kioskCredentials.hasStaff()).toBe(false)

    renderKiosk()
    expect(screen.getByLabelText("Staff email")).toBeInTheDocument()
    expect(listCheckInPopups).not.toHaveBeenCalled()
  })

  async function signInToCode() {
    scannerLogin.mockResolvedValue({})
    renderKiosk()
    fireEvent.change(screen.getByLabelText("Staff email"), {
      target: { value: "door@example.com" },
    })
    fireEvent.click(screen.getByRole("button", { name: "Send code" }))
    return screen.findByLabelText(/Code sent to/)
  }

  async function signInToConfirm() {
    scannerAuthenticate.mockResolvedValue({ access_token: "scanner-token" })
    listCheckInPopups.mockResolvedValue({
      results: [{ id: "p1", name: "Summit", waivers_enabled: true }],
      total: 1,
    })
    const code = await signInToCode()
    fireEvent.change(code, { target: { value: "123456" } })
    fireEvent.click(screen.getByRole("button", { name: "Continue" }))
    fireEvent.click(await screen.findByRole("button", { name: /Summit/ }))
    const enter = async (title: string, next: string) => {
      await screen.findByText(title)
      for (const digit of "123456") {
        fireEvent.click(screen.getByRole("button", { name: digit }))
      }
      fireEvent.click(screen.getByRole("button", { name: next }))
    }
    await enter("Set a staff PIN", "Continue")
    await screen.findByText("Enter the PIN again")
    for (const digit of "123456") {
      fireEvent.click(screen.getByRole("button", { name: digit }))
    }
  }

  it("'Use a different email' cancels the pending verification", async () => {
    const pending = deferred<{ access_token: string }>()
    scannerAuthenticate.mockImplementation(() => pending.promise)
    const code = await signInToCode()
    fireEvent.change(code, { target: { value: "123456" } })
    fireEvent.click(screen.getByRole("button", { name: "Continue" }))
    await waitFor(() => expect(scannerAuthenticate).toHaveBeenCalled())

    fireEvent.click(
      screen.getByRole("button", { name: "Use a different email" }),
    )
    pending.resolve({ access_token: "late-token-for-old-email" })
    await Promise.resolve()
    await Promise.resolve()

    expect(kioskCredentials.hasStaff()).toBe(false)
    expect(listCheckInPopups).not.toHaveBeenCalled()
    expect(screen.getByLabelText("Staff email")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Send code" })).toBeEnabled()
  })

  it("PIN setup Cancel clears the busy state and drops the late session", async () => {
    const pending = deferred<{ token: string; version: object }>()
    createWaiverKioskSession.mockImplementation(() => pending.promise)
    await signInToConfirm()
    fireEvent.click(screen.getByRole("button", { name: "Start kiosk" }))
    await waitFor(() => expect(createWaiverKioskSession).toHaveBeenCalled())

    fireEvent.click(screen.getByRole("button", { name: "Cancel" }))
    expect(screen.getByLabelText("Staff email")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Send code" })).toBeEnabled()
    pending.resolve({ token: "late-device", version: {} })
    await Promise.resolve()
    await Promise.resolve()
    expect(kioskCredentials.hasDevice()).toBe(false)
    expect(screen.getByLabelText("Staff email")).toBeInTheDocument()
  })

  it("Lock kiosk blanks and forgets at once; revoke finishes in the background", async () => {
    createWaiverKioskSession.mockResolvedValue({
      token: "device-token",
      version: { id: "v1" },
    })
    const revoke = deferred<void>()
    revokeWaiverKiosk.mockImplementation(() => revoke.promise)
    await signInToConfirm()
    fireEvent.click(screen.getByRole("button", { name: "Start kiosk" }))
    const lock = await screen.findByRole("button", { name: /Lock kiosk/ })
    expect(kioskCredentials.hasDevice()).toBe(true)

    fireEvent.click(lock)
    // Revoke has not settled, yet the screen and credentials are already gone.
    expect(screen.getByLabelText("Staff email")).toBeInTheDocument()
    expect(kioskCredentials.hasDevice()).toBe(false)
    expect(revokeWaiverKiosk).toHaveBeenCalledTimes(1)
    revoke.resolve()
    await Promise.resolve()
    await Promise.resolve()
    expect(screen.getByLabelText("Staff email")).toBeInTheDocument()
  })
})
