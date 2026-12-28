import type { ThemeConfig } from "@edgeos/shared-theme"
import type { PopupPublic } from "@/client"
import { TENANT_HIT_TTL_MS } from "@/lib/tenant-lookup"
import { getTenantThemeConfig } from "@/lib/theme-runtime"
import { createTtlCache } from "@/lib/ttl-cache"

// The public endpoint lists open gatherings. Keep only their themes; a new
// (or bogus) slug on the same tenant must not trigger another list request.
const themes = createTtlCache<Map<string, ThemeConfig | null>>({
  maxEntries: 100,
})

export async function lookupPopupTheme(tenantId: string, slug: string) {
  try {
    const bySlug = await themes.get(
      tenantId,
      async () => {
        const response = await fetch(
          `${process.env.NEXT_PUBLIC_API_URL}/api/v1/popups/public/list`,
          {
            headers: { "X-Tenant-Id": tenantId },
            cache: "no-store",
            signal: AbortSignal.timeout(2000),
          },
        )
        if (!response.ok) throw new Error(`Popup lookup: ${response.status}`)
        const popups: PopupPublic[] = await response.json()
        return new Map(popups.map((p) => [p.slug, getTenantThemeConfig(p)]))
      },
      () => TENANT_HIT_TTL_MS,
    )
    return bySlug.get(slug) ?? null
  } catch (error) {
    console.error("Failed to resolve gathering theme", { tenantId, error })
    return null
  }
}
