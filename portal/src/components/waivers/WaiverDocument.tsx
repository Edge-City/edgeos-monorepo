"use client"

import { useTranslation } from "react-i18next"
import type { WaiverVersionPublic } from "@/client"
import { Badge } from "@/components/ui/badge"

/** The published version exactly as structured. Text is rendered verbatim. */
export function WaiverDocument({ version }: { version: WaiverVersionPublic }) {
  const { t } = useTranslation()
  const { content } = version
  return (
    <article className="space-y-4 rounded-xl border bg-card p-4 text-sm leading-relaxed sm:p-6">
      <header className="space-y-2">
        {content.pending_counsel_review && (
          <Badge variant="outline" className="border-amber-500 text-amber-700">
            {t("waivers.pending_counsel")}
          </Badge>
        )}
        <h2 className="text-xl font-semibold tracking-tight">
          {content.title}
        </h2>
        <p className="text-xs text-muted-foreground">
          {t("waivers.version_label", { number: version.version_number })}
        </p>
      </header>
      <p className="whitespace-pre-line">{content.intro}</p>
      <ol className="space-y-3">
        {content.clauses.map((clause) => (
          <li key={clause.id}>
            <h3 className="font-semibold">{clause.heading}</h3>
            <p className="whitespace-pre-line">{clause.body}</p>
          </li>
        ))}
      </ol>
      <p className="whitespace-pre-line">{content.closing}</p>
      <p className="whitespace-pre-line text-muted-foreground">
        {content.esign_notice}
      </p>
      <p className="whitespace-pre-line text-muted-foreground">
        {content.guardian_notice}
      </p>
    </article>
  )
}
