import { useQuery } from "@tanstack/react-query"
import { BadgeCheck, CircleDashed, Sparkles } from "lucide-react"

import {
  ApiError,
  type ApplicationEvidencePublic,
  ApplicationEvidenceService,
  type EvidenceItem,
  type EvidenceOverall,
  type EvidenceQuestion,
} from "@/client"
import { Button } from "@/components/ui/button"
import { Separator } from "@/components/ui/separator"
import { useWorkspace } from "@/contexts/WorkspaceContext"
import useAuth from "@/hooks/useAuth"
import { cn } from "@/lib/utils"

/** The API answers 404 when the panel is off for this application, 403 when the role is refused. */
function isHiddenStatus(error: unknown): boolean {
  return (
    error instanceof ApiError && (error.status === 404 || error.status === 403)
  )
}

/** Only http(s) URLs become links; anything else renders as plain text. */
export function safeHttpUrl(value: string | null): string | null {
  if (!value) return null
  try {
    const url = new URL(value)
    return url.protocol === "http:" || url.protocol === "https:"
      ? url.href
      : null
  } catch {
    return null
  }
}

/** 0 is a real score; only null is unknown. */
export function formatScore(score: number | null): string {
  return score === null ? "Unknown" : `${score}/10`
}

/** Consecutive questions with the same group share a header; order is as supplied. */
export function groupQuestions(
  questions: EvidenceQuestion[],
): { group: string; questions: EvidenceQuestion[] }[] {
  const groups: { group: string; questions: EvidenceQuestion[] }[] = []
  for (const question of questions) {
    const last = groups[groups.length - 1]
    if (last && last.group === question.group) last.questions.push(question)
    else groups.push({ group: question.group, questions: [question] })
  }
  return groups
}

function formatGeneratedAt(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  })
}

function itemDomId(applicationId: string, itemId: string): string {
  return `ai-evidence-${applicationId}-${itemId}`
}

function Citations({
  applicationId,
  ids,
  numbers,
}: {
  applicationId: string
  ids: string[]
  numbers: Map<string, number>
}) {
  const cited = ids.filter((id) => numbers.has(id))
  if (cited.length === 0) return null

  const jump = (id: string) => {
    const el = document.getElementById(itemDomId(applicationId, id))
    el?.scrollIntoView({ block: "center", behavior: "smooth" })
    el?.focus({ preventScroll: true })
  }

  return (
    <span className="inline-flex flex-wrap items-center gap-1">
      {cited.map((id) => (
        <button
          key={id}
          type="button"
          onClick={() => jump(id)}
          aria-label={`Evidence ${numbers.get(id)}`}
          className="inline-flex h-5 min-w-5 items-center justify-center rounded border bg-muted px-1 font-mono text-[11px] tabular-nums text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          {numbers.get(id)}
        </button>
      ))}
    </span>
  )
}

function Summary({
  title,
  summary,
  applicationId,
  numbers,
}: {
  title: string
  summary: ApplicationEvidencePublic["organization"]
  applicationId: string
  numbers: Map<string, number>
}) {
  return (
    <div className="space-y-1">
      <h4 className="text-sm font-medium">{title}</h4>
      {summary ? (
        <p className="text-sm">
          {summary.summary}{" "}
          <Citations
            applicationId={applicationId}
            ids={summary.evidence_ids}
            numbers={numbers}
          />
        </p>
      ) : (
        <p className="text-sm text-muted-foreground">Unknown</p>
      )}
    </div>
  )
}

function QuestionRow({
  question,
  applicationId,
  numbers,
}: {
  question: EvidenceQuestion
  applicationId: string
  numbers: Map<string, number>
}) {
  const unknown = question.score === null
  return (
    <li className="space-y-1 py-3">
      <div className="flex items-start justify-between gap-3">
        <p className="min-w-0 text-sm">{question.question}</p>
        <span
          className={cn(
            "shrink-0 font-mono text-sm tabular-nums",
            unknown && "font-sans text-muted-foreground",
          )}
        >
          {formatScore(question.score)}
        </span>
      </div>
      {question.rationale && (
        <p className="text-xs text-muted-foreground">{question.rationale}</p>
      )}
      <Citations
        applicationId={applicationId}
        ids={question.evidence_ids}
        numbers={numbers}
      />
    </li>
  )
}

function EvidenceItemRow({
  item,
  number,
  applicationId,
}: {
  item: EvidenceItem
  number: number
  applicationId: string
}) {
  const href = safeHttpUrl(item.source_url)
  return (
    <li
      id={itemDomId(applicationId, item.id)}
      tabIndex={-1}
      className="space-y-1 py-3 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      <div className="flex items-start gap-2">
        <span className="mt-0.5 inline-flex h-5 min-w-5 shrink-0 items-center justify-center rounded border bg-muted px-1 font-mono text-[11px] tabular-nums text-muted-foreground">
          {number}
        </span>
        <div className="min-w-0 flex-1 space-y-1">
          <p className="text-sm">{item.claim}</p>
          <p className="break-words text-xs text-muted-foreground">
            {href ? (
              <a
                href={href}
                target="_blank"
                rel="noopener noreferrer"
                className="text-primary hover:underline"
              >
                {item.source_title}
              </a>
            ) : (
              item.source_title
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
      </div>
    </li>
  )
}

function Heading({ children }: { children: React.ReactNode }) {
  return (
    <h4 className="px-1 text-xs font-medium uppercase tracking-wider text-muted-foreground">
      {children}
    </h4>
  )
}

/** Overall is server-computed; coverage is always shown with it. */
export function formatOverall(overall: EvidenceOverall): string {
  const score =
    overall.score === null ? "Unknown" : `${overall.score.toFixed(1)}/10`
  return `${score} from ${overall.scored_count} of ${overall.question_count} questions`
}

function Report({
  report,
  applicationId,
}: {
  report: ApplicationEvidencePublic
  applicationId: string
}) {
  const numbers = new Map(report.items.map((item, i) => [item.id, i + 1]))
  const groups = groupQuestions(report.questions)

  return (
    <div className="space-y-6">
      <p className="flex items-baseline justify-between gap-3 text-sm">
        <span className="font-medium">Overall</span>
        <span className="font-mono tabular-nums">
          {formatOverall(report.overall)}
        </span>
      </p>
      <div className="space-y-4">
        <Summary
          title="Organization"
          summary={report.organization}
          applicationId={applicationId}
          numbers={numbers}
        />
        <Summary
          title="Plans"
          summary={report.plans}
          applicationId={applicationId}
          numbers={numbers}
        />
      </div>

      {groups.map(({ group, questions }, i) => (
        <section key={`${i}-${group}`} className="space-y-1">
          <Heading>{group}</Heading>
          <ul className="divide-y divide-border">
            {questions.map((question) => (
              <QuestionRow
                key={question.key}
                question={question}
                applicationId={applicationId}
                numbers={numbers}
              />
            ))}
          </ul>
        </section>
      ))}

      {report.items.length > 0 && (
        <section className="space-y-1">
          <Heading>Evidence</Heading>
          <ul className="divide-y divide-border">
            {report.items.map((item, i) => (
              <EvidenceItemRow
                key={item.id}
                item={item}
                number={i + 1}
                applicationId={applicationId}
              />
            ))}
          </ul>
        </section>
      )}

      {report.follow_ups.length > 0 && (
        <section className="space-y-1">
          <Heading>Ask next</Heading>
          <ul className="list-disc space-y-1 pl-6 text-sm">
            {report.follow_ups.map((text) => (
              <li key={text}>{text}</li>
            ))}
          </ul>
        </section>
      )}

      <p className="border-t pt-3 text-xs text-muted-foreground">
        Rubric {report.rubric_version} · Generated{" "}
        {formatGeneratedAt(report.generated_at)} · Evidence:{" "}
        {report.evidence_model} · Scoring: {report.scoring_model}
      </p>
    </div>
  )
}

/**
 * Reviewer-only evidence report. The parent decides whether to mount it
 * (popup flag on, operator role, submitted application); the API's 404/403
 * hide it again. Fetched once on open: no polling, no generation.
 */
export function ApplicationAiEvidence({
  applicationId,
  popupId,
}: {
  applicationId: string
  popupId: string
}) {
  const { user } = useAuth()
  const { effectiveTenantId } = useWorkspace()
  // A report is never shown from an earlier mount: access is re-checked by the
  // server every time the panel opens, and nothing is kept once it closes.
  const { data, error, isLoading, isError, isFetching, refetch } = useQuery({
    queryKey: [
      "application-ai-evidence",
      user?.id,
      effectiveTenantId,
      applicationId,
      popupId,
    ],
    enabled: Boolean(user?.id),
    queryFn: ({ signal }) => {
      const request = ApplicationEvidenceService.getApplicationEvidence({
        applicationId,
        popupId,
      })
      // Unmounting aborts the query; cancel the HTTP request with it.
      signal.addEventListener("abort", () => request.cancel())
      return request
    },
    retry: false,
    refetchOnWindowFocus: false,
    staleTime: 0,
    gcTime: 0,
    refetchOnMount: "always",
  })

  if (isError && isHiddenStatus(error)) return null

  const report = (data ?? null) as ApplicationEvidencePublic | null

  return (
    <>
      <Separator />
      <section
        aria-labelledby="ai-evidence-title"
        className="space-y-3 rounded-lg border bg-card p-4"
      >
        <h3
          id="ai-evidence-title"
          className="flex items-center gap-2 text-xs font-medium uppercase tracking-wider text-muted-foreground"
        >
          <Sparkles className="h-3.5 w-3.5" aria-hidden />
          AI evidence
        </h3>
        {isLoading || isFetching ? (
          <p className="text-sm text-muted-foreground">Loading…</p>
        ) : isError ? (
          <div className="flex items-center justify-between gap-3">
            <span className="text-sm text-muted-foreground">
              Unable to load AI evidence.
            </span>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => refetch()}
            >
              Retry
            </Button>
          </div>
        ) : report ? (
          <Report report={report} applicationId={applicationId} />
        ) : (
          <p className="text-sm text-muted-foreground">No report yet.</p>
        )}
      </section>
    </>
  )
}
