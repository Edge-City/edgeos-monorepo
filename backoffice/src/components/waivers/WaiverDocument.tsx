import type { WaiverVersionPublic } from "@/client"

/** Read-only rendering of a published waiver version. */
export function WaiverDocument({ version }: { version: WaiverVersionPublic }) {
  const { content } = version
  return (
    <article className="space-y-5 text-base leading-relaxed">
      <header className="space-y-2">
        <h2 className="text-2xl font-semibold tracking-tight">
          {content.title}
        </h2>
        {content.pending_counsel_review && (
          <p className="inline-block rounded-md bg-warning-soft px-2 py-1 text-sm font-medium text-warning">
            Pending counsel review
          </p>
        )}
      </header>
      <p className="whitespace-pre-wrap">{content.intro}</p>
      {content.clauses.map((clause) => (
        <section key={clause.id} className="space-y-1">
          <h3 className="font-semibold">{clause.heading}</h3>
          <p className="whitespace-pre-wrap">{clause.body}</p>
        </section>
      ))}
      <p className="whitespace-pre-wrap">{content.closing}</p>
    </article>
  )
}
