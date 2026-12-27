"use client"

import { FileSignature } from "lucide-react"
import Link from "next/link"
import { usePathname } from "next/navigation"
import { useTranslation } from "react-i18next"
import { Button } from "@/components/ui/button"
import { useWaiverStatus } from "@/hooks/useWaiverStatus"
import { outstandingWaiverAttendees } from "@/lib/waiver"
import { useCityProvider } from "@/providers/cityProvider"

/** Shell-level reminder: shows on every portal page, including custom-home popups. */
export default function WaiverReminder() {
  const { t } = useTranslation()
  const pathname = usePathname()
  const city = useCityProvider().getCity()
  const status = useWaiverStatus()
  const outstanding = outstandingWaiverAttendees(status.data?.attendees)
  const href = city ? `/portal/${city.slug}/waivers` : null

  if (
    !city ||
    !href ||
    !status.data?.version ||
    outstanding.length === 0 ||
    pathname === href
  ) {
    return null
  }

  return (
    <div className="w-full px-4 pt-4" data-testid="waiver-reminder">
      <div className="mx-auto flex max-w-5xl flex-wrap items-center gap-3 rounded-lg border border-amber-500/30 bg-amber-50 p-3 sm:flex-nowrap sm:p-4">
        <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-background text-amber-700">
          <FileSignature className="h-4 w-4" aria-hidden="true" />
        </div>
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium text-foreground">
            {t("waivers.banner_title")}
          </p>
          <p className="text-sm text-muted-foreground">
            {t("waivers.banner_body", {
              count: outstanding.length,
              popup: city.name,
            })}
          </p>
        </div>
        <Button asChild size="sm" className="ml-auto shrink-0">
          <Link href={href}>{t("waivers.banner_action")}</Link>
        </Button>
      </div>
    </div>
  )
}
