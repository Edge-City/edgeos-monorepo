import type { ReactNode } from "react"
import { cn } from "@/lib/utils"

export interface ApplicationAnswer {
  key: string
  label: string
  value: string
  /** Replaces the text value (e.g. a signature image); always full width. */
  content?: ReactNode
}

// Answers up to this length (and without a line break) sit two to a row; any
// longer free text takes the full width so it reads as a paragraph.
const COMPACT_MAX_LENGTH = 48
const UNBREAKABLE_WORD_LENGTH = 24

export function isLongAnswer(value: string): boolean {
  return (
    value.length > COMPACT_MAX_LENGTH ||
    value.includes("\n") ||
    value.split(/\s+/).some((word) => word.length > UNBREAKABLE_WORD_LENGTH)
  )
}

export function ApplicationAnswers({
  answers,
  className,
}: {
  answers: ApplicationAnswer[]
  className?: string
}) {
  return (
    <dl className={cn("grid gap-x-6 gap-y-5 sm:grid-cols-2", className)}>
      {answers.map(({ key, label, value, content }) => (
        <div
          key={key}
          className={cn(
            "min-w-0",
            (content !== undefined || isLongAnswer(value)) && "sm:col-span-2",
          )}
        >
          <dt className="text-xs font-medium text-muted-foreground break-words">
            {label}
          </dt>
          <dd className="mt-1 text-sm leading-relaxed text-foreground whitespace-pre-line break-words">
            {content ?? value}
          </dd>
        </div>
      ))}
    </dl>
  )
}
