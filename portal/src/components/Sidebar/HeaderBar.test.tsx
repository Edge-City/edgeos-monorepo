import { render, screen } from "@testing-library/react"
import type { ReactNode } from "react"
import { beforeEach, describe, expect, it, vi } from "vitest"

let pathname = "/portal/summit/shop/attendee"
let hasNoPopups = false
let portalShell: string | undefined
const HOUSING_ID = "01234567-89ab-4def-8000-0123456789ab"
let appLinks: unknown[] = []

vi.mock("next/navigation", () => ({
  usePathname: () => pathname,
  useRouter: () => ({ push: vi.fn() }),
}))

vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}))

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) =>
      ({
        "sidebar.commerce": "Commerce",
        "breadcrumbs.passes": "Purchases",
        "breadcrumbs.buy": "Buy",
        "profile.my_profile": "My Profile",
      })[key] ?? key,
  }),
}))

vi.mock("@/components/common/LanguageSwitcher", () => ({
  LanguageSwitcher: () => null,
}))

vi.mock("@/components/MobilePopupSwitcher", () => ({
  MobilePopupSwitcher: () => null,
}))

vi.mock("@/providers/cityProvider", () => ({
  useCityProvider: () => ({
    getCity: () => ({
      id: "popup-1",
      name: "Summit",
      slug: "summit",
      sidebar_config: { app_links: appLinks },
    }),
  }),
}))

vi.mock("@/hooks/useHasNoPortalPopups", () => ({
  useHasNoPortalPopups: () => hasNoPopups,
}))

vi.mock("@/providers/themeProvider", () => ({
  useResolvedTheme: () => ({ layout: { portal_shell: portalShell } }),
}))

vi.mock("./CartBadge", () => ({ default: () => null }))
vi.mock("./hooks/useBreadcrumbNameMapping", () => ({
  default: () => ({ nameMapping: {}, isLoading: false }),
}))
vi.mock("./SidebarComponents", () => ({ SidebarTrigger: () => null }))

import HeaderBar from "./HeaderBar"

describe("HeaderBar breadcrumbs", () => {
  beforeEach(() => {
    pathname = "/portal/summit/shop/attendee"
    hasNoPopups = false
    portalShell = undefined
    appLinks = []
  })

  it("names the app on its hand-off page, never its id", () => {
    pathname = `/portal/summit/apps/${HOUSING_ID}/launch`
    appLinks = [
      { app_id: HOUSING_ID, label: "Housing", url: "https://housing.example/" },
    ]
    const { container } = render(<HeaderBar />)

    expect(container.querySelector('[aria-current="page"]')?.textContent).toBe(
      "Housing",
    )
    expect(container.textContent).not.toContain(HOUSING_ID)
    expect(container.textContent).not.toContain("Launch")
  })

  it("leaves the crumb out when the app's name is unknown", () => {
    pathname = `/portal/summit/apps/${HOUSING_ID}/authorize`
    const { container } = render(<HeaderBar />)

    expect(container.textContent).not.toContain(HOUSING_ID)
    expect(container.querySelector('[aria-current="page"]')).toBeNull()
  })

  it("rounds and insets the bar only under the floating sidebar shell", () => {
    const { container, rerender } = render(<HeaderBar />)
    const header = () => container.querySelector("header") as HTMLElement
    expect(header().classList.contains("portal-floating-bar")).toBe(false)
    expect(header().classList.contains("border-b")).toBe(true)

    portalShell = "floating_sidebar"
    rerender(<HeaderBar />)
    expect(header().classList.contains("portal-floating-bar")).toBe(true)
    expect(header().classList.contains("border-b")).toBe(false)
  })

  it("renders Commerce without a link when its aggregate route is absent", () => {
    const { container } = render(<HeaderBar />)

    expect(screen.queryByRole("link", { name: "Commerce" })).toBeNull()
    expect(screen.getByText("Commerce").getAttribute("aria-current")).toBeNull()
    expect(container.querySelector('a[href="/portal/summit/shop"]')).toBeNull()
    const currentPages = container.querySelectorAll('[aria-current="page"]')
    expect(currentPages).toHaveLength(1)
    expect(currentPages[0]?.textContent).toBe("Attendee")
  })

  it("keeps breadcrumbs linked when their aggregate route exists", () => {
    pathname = "/portal/summit/passes/buy"

    render(<HeaderBar />)

    expect(
      screen.getByRole("link", { name: "Purchases" }).getAttribute("href"),
    ).toBe("/portal/summit/passes")
  })

  it("drops the breadcrumbs and links the profile when there is no popup", () => {
    pathname = "/portal"
    hasNoPopups = true

    render(<HeaderBar />)

    expect(screen.queryByRole("navigation")).toBeNull()
    expect(
      screen.getByRole("link", { name: "My Profile" }).getAttribute("href"),
    ).toBe("/portal/profile")
  })
})
