"use client"

import { FileSignature } from "lucide-react"
import Link from "next/link"
import { useTranslation } from "react-i18next"
import { Button } from "@/components/ui/button"
import { useWaiverStatus } from "@/hooks/useWaiverStatus"
import { waiverCompletion } from "@/lib/waiver"
import { useCityProvider } from "@/providers/cityProvider"

/** Waiver row for the purchases page: status at a glance, link to the waiver. */
export default function WaiverPassesEntry() {
  const { t } = useTranslation()
  const city = useCityProvider().getCity()
  const status = useWaiverStatus()
  if (!city || !status.data?.version) return null
  const {
    hasRequired,
    outstanding,
    needsStaffReview,
    signingInPerson,
    allCovered,
  } = waiverCompletion(status.data)
  if (!hasRequired) return null
  return (
    <div className="mb-8 flex items-center gap-3 rounded-lg border bg-card p-3 sm:p-4">
      <FileSignature
        className="h-5 w-5 shrink-0 text-pass-text"
        aria-hidden="true"
      />
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium">{t("waivers.nav")}</p>
        <div className="text-sm text-muted-foreground">
          {outstanding > 0 && (
            <p>{t("waivers.passes_outstanding", { count: outstanding })}</p>
          )}
          {needsStaffReview && <p>{t("waivers.status.unverifiable")}</p>}
          {signingInPerson && <p>{t("waivers.in_person_title")}</p>}
          {allCovered && <p>{t("waivers.passes_ok")}</p>}
        </div>
      </div>
      <Button asChild size="sm" variant="outline" className="shrink-0">
        <Link href={`/portal/${city.slug}/waivers`}>
          {outstanding > 0
            ? t("waivers.banner_action")
            : t("waivers.passes_view")}
        </Link>
      </Button>
    </div>
  )
}
