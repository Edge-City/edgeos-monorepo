import { useQuery } from "@tanstack/react-query"
import { BadgeCheck, CircleDashed, Sparkles } from "lucide-react"

import { Button } from "@/components/ui/button"
import { Separator } from "@/components/ui/separator"
import { useWorkspace } from "@/contexts/WorkspaceContext"
import useAuth from "@/hooks/useAuth"
import { cn } from "@/lib/utils"

/** Report as served by `GET /api/ai/applications/:id/evidence` (c3po `application-evidence-v1`). */
export interface EvidenceReport {
  version: string
  revision: string
  /** Epoch milliseconds. */
  created: number
  /** Epoch milliseconds. */
  expires: number
  state: string
  project: {
    name: string
    status: "verified" | "reported" | "unknown"
    description: string
    quote: string
    source: string
    url: string
    question: string
  }
  lead: string
  read: string
  ask: string
  notice: string
  sources: { label: string; url: string; note: string }[]
  questions: { question: string; value: number | null; evidence: string }[]
  overall: {
    score: number | null
    scored_count: number
    question_count: number
    min_scored: number
  }
}

/** The service answers 404 when the panel is off for this application, 403 when the role is refused. */
class HiddenError extends Error {}

async function fetchEvidence({
  applicationId,
  popupId,
  tenantId,
  signal,
}: {
  applicationId: string
  popupId: string
  tenantId: string | null
  signal: AbortSignal
}): Promise<EvidenceReport | null> {
  const headers: Record<string, string> = {
    Authorization: `Bearer ${localStorage.getItem("access_token") ?? ""}`,
  }
  if (tenantId) headers["X-Tenant-Id"] = tenantId
  const response = await fetch(
    `/api/ai/applications/${encodeURIComponent(applicationId)}/evidence?popup_id=${encodeURIComponent(popupId)}`,
    { headers, signal, cache: "no-store", redirect: "error" },
  )
  if (response.status === 403 || response.status === 404) {
    throw new HiddenError()
  }
  if (!response.ok)
    throw new Error(`Evidence request failed (${response.status})`)
  return (await response.json()) as EvidenceReport | null
}

/** Only http(s) URLs become links; anything else renders as plain text. */
export function safeHttpUrl(value: string | null | undefined): string | null {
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

/** Overall is server-computed; coverage is always shown with it. */
export function formatOverall(overall: EvidenceReport["overall"]): string {
  const score =
    overall.score === null ? "Unknown" : `${overall.score.toFixed(1)}/10`
  return `${score} from ${overall.scored_count} of ${overall.question_count} questions`
}

/** The project question and the worker's ask are often the same sentence. */
export function followUps(report: EvidenceReport): string[] {
  const seen = new Set<string>()
  const result: string[] = []
  for (const raw of [report.project.question, report.ask]) {
    const text = raw.trim()
    const key = text.toLowerCase().replace(/\s+/g, " ")
    if (!text || seen.has(key)) continue
    seen.add(key)
    result.push(text)
  }
  return result
}

function formatTime(ms: number): string {
  const date = new Date(ms)
  if (Number.isNaN(date.getTime())) return ""
  return date.toLocaleString(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  })
}

function SourceLink({ url, children }: { url: string; children: string }) {
  const href = safeHttpUrl(url)
  if (!href) return <>{children}</>
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className="text-primary hover:underline"
    >
      {children}
    </a>
  )
}

function Heading({ children }: { children: React.ReactNode }) {
  return (
    <h4 className="px-1 text-xs font-medium uppercase tracking-wider text-muted-foreground">
      {children}
    </h4>
  )
}

const PROJECT_STATUS = {
  verified: { label: "Verified", Icon: BadgeCheck },
  reported: { label: "Self-reported", Icon: CircleDashed },
  unknown: { label: "Unknown", Icon: CircleDashed },
} as const

function Project({ project }: { project: EvidenceReport["project"] }) {
  const { label, Icon } = PROJECT_STATUS[project.status]
  const known = project.status !== "unknown"
  return (
    <section className="space-y-1">
      <Heading>Organization or project</Heading>
      <div className="space-y-2 px-1">
        <div className="flex items-start justify-between gap-3">
          <p className="min-w-0 break-words text-sm font-medium">
            {project.name}
          </p>
          <span
            className={cn(
              "inline-flex shrink-0 items-center gap-1 text-xs",
              project.status === "verified"
                ? "text-foreground"
                : "text-muted-foreground",
            )}
          >
            <Icon className="h-3.5 w-3.5" aria-hidden />
            {label}
          </span>
        </div>
        {known && project.description && (
          <p className="whitespace-pre-wrap break-words text-sm">
            {project.description}
          </p>
        )}
        {known && project.source && (
          <p className="break-words text-xs text-muted-foreground">
            {project.url ? (
              <SourceLink url={project.url}>{project.source}</SourceLink>
            ) : (
              project.source
            )}
          </p>
        )}
        {known && project.quote && (
          <blockquote className="whitespace-pre-wrap break-words border-l-2 pl-2 text-xs italic text-muted-foreground">
            {project.quote}
          </blockquote>
        )}
      </div>
    </section>
  )
}

function Report({ report }: { report: EvidenceReport }) {
  const asks = followUps(report)
  const sources = report.sources.filter((s) => s.url || s.label)

  return (
    <div className="space-y-6">
      <p className="flex flex-wrap items-baseline justify-between gap-x-3 text-sm">
        <span className="font-medium">Overall</span>
        <span className="font-mono tabular-nums">
          {formatOverall(report.overall)}
        </span>
      </p>

      <Project project={report.project} />

      {(report.lead || report.read) && (
        <section className="space-y-1">
          <Heading>Read</Heading>
          <div className="space-y-2 px-1 text-sm">
            {report.lead && (
              <p className="whitespace-pre-wrap break-words">{report.lead}</p>
            )}
            {report.read && (
              <p className="whitespace-pre-wrap break-words">{report.read}</p>
            )}
          </div>
        </section>
      )}

      {sources.length > 0 && (
        <section className="space-y-1">
          <Heading>Sources</Heading>
          <ul className="divide-y divide-border">
            {sources.map((source, i) => (
              <li
                key={`${i}-${source.url}`}
                className="space-y-0.5 px-1 py-2 text-sm"
              >
                <p className="break-words">
                  <SourceLink url={source.url}>
                    {source.label || source.url}
                  </SourceLink>
                </p>
                {source.note && (
                  <p className="whitespace-pre-wrap break-words text-xs text-muted-foreground">
                    {source.note}
                  </p>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="space-y-1">
        <Heading>Questions</Heading>
        <ul className="divide-y divide-border">
          {report.questions.map((q, i) => (
            <li key={`${i}-${q.question}`} className="space-y-1 py-3">
              <div className="flex items-start justify-between gap-3">
                <p className="min-w-0 text-sm">{q.question}</p>
                <span
                  className={cn(
                    "shrink-0 font-mono text-sm tabular-nums",
                    q.value === null && "font-sans text-muted-foreground",
                  )}
                >
                  {formatScore(q.value)}
                </span>
              </div>
              {q.evidence && (
                <p className="whitespace-pre-wrap break-words text-xs text-muted-foreground">
                  {q.evidence}
                </p>
              )}
            </li>
          ))}
        </ul>
      </section>

      {asks.length > 0 && (
        <section className="space-y-1">
          <Heading>Ask next</Heading>
          <ul className="list-disc space-y-1 pl-6 text-sm">
            {asks.map((text) => (
              <li key={text} className="break-words">
                {text}
              </li>
            ))}
          </ul>
        </section>
      )}

      <div className="space-y-1 border-t pt-3 text-xs text-muted-foreground">
        {report.notice && (
          <p className="whitespace-pre-wrap break-words">{report.notice}</p>
        )}
        <p>
          {report.version} · {report.state} · Generated{" "}
          {formatTime(report.created)} · Expires {formatTime(report.expires)}
        </p>
      </div>
    </div>
  )
}

/**
 * Reviewer-only evidence report. The parent decides whether to mount it
 * (popup flag on, operator role, submitted application); the service's 404/403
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
    // Unmounting aborts the query's signal, which cancels the request.
    queryFn: ({ signal }) =>
      fetchEvidence({
        applicationId,
        popupId,
        tenantId: effectiveTenantId ?? null,
        signal,
      }),
    retry: false,
    refetchOnWindowFocus: false,
    staleTime: 0,
    gcTime: 0,
    refetchOnMount: "always",
  })

  if (isError && error instanceof HiddenError) return null

  const report = data ?? null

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
          <Report report={report} />
        ) : (
          <p className="text-sm text-muted-foreground">No report yet.</p>
        )}
      </section>
    </>
  )
}
