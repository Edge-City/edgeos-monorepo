type AppLink = { app_id: string; label: string; url: string }

// The fallback is an ordinary sign-in link, never the SSO callback. Only
// the authenticated launch endpoint chooses where a code can be sent.
export function sidebarApps(
  config: Record<string, unknown> | null | undefined,
) {
  const links = config?.app_links
  if (!Array.isArray(links)) return []
  return links.filter(
    (link): link is AppLink =>
      typeof link?.app_id === "string" &&
      /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(link.app_id) &&
      typeof link.label === "string" &&
      link.label.trim() !== "" &&
      typeof link.url === "string" &&
      URL.canParse(link.url) &&
      link.url.startsWith("https://") &&
      `${new URL(link.url).origin}/` === link.url,
  )
}
