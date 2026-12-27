import { redirect } from "@tanstack/react-router"

interface LoginSearch {
  redirect?: string
}

export function loginSearch(raw: Record<string, unknown>): LoginSearch {
  // The router merges this result over the raw query string, so a rejected
  // value must be overwritten with undefined; omitting the key lets it through.
  const rejected = { redirect: undefined }
  const value = raw.redirect
  if (typeof value !== "string" || !value.startsWith("/")) return rejected

  // Reject network paths both before and after URL dot-segment normalization.
  if (/^\/[/\\]|[\t\r\n]/.test(value)) return rejected
  const url = new URL(value, window.location.origin)
  let path: string
  try {
    path = decodeURIComponent(url.pathname)
  } catch {
    return rejected
  }
  if (
    url.origin !== window.location.origin ||
    /^\/[/\\]/.test(path) ||
    /^\/login\/*$/i.test(path)
  ) {
    return rejected
  }
  const target = url.pathname + url.search
  return target === "/" ? rejected : { redirect: target }
}

function loginDestination(href: string) {
  return { to: "/login" as const, search: loginSearch({ redirect: href }) }
}

export function requireSession({ location }: { location: { href: string } }) {
  if (!localStorage.getItem("access_token")) {
    throw redirect(loginDestination(location.href))
  }
}

export function expireSession() {
  // Ignore late responses after an explicit logout.
  if (!localStorage.getItem("access_token")) return
  localStorage.removeItem("access_token")
  const { pathname, search } = window.location
  if (pathname !== "/login") return loginDestination(pathname + search)
}

export function enterLogin(search: LoginSearch) {
  // Trial signup and welcome emails hand off a token in the fragment. Strip it
  // from history before leaving the login page.
  const match = window.location.hash.match(/token=([^&]+)/)
  if (match) {
    window.history.replaceState(null, "", window.location.pathname)
    localStorage.setItem("access_token", decodeURIComponent(match[1]))
  }
  if (localStorage.getItem("access_token")) {
    throw redirect({ href: search.redirect ?? "/", replace: true })
  }
}
