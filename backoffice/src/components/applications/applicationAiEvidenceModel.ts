import type { ApplicationEvidencePublic } from "@/client"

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
  /** Facts from outside the application; the applicant's own answers are not listed. */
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

/** Consecutive questions with the same group share a header; order is as supplied. */
export function groupQuestions<T extends { group: string }>(
  questions: T[],
): { group: string; questions: T[] }[] {
  const groups: { group: string; questions: T[] }[] = []
  for (const question of questions) {
    const last = groups[groups.length - 1]
    if (last && last.group === question.group) last.questions.push(question)
    else groups.push({ group: question.group, questions: [question] })
  }
  return groups
}

export function formatGeneratedAt(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  })
}

/** Adapter for the EdgeOS report: ids resolve into `items`. */
export function fromEdgeosReport(
  report: ApplicationEvidencePublic,
  applicationId: string,
): EvidenceView {
  const items = new Map(
    report.items.map((item, i) => [item.id, { item, n: i + 1 }]),
  )

  const sourcesFor = (ids: string[]): BriefSource[] => {
    const seen = new Set<string>()
    const out: BriefSource[] = []
    for (const id of ids) {
      const found = items.get(id)
      if (!found?.item.source_url) continue
      const key = `${found.item.source_url}|${found.item.verified}`
      if (seen.has(key)) continue
      seen.add(key)
      out.push({
        label: found.item.source_title,
        url: safeHttpUrl(found.item.source_url),
        verified: found.item.verified,
      })
    }
    return out
  }

  const section = (
    key: BriefSection["key"],
    part: { text: string; evidence_ids: string[] } | null | undefined,
  ): BriefSection[] =>
    part
      ? [{ key, text: part.text, sources: sourcesFor(part.evidence_ids) }]
      : []

  const brief = report.brief
  const sections = brief
    ? [
        ...section("who", brief.who),
        ...section("plans", brief.plans),
        ...section("done", brief.done),
        ...section("missing", brief.missing),
      ]
    : [
        ...section(
          "who",
          report.organization && {
            text: report.organization.summary,
            evidence_ids: report.organization.evidence_ids,
          },
        ),
        ...section(
          "plans",
          report.plans && {
            text: report.plans.summary,
            evidence_ids: report.plans.evidence_ids,
          },
        ),
      ]

  return {
    sections,
    asks: report.follow_ups,
    overall: {
      score: report.overall.score,
      scored: report.overall.scored_count,
      total: report.overall.question_count,
      minScored: report.overall.min_scored,
    },
    groups: groupQuestions(
      report.questions.map((q) => ({
        group: q.group,
        key: q.key,
        question: q.question,
        score: q.score,
        rationale: q.rationale,
        evidence: q.evidence_ids.flatMap((id) => {
          const found = items.get(id)
          return found ? [found.n] : []
        }),
      })),
    ).map(({ group, questions }) => ({
      group,
      questions: questions.map(({ group: _group, ...q }) => q),
    })),
    evidence: report.items.map((item, i) => ({
      number: i + 1,
      domId: `ai-evidence-${applicationId}-${item.id}`,
      claim: item.claim,
      label: item.source_title,
      url: safeHttpUrl(item.source_url),
      excerpt: item.excerpt,
      verified: item.verified,
    })),
    meta: `Generated ${formatGeneratedAt(report.generated_at)} · Evidence: ${report.evidence_model} · Scoring: ${report.scoring_model} · Rubric ${report.rubric_version}`,
  }
}
