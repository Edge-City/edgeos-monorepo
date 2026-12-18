"use client"

import { CheckCircle2, FileSignature } from "lucide-react"
import Link from "next/link"
import { useTranslation } from "react-i18next"
import type { WaiverStatus } from "@/client"
import { Button } from "@/components/ui/button"
import { summarizeWaiverCoverage } from "@/lib/waiver"

/** Online check-in: shows the real waiver status and links to the waiver page. */
export default function WaiverCheckInNotice({
  popupSlug,
  statuses,
}: {
  popupSlug: string
  statuses: WaiverStatus[]
}) {
  const { t } = useTranslation()
  const { hasRequired, outstanding, needsStaffReview } =
    summarizeWaiverCoverage(statuses)
  if (!hasRequired) return null
  if (!outstanding && !needsStaffReview) {
    return (
      <div className="flex items-center gap-3 rounded-2xl border bg-card p-4 text-sm">
        <CheckCircle2
          className="h-5 w-5 shrink-0 text-green-700"
          aria-hidden="true"
        />
        {t("waivers.checkin_ok")}
      </div>
    )
  }
  return (
    <div className="rounded-2xl border border-amber-500/30 bg-amber-50 p-4">
      <div className="flex items-start gap-3">
        <FileSignature
          className="mt-0.5 h-5 w-5 shrink-0 text-amber-700"
          aria-hidden="true"
        />
        <div className="space-y-1 text-sm">
          {outstanding > 0 && (
            <p>{t("waivers.checkin_prompt", { count: outstanding })}</p>
          )}
          {needsStaffReview && (
            <p className="font-medium">{t("waivers.status.unverifiable")}</p>
          )}
          <p>{t("waivers.unverifiable_row")}</p>
        </div>
      </div>
      {outstanding > 0 && (
        <Button asChild className="mt-3 h-11 w-full rounded-xl">
          <Link href={`/portal/${popupSlug}/waivers`}>
            {t("waivers.passes_view")}
          </Link>
        </Button>
      )}
    </div>
  )
}
