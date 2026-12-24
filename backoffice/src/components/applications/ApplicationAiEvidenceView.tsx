import { BadgeCheck, ChevronDown, CircleDashed, Sparkles } from "lucide-react"
import { useId, useState } from "react"

import { cn } from "@/lib/utils"

import type {
  BriefSection,
  BriefSource,
  DetailEvidence,
  EvidenceView,
} from "./applicationAiEvidenceModel"

/** 0 is a real score; only null is unrated. */
export function formatScore(score: number | null): string {
  return score === null ? "Not rated" : `${score}/10`
}

/** Without a score the line says so; a low score is never implied. */
export function formatScoreLine(overall: EvidenceView["overall"]): string {
  return overall.score === null
    ? "AI score: not enough information"
    : `AI score: ${overall.score.toFixed(1)} out of 10`
}

export function formatCoverage(overall: EvidenceView["overall"]): string {
  return `from ${overall.scored} of ${overall.total} questions`
}

function sectionTitle(key: BriefSection["key"], gathering: string | null) {
  switch (key) {
    case "who":
      return "Who they are"
    case "plans":
      return `What they want to do ${gathering ? `in ${gathering}` : "at the gathering"}`
    case "done":
      return "What they've done before"
    case "missing":
      return "What we couldn't find"
  }
}

function SourceLink({ source }: { source: BriefSource }) {
  return (
    <span className="inline-flex items-center gap-1 text-xs">
      {source.url ? (
        <a
          href={source.url}
          target="_blank"
          rel="noopener noreferrer"
          className="text-primary underline-offset-2 hover:underline"
        >
          {source.label}
        </a>
      ) : (
        <span className="text-muted-foreground">{source.label}</span>
      )}
      {!source.verified && (
        <span className="rounded border border-dashed px-1 text-[11px] text-muted-foreground">
          Unverified
        </span>
      )}
    </span>
  )
}

function Section({
  section,
  gathering,
}: {
  section: BriefSection
  gathering: string | null
}) {
  return (
    <div className="space-y-1">
      <h4 className="text-sm font-semibold">
        {sectionTitle(section.key, gathering)}
      </h4>
      <p className="text-sm leading-relaxed">{section.text}</p>
      {section.sources.length > 0 && (
        <p className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="text-xs text-muted-foreground">Sources:</span>
          {section.sources.map((source) => (
            <SourceLink
              key={`${source.url ?? source.label}|${source.verified}`}
              source={source}
            />
          ))}
        </p>
      )}
    </div>
  )
}

function jumpTo(domId: string) {
  const el = document.getElementById(domId)
  el?.scrollIntoView({ block: "center", behavior: "smooth" })
  el?.focus({ preventScroll: true })
}

function EvidenceRow({ item }: { item: DetailEvidence }) {
  return (
    <li
      id={item.domId}
      tabIndex={-1}
      className="flex items-start gap-2 py-3 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      <span className="mt-0.5 inline-flex h-5 min-w-5 shrink-0 items-center justify-center rounded border bg-muted px-1 font-mono text-[11px] tabular-nums text-muted-foreground">
        {item.number}
      </span>
      <div className="min-w-0 flex-1 space-y-1">
        <p className="text-sm">{item.claim}</p>
        <p className="break-words text-xs text-muted-foreground">
          {item.url ? (
            <a
              href={item.url}
              target="_blank"
              rel="noopener noreferrer"
              className="text-primary hover:underline"
            >
              {item.label}
            </a>
          ) : (
            item.label
          )}
        </p>
        {item.excerpt && (
          <blockquote className="whitespace-pre-wrap break-words border-l-2 pl-2 text-xs italic text-muted-foreground">
            {item.excerpt}
          </blockquote>
        )}
      </div>
      <span
        className={cn(
          "inline-flex shrink-0 items-center gap-1 text-xs",
          item.verified ? "text-foreground" : "text-muted-foreground",
        )}
      >
        {item.verified ? (
          <BadgeCheck className="h-3.5 w-3.5" aria-hidden />
        ) : (
          <CircleDashed className="h-3.5 w-3.5" aria-hidden />
        )}
        {item.verified ? "Verified" : "Unverified"}
      </span>
    </li>
  )
}

function Details({ view, id }: { view: EvidenceView; id: string }) {
  const byNumber = new Map(view.evidence.map((e) => [e.number, e]))
  return (
    <div id={id} className="space-y-5 border-t border-info/25 pt-4">
      <p className="text-sm text-muted-foreground">
        The AI rates each question from 0 to 10 using only the evidence it
        found, and leaves a question unrated when it finds none. The score is
        the average of the rated questions, and is shown once at least{" "}
        {view.overall.minScored} are rated.
      </p>
      {view.groups.map(({ group, questions }, i) => (
        <section key={`${i}-${group}`} className="space-y-1">
          <h5 className="text-xs font-medium uppercase tracking-wider text-muted-foreground">
            {group}
          </h5>
          <ul className="divide-y divide-border">
            {questions.map((q) => (
              <li key={q.key} className="space-y-1 py-3">
                <div className="flex items-start justify-between gap-3">
                  <p className="min-w-0 text-sm">{q.question}</p>
                  <span
                    className={cn(
                      "shrink-0 font-mono text-sm tabular-nums",
                      q.score === null && "font-sans text-muted-foreground",
                    )}
                  >
                    {formatScore(q.score)}
                  </span>
                </div>
                {q.rationale && (
                  <p className="text-xs text-muted-foreground">{q.rationale}</p>
                )}
                {q.evidence.length > 0 && (
                  <span className="inline-flex flex-wrap items-center gap-1">
                    {q.evidence.map((n) => (
                      <button
                        key={n}
                        type="button"
                        onClick={() => jumpTo(byNumber.get(n)?.domId ?? "")}
                        aria-label={`Evidence ${n}`}
                        className="inline-flex h-5 min-w-5 items-center justify-center rounded border bg-muted px-1 font-mono text-[11px] tabular-nums text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                      >
                        {n}
                      </button>
                    ))}
                  </span>
                )}
              </li>
            ))}
          </ul>
        </section>
      ))}
      {view.evidence.length > 0 && (
        <section className="space-y-1">
          <h5 className="text-xs font-medium uppercase tracking-wider text-muted-foreground">
            Evidence
          </h5>
          <ul className="divide-y divide-border">
            {view.evidence.map((item) => (
              <EvidenceRow key={item.number} item={item} />
            ))}
          </ul>
        </section>
      )}
    </div>
  )
}

/** Pure presentation: every citation is already resolved into `view`. */
export function EvidenceBrief({
  view,
  gathering,
}: {
  view: EvidenceView
  gathering: string | null
}) {
  const [open, setOpen] = useState(false)
  const detailsId = useId()

  return (
    <div className="space-y-5">
      {view.sections.map((section) => (
        <Section key={section.key} section={section} gathering={gathering} />
      ))}

      {view.asks.length > 0 && (
        <div className="space-y-1">
          <h4 className="text-sm font-semibold">What to ask them</h4>
          <ul className="list-disc space-y-1 pl-5 text-sm">
            {view.asks.map((text) => (
              <li key={text}>{text}</li>
            ))}
          </ul>
        </div>
      )}

      <div className="space-y-3 border-t border-info/25 pt-3">
        <button
          type="button"
          aria-expanded={open}
          aria-controls={detailsId}
          onClick={() => setOpen((v) => !v)}
          className="flex w-full items-center justify-between gap-3 rounded text-left text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <span>
            <span className="font-semibold">
              {formatScoreLine(view.overall)}
            </span>{" "}
            <span className="text-muted-foreground">
              ({formatCoverage(view.overall)})
            </span>
          </span>
          <span className="inline-flex shrink-0 items-center gap-1 text-xs text-muted-foreground">
            {open ? "Hide questions" : "Show questions"}
            <ChevronDown
              className={cn(
                "h-4 w-4 transition-transform",
                open && "rotate-180",
              )}
              aria-hidden
            />
          </span>
        </button>
        {open && <Details view={view} id={detailsId} />}
      </div>

      <p className="text-xs text-muted-foreground">{view.meta}</p>
    </div>
  )
}

export function EvidencePanelFrame({
  children,
}: {
  children: React.ReactNode
}) {
  return (
    <section
      aria-labelledby="ai-evidence-title"
      className="space-y-3 rounded-lg border border-info/25 bg-info-soft p-4 text-foreground"
    >
      <h3
        id="ai-evidence-title"
        className="flex items-center gap-2 text-xs font-medium uppercase tracking-wider text-muted-foreground"
      >
        <Sparkles className="h-3.5 w-3.5" aria-hidden />
        AI evidence
      </h3>
      {children}
    </section>
  )
}
