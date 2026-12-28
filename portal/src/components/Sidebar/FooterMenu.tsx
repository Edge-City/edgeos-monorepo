import { Github, LogOut, Newspaper, Star, User } from "lucide-react"
import { useRouter } from "next/navigation"
import { useEffect, useState } from "react"
import { useTranslation } from "react-i18next"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import useAuth from "@/hooks/useAuth"
import { useTenant } from "@/providers/tenantProvider"
import {
  SidebarFooter,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  useSidebar,
} from "./SidebarComponents"

const REPO_URL = "https://github.com/p2p-lanes/EdgeOS"

const STARS_CACHE_KEY = "edgeos:github-stars"
const STARS_CACHE_TTL_MS = 60 * 60 * 1000

function readCachedStars(): number | null {
  try {
    const raw = window.sessionStorage.getItem(STARS_CACHE_KEY)
    if (!raw) return null
    const { count, at } = JSON.parse(raw) as { count?: unknown; at?: unknown }
    if (typeof count !== "number" || typeof at !== "number") return null
    return Date.now() - at < STARS_CACHE_TTL_MS ? count : null
  } catch {
    return null
  }
}

/**
 * The repo's star count, or null when GitHub can't give one. GitHub answers
 * a rate-limited or failed request with an error body that has no
 * `stargazers_count`; reading it as a count rendered an empty star badge.
 * The count is kept for the session so every page load doesn't spend the
 * visitor's small unauthenticated GitHub quota.
 */
async function getGitHubStars(): Promise<number | null> {
  const cached = readCachedStars()
  if (cached !== null) return cached
  try {
    const response = await fetch(
      "https://api.github.com/repos/p2p-lanes/EdgeOS",
    )
    if (!response.ok) return null
    const data = (await response.json()) as { stargazers_count?: unknown }
    const count = data.stargazers_count
    if (typeof count !== "number") return null
    try {
      window.sessionStorage.setItem(
        STARS_CACHE_KEY,
        JSON.stringify({ count, at: Date.now() }),
      )
    } catch {
      // Storage full or blocked: the count still shows, just uncached.
    }
    return count
  } catch {
    return null
  }
}

const FooterMenu = () => {
  const { t } = useTranslation()
  const router = useRouter()
  const { setOpenMobile } = useSidebar()
  const { logout } = useAuth()
  const { tenant } = useTenant()
  const [stars, setStars] = useState<number | null>(null)
  const [confirmingSignOut, setConfirmingSignOut] = useState(false)

  useEffect(() => {
    const fetchStars = async () => {
      const count = await getGitHubStars()
      setStars(count)
    }

    fetchStars()
  }, [])

  return (
    <SidebarFooter data-edgeos-part="sidebar-footer">
      <SidebarMenu>
        {stars !== null && (
          <SidebarMenuItem>
            <SidebarMenuButton
              onClick={() =>
                window.open(REPO_URL, "_blank", "noopener,noreferrer")
              }
            >
              <Github className="size-4" />
              <span className="text-sm font-medium group-data-[collapsible=icon]:hidden">
                EdgeOS
              </span>
              <div className="ml-auto flex items-center gap-1 group-data-[collapsible=icon]:hidden">
                <Star className="size-3.5 fill-amber-400 text-amber-400" />
                <span className="font-medium">{stars}</span>
              </div>
            </SidebarMenuButton>
          </SidebarMenuItem>
        )}
        {tenant?.newsletter_url && (
          <SidebarMenuItem>
            <SidebarMenuButton asChild>
              <a
                href={tenant.newsletter_url}
                target="_blank"
                rel="noopener noreferrer"
              >
                <Newspaper className="size-4" />
                <span className="ml-3 truncate text-xs font-semibold group-data-[collapsible=icon]:hidden">
                  {t("newsletter.link", { tenant: tenant.name })}
                </span>
              </a>
            </SidebarMenuButton>
          </SidebarMenuItem>
        )}
        <SidebarMenuItem className="my-4">
          <SidebarMenuButton
            onClick={() => {
              setOpenMobile(false)
              router.push("/portal/profile")
            }}
          >
            <User className="size-4" />
            <span className="text-sm font-medium">
              {t("profile.my_profile")}
            </span>
          </SidebarMenuButton>
          {/* Shown on hover or keyboard focus, and always on touch screens,
              where there is no hover. It sits beside My Profile; collapsed,
              it becomes an icon in its own row below. Signing out asks first
              so one stray tap can't do it. */}
          <button
            type="button"
            data-edgeos-part="nav-sign-out"
            className="absolute right-1 top-1/2 flex h-6 -translate-y-1/2 items-center justify-center gap-2 rounded-md border border-sidebar-border bg-sidebar px-2 text-xs font-medium text-sidebar-foreground opacity-0 outline-none ring-sidebar-ring hover:border-sidebar-foreground focus-visible:opacity-100 focus-visible:ring-2 group-focus-within/menu-item:opacity-100 group-hover/menu-item:opacity-100 [@media(hover:none)]:opacity-100 group-data-[collapsible=icon]:static group-data-[collapsible=icon]:mt-1 group-data-[collapsible=icon]:h-8 group-data-[collapsible=icon]:w-full group-data-[collapsible=icon]:translate-y-0 group-data-[collapsible=icon]:border-transparent"
            onClick={() => setConfirmingSignOut(true)}
          >
            <LogOut
              aria-hidden="true"
              className="hidden size-4 group-data-[collapsible=icon]:block"
            />
            <span className="group-data-[collapsible=icon]:sr-only">
              {t("profile.sign_out")}
            </span>
          </button>
        </SidebarMenuItem>
      </SidebarMenu>
      <Dialog open={confirmingSignOut} onOpenChange={setConfirmingSignOut}>
        <DialogContent
          hasCloseButton={false}
          aria-describedby={undefined}
          className="w-[calc(100%-2rem)] max-w-sm rounded-lg"
        >
          <DialogHeader>
            <DialogTitle>{t("profile.sign_out_title")}</DialogTitle>
          </DialogHeader>
          <DialogFooter className="gap-2 sm:space-x-0">
            <Button variant="ghost" onClick={() => setConfirmingSignOut(false)}>
              {t("common.cancel")}
            </Button>
            <Button onClick={() => logout()}>{t("profile.sign_out")}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </SidebarFooter>
  )
}
export default FooterMenu
