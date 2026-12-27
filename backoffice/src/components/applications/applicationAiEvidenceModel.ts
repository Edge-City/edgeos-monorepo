/** Report as served by `GET /api/ai/applications/:id/evidence` (`application-evidence-v1`). */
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
  brief?: Record<
    BriefSection["key"],
    {
      text: string
      evidence_ids: string[]
    } | null
  > | null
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
/**
 * What the panel draws, with every citation already resolved. Each report
 * shape gets one small adapter into this; the view knows nothing about ids.
 */
export interface BriefSource {
  label: string
  /** null when the source has no link, or the link is not http(s). */
  url: string | null
  verified: boolean
}

export interface BriefSection {
  key: "who" | "plans" | "done" | "missing"
  text: string
  sources: BriefSource[]
}

export interface DetailEvidence {
  number: number
  domId: string
  claim: string
  label: string
  url: string | null
  excerpt: string | null
  verified: boolean
}

export interface DetailQuestion {
  key: string
  question: string
  score: number | null
  rationale: string | null
  /** Numbers into `evidence`. */
  evidence: number[]
}

export interface EvidenceView {
  sections: BriefSection[]
  asks: string[]
  overall: {
    score: number | null
    scored: number
    total: number
    minScored: number
  }
  groups: { group: string; questions: DetailQuestion[] }[]
  evidence: DetailEvidence[]
  meta: string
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

const projectStatus = {
  verified: "Verified",
  reported: "Self-reported",
  unknown: "Unknown",
}

export function fromV1Report(
  report: EvidenceReport,
  applicationId: string,
): EvidenceView {
  const { project, brief, overall } = report
  const known = project.status !== "unknown"
  const projectSource = {
    label: `${project.name} · ${projectStatus[project.status]}`,
    url: known ? safeHttpUrl(project.url) : null,
    verified: project.status === "verified",
  }
  const sources = report.sources.map((source) => ({
    label: source.label || source.url,
    url: safeHttpUrl(source.url),
    // v1 has no verification flag for external sources.
    verified: false,
  }))
  const sections: BriefSection[] = []
  if (brief) {
    for (const key of ["who", "plans", "done", "missing"] as const) {
      const part = brief[key]
      if (!part) continue
      const citations = new Map<string, BriefSource>()
      for (const id of part.evidence_ids) {
        const source =
          id === "form"
            ? { label: "Application answers", url: null, verified: false }
            : id === "project"
              ? known && projectSource
              : sources[Number(id.slice(7)) - 1]
        if (source)
          citations.set(
            `${source.url ?? source.label}|${source.verified}`,
            source,
          )
      }
      sections.push({ key, text: part.text, sources: [...citations.values()] })
    }
  } else if (known) {
    // The legacy lead mixes background and intent. Keep it outside the headings.
    sections.push({
      key: "who",
      text: `${project.name}: ${project.description}`,
      sources: [projectSource],
    })
  }

  const evidence: DetailEvidence[] = []
  function add(source: BriefSource, claim: string, excerpt: string | null) {
    const number = evidence.length + 1
    evidence.push({
      ...source,
      number,
      domId: `ai-evidence-${applicationId}-${number}`,
      claim,
      excerpt,
    })
  }
  if (brief) {
    add(
      { label: "AI summary", url: null, verified: false },
      report.lead,
      report.read,
    )
  }
  add(
    {
      ...projectSource,
      label: known ? project.source : "Organization or project",
    },
    known
      ? `${projectSource.label}: ${project.description}`
      : projectSource.label,
    known ? project.quote : null,
  )
  sources.forEach((source, i) => {
    add(source, report.sources[i].note, null)
  })

  return {
    sections,
    asks: followUps(report),
    overall: {
      score: overall.score,
      scored: overall.scored_count,
      total: overall.question_count,
      minScored: overall.min_scored,
    },
    groups: [
      {
        group: `Questions · Generated ${formatTime(report.created)} · Expires ${formatTime(report.expires)}`,
        questions: report.questions.map((q) => ({
          key: q.question,
          question: q.question,
          score: q.value,
          rationale: q.evidence,
          evidence: [],
        })),
      },
    ],
    evidence,
    meta: `${report.version} · ${projectSource.label}`,
  }
}
