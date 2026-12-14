"use client"

import { useTranslation } from "react-i18next"
import type { WaiverStatus } from "@/client"
import { Badge } from "@/components/ui/badge"
import { cn } from "@/lib/utils"

const STYLES: Record<WaiverStatus | "unverifiable", string> = {
  signed: "border-green-600/30 bg-green-50 text-green-700",
  missing: "border-amber-500/40 bg-amber-50 text-amber-800",
  outdated: "border-amber-500/40 bg-amber-50 text-amber-800",
  legacy: "border-slate-400/40 bg-slate-50 text-slate-700",
  unverifiable: "border-amber-500/40 bg-amber-50 text-amber-800",
}

export function WaiverStatusBadge({
  status,
}: {
  status: WaiverStatus | "unverifiable"
}) {
  const { t } = useTranslation()
  return (
    <Badge variant="outline" className={cn("shrink-0", STYLES[status])}>
      {t(`waivers.status.${status}`)}
    </Badge>
  )
}
