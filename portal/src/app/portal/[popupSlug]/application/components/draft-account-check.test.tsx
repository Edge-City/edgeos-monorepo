import { cleanup, fireEvent, renderHook, screen } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"
import Authentication from "@/components/Authentication"
import useAuth from "@/hooks/useAuth"
import { queryKeys } from "@/lib/query-keys"
import { createRouterMock } from "@/test/navigation"
import {
  createQueryWrapper,
  createTestQueryClient,
  renderWithQueryClient,
} from "@/test/query"
import { DraftAccountCheck } from "./draft-account-check"

const router = createRouterMock()
const path = "/portal/ny/application"
const owner = "534c60a1-f724-4372-bec8-634b3d1e9d37"
const link = `${path}?flow=attendee&draft_owner=${owner}`
vi.mock("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => location.pathname,
  useParams: () => ({}),
  useSearchParams: () => new URLSearchParams(location.search),
}))
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, args?: { email: string }) => args?.email ?? key,
  }),
}))
vi.mock("@/components/ui/Loader", () => ({ Loader: () => null }))
vi.mock("@/components/Sidebar/hooks/useGetGroups", () => ({}))
vi.mock("@/hooks/useGetApplications", () => ({}))
vi.mock("@/hooks/useGetPopups", () => ({}))
vi.mock("@/hooks/usePortalPrimarySalesFlow", () => ({}))

afterEach(() => {
  cleanup()
  localStorage.clear()
  history.replaceState(null, "", "/")
  vi.clearAllMocks()
})

function signedIn(id: string, url = link) {
  history.replaceState(null, "", url)
  localStorage.setItem("token", "session")
  const queryClient = createTestQueryClient({
    queries: { staleTime: Infinity },
  })
  queryClient.setQueryData(queryKeys.profile.current, {
    id,
    email: "a@example.com",
  })
  return renderWithQueryClient(<DraftAccountCheck>Form</DraftAccountCheck>, {
    queryClient,
  })
}

it("opens the form immediately for the matching account", () => {
  signedIn(owner)
  expect(screen.getByText("Form")).toBeTruthy()
})

it("keeps the current session and removes the hint on Stay", () => {
  const view = signedIn("other")
  expect(screen.queryByText("Form")).toBeNull()
  expect(screen.getByText("a@example.com")).toBeTruthy()
  fireEvent.click(screen.getByText("application.stay"))
  expect(router.replace).toHaveBeenCalledWith(`${path}?flow=attendee`)
  history.replaceState(null, "", `${path}?flow=attendee`)
  view.rerender(<DraftAccountCheck>Form</DraftAccountCheck>)
  expect(screen.getByText("Form")).toBeTruthy()
  expect(localStorage.getItem("token")).toBe("session")
})

it("clears the prior account and returns only to the requested draft on Continue", () => {
  const { queryClient } = signedIn(
    "other",
    `${link}&email=a@example.com&code=private#answers`,
  )
  fireEvent.click(screen.getByText("common.continue"))
  expect(localStorage.getItem("token")).toBeNull()
  expect(queryClient.getQueryData(queryKeys.profile.current)).toBeUndefined()
  expect(router.push).toHaveBeenCalledWith(
    `/auth?redirect=${encodeURIComponent(link)}`,
  )
})

it("preserves a signed-out arrival through the portal sign-in redirect", () => {
  history.replaceState(null, "", link)
  renderWithQueryClient(
    <Authentication>
      <DraftAccountCheck>Form</DraftAccountCheck>
    </Authentication>,
  )
  expect(screen.queryByText("Form")).toBeNull()
  expect(router.replace).toHaveBeenCalledWith(
    `/auth?redirect=${encodeURIComponent(link)}`,
  )
})

it("does not display or forward a tampered identity", () => {
  signedIn("other", `${path}?draft_owner=unknown@example.com`)
  expect(screen.queryByText(/unknown/)).toBeNull()
  expect(screen.queryByText("Form")).toBeNull()
  fireEvent.click(screen.getByText("common.continue"))
  expect(router.push).toHaveBeenCalledWith(
    `/auth?redirect=${encodeURIComponent(path)}`,
  )
})

it("ignores a click event passed directly to logout", () => {
  const { result } = renderHook(useAuth, { wrapper: createQueryWrapper() })
  result.current.logout(new Event("click"))
  expect(router.push).toHaveBeenCalledWith("/auth")
})

it.each([
  undefined,
  "//host",
  "/\\host",
  "https://host",
  "/auth",
  "/portal/../outside",
])("uses plain logout without a valid portal destination: %s", (destination) => {
  const { result } = renderHook(useAuth, { wrapper: createQueryWrapper() })
  result.current.logout(destination)
  expect(router.push).toHaveBeenCalledWith("/auth")
})
