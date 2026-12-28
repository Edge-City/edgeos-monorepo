import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react"
import { useEffect } from "react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const push = vi.hoisted(() => vi.fn())
const logout = vi.hoisted(() => vi.fn())

vi.mock("@/hooks/useAuth", () => ({ default: () => ({ logout }) }))
const tenant = vi.hoisted(() => ({
  name: "Acme",
  newsletter_url: null as string | null,
}))

vi.mock("@/providers/tenantProvider", () => ({
  useTenant: () => ({ tenant }),
}))

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push }),
}))

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, values?: { tenant?: string }) =>
      ({
        "profile.my_profile": "My profile",
        "newsletter.link": `${values?.tenant} on Substack ↗`,
        "profile.sign_out": "Sign out",
        "common.cancel": "Cancel",
      })[key] ?? key,
  }),
}))

vi.mock("@/hooks/useIsMobile", () => ({ useIsMobile: () => true }))

import FooterMenu from "./FooterMenu"
import { SidebarProvider, useSidebar } from "./SidebarComponents"

// Opens the mobile sheet on mount and exposes its state for assertions.
const MobileSheetProbe = () => {
  const { openMobile, setOpenMobile } = useSidebar()

  useEffect(() => {
    setOpenMobile(true)
  }, [setOpenMobile])

  return <output data-testid="open-mobile">{String(openMobile)}</output>
}

describe("FooterMenu", () => {
  beforeEach(() => {
    push.mockClear()
    logout.mockClear()
    tenant.newsletter_url = null
    vi.stubGlobal(
      "fetch",
      vi.fn(() => new Promise(() => {})),
    )
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    window.sessionStorage.clear()
  })

  const renderFooter = () =>
    render(
      <SidebarProvider>
        <FooterMenu />
      </SidebarProvider>,
    )

  it("shows the repo's star count", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => Response.json({ stargazers_count: 86 })),
    )

    renderFooter()

    expect(await screen.findByText("86")).toBeTruthy()
    expect(screen.getByText("EdgeOS")).toBeTruthy()
  })

  it("hides the star badge when GitHub rate-limits the request", async () => {
    const fetchMock = vi.fn(async () =>
      Response.json({ message: "API rate limit exceeded" }, { status: 403 }),
    )
    vi.stubGlobal("fetch", fetchMock)

    renderFooter()

    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    // An error body has no `stargazers_count`: no empty "EdgeOS ★" row.
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(screen.queryByText("EdgeOS")).toBeNull()
  })

  it("reuses the session's star count instead of asking GitHub again", async () => {
    window.sessionStorage.setItem(
      "edgeos:github-stars",
      JSON.stringify({ count: 42, at: Date.now() }),
    )
    const fetchMock = vi.fn(async () => Response.json({ stargazers_count: 86 }))
    vi.stubGlobal("fetch", fetchMock)

    renderFooter()

    expect(await screen.findByText("42")).toBeTruthy()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("links to the tenant's newsletter in a new tab", () => {
    tenant.newsletter_url = "https://news.example.com"
    renderFooter()
    const link = screen.getByRole("link", { name: "Acme on Substack ↗" })
    expect(link.getAttribute("href")).toBe("https://news.example.com")
    expect(link.getAttribute("target")).toBe("_blank")
  })

  it("has no newsletter link without a newsletter URL", () => {
    renderFooter()
    expect(screen.queryByRole("link")).toBeNull()
  })

  it("closes the mobile sheet when opening the profile", () => {
    render(
      <SidebarProvider>
        <MobileSheetProbe />
        <FooterMenu />
      </SidebarProvider>,
    )
    expect(screen.getByTestId("open-mobile").textContent).toBe("true")

    fireEvent.click(screen.getByRole("button", { name: "My profile" }))

    expect(screen.getByTestId("open-mobile").textContent).toBe("false")
    expect(push).toHaveBeenCalledWith("/portal/profile")
  })

  it("signs out only after confirming, and keeps My profile opening the profile", () => {
    renderFooter()

    fireEvent.click(screen.getByRole("button", { name: "Sign out" }))
    expect(logout).not.toHaveBeenCalled()
    expect(push).not.toHaveBeenCalled()

    const dialog = screen.getByRole("dialog")
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }))
    expect(logout).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole("button", { name: "Sign out" }))
    fireEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", {
        name: "Sign out",
      }),
    )
    expect(logout).toHaveBeenCalledTimes(1)
  })
})
