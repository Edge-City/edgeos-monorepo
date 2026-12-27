import { cleanup, render, screen, waitFor } from "@testing-library/react"
import { StrictMode } from "react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { ApiError } from "@/client"
import { handleStorageChange, rememberRequestToken } from "@/lib/auth-session"
import { ThirdPartyAppLaunch } from "./ThirdPartyAppLaunch"

const mocks = vi.hoisted(() => ({
  launch: vi.fn(),
  recovery: vi.fn(),
  issue: vi.fn(),
  appLinks: [] as unknown[],
  query:
    "state=abcdefghijklmnop&code_challenge=abcdefghijklmnopqrstuvwxyz0123456789ABCDEFG&code_challenge_method=S256",
}))
vi.mock("@/client", async (original) => ({
  ...(await original<typeof import("@/client")>()),
  ThirdPartySsoService: {
    getSsoLaunch: mocks.launch,
    getSsoSignIn: mocks.recovery,
    createSsoCode: mocks.issue,
  },
}))
vi.mock("next/navigation", () => ({
  useParams: () => ({
    popupSlug: "test-popup",
    appId: mocks.query.includes("sidebar=1")
      ? "01234567-89ab-4def-8000-0123456789ab"
      : "test-app",
  }),
  useSearchParams: () => new URLSearchParams(mocks.query),
}))
vi.mock("@/providers/tenantProvider", () => ({
  useTenant: () => ({ tenantId: "test-tenant" }),
}))
vi.mock("@/providers/cityProvider", () => ({
  useCityProvider: () => ({
    getCity: () => ({ sidebar_config: { app_links: mocks.appLinks } }),
  }),
}))
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (_: string, options: { defaultValue: string; name?: string }) =>
      options.defaultValue.replace("{{name}}", options.name ?? ""),
  }),
}))
vi.mock("next/link", () => ({
  default: ({
    href,
    children,
  }: {
    href: string
    children: React.ReactNode
  }) => <a href={href}>{children}</a>,
}))

beforeEach(() => {
  vi.clearAllMocks()
  mocks.launch.mockRejectedValue(new Error("Unavailable"))
  mocks.recovery.mockImplementation(() =>
    Object.assign(Promise.resolve("https://partner.example/?signin=edgeos"), {
      cancel: vi.fn(),
    }),
  )
  mocks.issue.mockRejectedValue(new Error("Invalid transaction"))
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe("third-party app launch", () => {
  it("says which app is opening when its name is known", () => {
    mocks.launch.mockReturnValue(new Promise(() => {}))
    mocks.appLinks = [
      {
        app_id: "test-app".padEnd(36, "0"),
        label: "Partner",
        url: "https://partner.example/",
      },
    ]
    const { unmount } = render(<ThirdPartyAppLaunch />)
    expect(screen.getByRole("status").textContent).toBe("Opening app…")
    unmount()
    mocks.appLinks = [
      {
        app_id: "01234567-89ab-4def-8000-0123456789ab",
        label: "Partner",
        url: "https://partner.example/",
      },
    ]
    const query = mocks.query
    mocks.query = `sidebar=1&${query}`
    try {
      render(<ThirdPartyAppLaunch />)
      expect(screen.getByRole("status").textContent).toBe("Opening Partner…")
    } finally {
      mocks.query = query
      mocks.appLinks = []
    }
  })

  it("only loads launch metadata and shows a recoverable error", async () => {
    render(<ThirdPartyAppLaunch />)
    await screen.findByRole("heading", { name: "Could not open the app" })
    expect(mocks.launch).toHaveBeenCalledWith({
      slug: "test-popup",
      appId: "test-app",
    })
    expect(mocks.issue).not.toHaveBeenCalled()
    expect(
      screen.getByRole("link", { name: "Back to home" }).getAttribute("href"),
    ).toBe("/portal/test-popup")
  })
  it("passes state and PKCE to the authenticated code endpoint", async () => {
    render(<ThirdPartyAppLaunch authorize />)
    await screen.findByRole("heading", { name: "Could not open the app" })
    expect(mocks.issue).toHaveBeenCalledWith({
      slug: "test-popup",
      appId: "test-app",
      requestBody: {
        state: "abcdefghijklmnop",
        code_challenge: "abcdefghijklmnopqrstuvwxyz0123456789ABCDEFG",
        code_challenge_method: "S256",
      },
    })
    expect(mocks.launch).not.toHaveBeenCalled()
  })
  it.each([
    false,
    true,
  ])("offers registered email recovery without a popup or sidebar entry (authorize=%s)", async (authorize) => {
    const query = mocks.query
    mocks.query = `sidebar=1&${query}`
    try {
      render(<ThirdPartyAppLaunch authorize={authorize} />)
      const fallback = await screen.findByRole("link", {
        name: "Sign in with email",
      })
      await waitFor(() =>
        expect(fallback.getAttribute("href")).toBe(
          "https://partner.example/?signin=edgeos",
        ),
      )
      expect(mocks.recovery).toHaveBeenCalledWith({
        tenantId: "test-tenant",
        appId: "01234567-89ab-4def-8000-0123456789ab",
      })
      expect(authorize ? mocks.issue : mocks.launch).toHaveBeenCalledWith(
        expect.objectContaining({ sidebar: true }),
      )
    } finally {
      mocks.query = query
    }
  })

  it("omits the email link when the registration lookup returns 404", async () => {
    const error = new ApiError(
      { method: "GET", url: "/sign-in" },
      {
        url: "/sign-in",
        ok: false,
        status: 404,
        statusText: "Not Found",
        body: null,
      },
      "Not Found",
    )
    mocks.recovery.mockImplementationOnce(() =>
      Object.assign(Promise.reject(error), { cancel: vi.fn() }),
    )
    render(<ThirdPartyAppLaunch />)
    await screen.findByText("Email sign-in is unavailable for this app.")
    expect(
      screen.queryByRole("link", { name: "Sign in with email" }),
    ).toBeNull()
    expect(screen.getByRole("link", { name: "Back to home" })).toBeTruthy()
  })

  it("keeps email recovery on temporary network failure", async () => {
    mocks.recovery.mockImplementationOnce(() =>
      Object.assign(Promise.reject(new TypeError("Offline")), {
        cancel: vi.fn(),
      }),
    )
    render(<ThirdPartyAppLaunch />)
    const link = await screen.findByRole("link", { name: "Sign in with email" })
    expect(link.getAttribute("href")).toMatch(
      /\/sso\/sign-in\/test-tenant\/test-app\?navigate=true$/,
    )
  })

  it("offers email instead of repeating login on a second 401", async () => {
    mocks.issue.mockRejectedValueOnce(
      new ApiError(
        { method: "POST", url: "/authorization-codes" },
        {
          url: "/authorization-codes",
          ok: false,
          status: 401,
          statusText: "Unauthorized",
          body: null,
        },
        "Unauthorized",
      ),
    )
    render(<ThirdPartyAppLaunch authorize />)
    const link = await screen.findByRole("link", { name: "Sign in with email" })
    await waitFor(() =>
      expect(link.getAttribute("href")).toBe(
        "https://partner.example/?signin=edgeos",
      ),
    )
    expect(mocks.issue).toHaveBeenCalledTimes(1)
  })

  it("does not duplicate the issuance POST under StrictMode", async () => {
    render(
      <StrictMode>
        <ThirdPartyAppLaunch authorize />
      </StrictMode>,
    )
    await waitFor(() => expect(mocks.issue).toHaveBeenCalledTimes(1))
    await screen.findByRole("heading", { name: "Could not open the app" })
    expect(mocks.issue).toHaveBeenCalledTimes(1)
  })
  it.each([
    ["keeps a newer session on a late 401 from an older one", "a", "b"],
    ["signs out the current session on its own 401", "b", null],
  ])("%s", async (_, sentWith, expectedToken) => {
    const reload = vi.fn()
    vi.stubGlobal("location", { ...window.location, reload })
    localStorage.setItem("token", "b")
    const request = { method: "GET" as const, url: "/sso" }
    rememberRequestToken(request, sentWith)
    mocks.launch.mockRejectedValue(
      new ApiError(
        request,
        { url: "/sso", ok: false, status: 401, statusText: "", body: {} },
        "Unauthorized",
      ),
    )

    render(<ThirdPartyAppLaunch />)

    await waitFor(() => expect(reload).toHaveBeenCalledOnce())
    expect(localStorage.getItem("token")).toBe(expectedToken)
  })
  it.each([
    ["after its storage event", true],
    ["before its storage event arrives", false],
  ])("does not follow a launch that resolves after someone else signed in (%s)", async (_, deliver) => {
    // Regression: a redirect obtained for the previous person was followed
    // after another tab had signed in someone else.
    const replace = vi.fn()
    const reload = vi.fn()
    vi.stubGlobal("location", { ...window.location, replace, reload })
    localStorage.setItem("token", "a")
    let resolveLaunch!: (app: { start_url: string }) => void
    mocks.launch.mockReturnValue(
      new Promise((resolve) => {
        resolveLaunch = resolve
      }),
    )
    render(<ThirdPartyAppLaunch />)
    await waitFor(() => expect(mocks.launch).toHaveBeenCalled())

    localStorage.setItem("token", "b")
    if (deliver) {
      handleStorageChange(
        new StorageEvent("storage", {
          key: "token",
          oldValue: "a",
          newValue: "b",
        }),
      )
    }
    resolveLaunch({ start_url: "https://app.example.test/start" })

    await waitFor(() => expect(reload).toHaveBeenCalledOnce())
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(replace).not.toHaveBeenCalled()
    expect(localStorage.getItem("token")).toBe("b")
  })

  it("follows the launch while the same person is signed in", async () => {
    const replace = vi.fn()
    vi.stubGlobal("location", { ...window.location, replace })
    localStorage.setItem("token", "a")
    mocks.launch.mockResolvedValue({
      start_url: "https://app.example.test/start",
    })

    render(<ThirdPartyAppLaunch />)

    await waitFor(() => expect(replace).toHaveBeenCalledOnce())
    expect(replace.mock.calls[0][0]).toMatch(
      /^https:\/\/app\.example\.test\/start\?/,
    )
  })
})
