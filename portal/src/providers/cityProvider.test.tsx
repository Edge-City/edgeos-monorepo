import { cleanup, render } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"
import CityProvider from "./cityProvider"

const route = vi.hoisted(() => ({ path: "", replace: vi.fn() }))
vi.mock("next/navigation", () => ({
  useParams: () => ({ popupSlug: "retired", appId: route.path.split("/")[4] }),
  usePathname: () => route.path,
  useSearchParams: () => new URLSearchParams("sidebar=1"),
  useRouter: () => ({ replace: route.replace }),
}))
vi.mock("@/hooks/useGetPopups", () => ({
  usePopupsQuery: () => ({
    isFetched: true,
    data: [{ id: "1", slug: "live" }],
  }),
  usePublicPopupsQuery: () => ({}),
}))

afterEach(() => {
  cleanup()
  route.replace.mockClear()
})

it.each([
  "launch",
  "authorize",
])("never redirects a missing popup's %s to another gathering", (action) => {
  route.path = `/portal/retired/apps/housing/${action}`
  render(<CityProvider>Housing</CityProvider>)
  expect(route.replace).not.toHaveBeenCalled()
})

it("still redirects ordinary pages to a visible gathering", () => {
  route.path = "/portal/retired/orders"
  render(<CityProvider>Orders</CityProvider>)
  expect(route.replace).toHaveBeenCalledWith("/portal/live/orders?sidebar=1")
})
