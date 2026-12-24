import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import type { ReactNode } from "react"
import { afterEach, describe, expect, it, vi } from "vitest"

const logout = vi.fn()

vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}))
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}))
vi.mock("@/hooks/useAuth", () => ({ default: () => ({ logout }) }))
vi.mock("@/hooks/useHasNoPortalPopups", () => ({
  useHasNoPortalPopups: () => false,
}))
vi.mock("@/providers/cityProvider", () => ({
  useCityProvider: () => ({ getCity: () => ({}) }),
}))
vi.mock("@/providers/tenantProvider", () => ({
  useTenant: () => ({ tenant: { name: "Edge City" } }),
}))
vi.mock("@/providers/themeProvider", () => ({
  useResolvedTheme: () => ({ layout: { portal_shell: "floating_sidebar" } }),
}))
vi.mock(
  "@/app/portal/[popupSlug]/passes/components/common/InvoiceModal",
  () => ({
    default: () => null,
  }),
)
vi.mock("../Sidebar/SidebarComponents", () => ({ SidebarTrigger: () => null }))

import HeaderProfile from "./HeaderProfile"

afterEach(cleanup)

describe("HeaderProfile", () => {
  it("labels the sign out button and signs out on click", () => {
    render(<HeaderProfile />)
    fireEvent.click(screen.getByRole("button", { name: "profile.sign_out" }))
    expect(logout).toHaveBeenCalledTimes(1)
  })

  it("takes the floating sidebar's rounded, inset look", () => {
    const { container } = render(<HeaderProfile />)
    expect(
      (container.firstElementChild as HTMLElement).classList.contains(
        "portal-floating-bar",
      ),
    ).toBe(true)
  })
})
