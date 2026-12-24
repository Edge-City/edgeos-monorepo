import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  RouterProvider,
} from "@tanstack/react-router"
import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"
import useAuth from "@/hooks/useAuth"
import { Route as Login } from "@/routes/login"
import {
  enterLogin,
  expireSession,
  loginSearch,
  requireSession,
} from "./loginRedirect"

vi.mock("@/client", () => ({
  UsersService: { getCurrentUserInfo: async () => ({ id: "staff" }) },
  AuthService: {
    userLogin: async () => ({ email: "staff@example.com" }),
    userAuthenticate: async () => ({ access_token: "test-session" }),
  },
}))
vi.mock("@/components/Common/AuthLayout", () => ({
  AuthLayout: ({ children }: React.PropsWithChildren) => children,
}))

const link =
  "/applications/review-queue?application_id=f1552bc9-1f05-5d7c-bf09-5bca31553cd4"

function open(href: string) {
  const root = createRootRoute()
  const login = createRoute({
    getParentRoute: () => root,
    path: "/login",
    validateSearch: loginSearch,
    beforeLoad: ({ search }) => enterLogin(search),
    component: Login.options.component,
  })
  const review = createRoute({
    getParentRoute: () => root,
    path: "/applications/review-queue",
    beforeLoad: requireSession,
    component: function Review() {
      const { logout } = useAuth()
      return (
        <button type="button" onClick={logout}>
          Log out
        </button>
      )
    },
  })
  const router = createRouter({
    routeTree: root.addChildren([login, review]),
    history: createMemoryHistory({ initialEntries: [href] }),
  })
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return router
}

afterEach(() => {
  localStorage.clear()
  window.history.replaceState(null, "", "/")
})

it("returns to the requested application after verification, without the hash", async () => {
  const router = open(`${link}#private`)
  fireEvent.change(await screen.findByLabelText("Email"), {
    target: { value: "staff@example.com" },
  })
  expect(router.state.location.search).toEqual({ redirect: link })
  fireEvent.click(screen.getByText("Send Verification Code"))
  fireEvent.change(await screen.findByLabelText("Verification Code"), {
    target: { value: "123456" },
  })
  fireEvent.click(screen.getByText("Verify and Log In"))
  await screen.findByText("Log out")
  expect(router.state.location.href).toBe(link)
})

it("keeps the current page on expiry only once", () => {
  window.history.replaceState(null, "", `${link}#private`)
  localStorage.setItem("access_token", "expired")
  expect(expireSession()).toEqual({ to: "/login", search: { redirect: link } })
  expect(localStorage.getItem("access_token")).toBeNull()
  expect(expireSession()).toBeUndefined()
})

it("logs out without a redirect even if a late request expires", async () => {
  localStorage.setItem("access_token", "staff")
  const router = open(link)
  fireEvent.click(await screen.findByText("Log out"))
  await waitFor(() => expect(router.state.location.href).toBe("/login"))
  expect(expireSession()).toBeUndefined()
})

it("honors the destination for an existing session", async () => {
  localStorage.setItem("access_token", "staff")
  const router = open(`/login?redirect=${encodeURIComponent(link)}`)
  await screen.findByText("Log out")
  expect(router.state.location.href).toBe(link)
})

it("strips a magic link token before resuming the requested page", async () => {
  const href = `/login?redirect=${encodeURIComponent(link)}#token=test%2Dsession`
  window.history.replaceState(null, "", href)
  const router = open(href)
  await screen.findByText("Log out")
  expect(router.state.location.href).toBe(link)
  expect(window.location.hash).toBe("")
  expect(localStorage.getItem("access_token")).toBe("test-session")
})

it.each([
  "/",
  "//other.example",
  "/\\other.example",
  "/%5Cother.example",
  "/..//other.example",
  "https://other.example/path",
  "javascript:alert(1)",
  "/login?redirect=/login",
  "/a/../LOGIN/",
  "/%6Cogin",
  null,
])("drops %j from the login search", (redirect) => {
  expect(loginSearch({ redirect })).toEqual({})
})

it.each([
  "//other.example",
  "/\\other.example",
  "https://other.example/path",
])("never leaves the app for %j", async (redirect) => {
  localStorage.setItem("access_token", "staff")
  let search: unknown
  const root = createRootRoute()
  const login = createRoute({
    getParentRoute: () => root,
    path: "/login",
    validateSearch: loginSearch,
    beforeLoad: (context) => {
      search = context.search.redirect
      enterLogin(context.search)
    },
  })
  const home = createRoute({ getParentRoute: () => root, path: "/" })
  const router = createRouter({
    routeTree: root.addChildren([login, home]),
    history: createMemoryHistory({
      initialEntries: [`/login?redirect=${encodeURIComponent(redirect)}`],
    }),
  })
  await router.load()
  expect(search).toBeUndefined()
  expect(router.state.location.href).toBe("/")
})
