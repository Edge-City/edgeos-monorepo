"use client"

import { Check, Copy, Sparkles } from "lucide-react"
import { useId, useMemo, useState } from "react"
import { useTranslation } from "react-i18next"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog"
import { Textarea } from "@/components/ui/textarea"
import type { ApplicationFormSchema } from "@/types/form-schema"
import {
  type AiQuestion,
  aiQuestions,
  buildPrompt,
  formChanges,
  isBlank,
  type MergeConflict,
  parseAnswers,
  planMerge,
  type SkippedAnswer,
} from "../lib/ai-answers"

interface ApplyWithAiProps {
  gathering: string
  schema: ApplicationFormSchema
  values: Record<string, unknown>
  onChange: (name: string, value: unknown) => void
}

interface Review {
  incoming: Record<string, unknown>
  fill: string[]
  conflicts: MergeConflict[]
  skipped: SkippedAnswer[]
}

export function ApplyWithAi({
  gathering,
  schema,
  values,
  onChange,
}: ApplyWithAiProps) {
  const { t } = useTranslation()
  const id = useId()
  const questions = useMemo(() => aiQuestions(schema), [schema])
  const byTarget = useMemo(
    () => new Map(questions.map((q) => [q.target, q])),
    [questions],
  )
  const [open, setOpen] = useState(false)
  const [copied, setCopied] = useState(false)
  const [manualPrompt, setManualPrompt] = useState("")
  const [pasted, setPasted] = useState("")
  const [error, setError] = useState("")
  const [review, setReview] = useState<Review | null>(null)
  const [replace, setReplace] = useState<Set<string>>(new Set())
  // Outlives the dialog: it is read while filling in the rest by hand.
  const [skipped, setSkipped] = useState<SkippedAnswer[]>([])

  if (questions.length === 0) return null

  const reset = () => {
    setCopied(false)
    setManualPrompt("")
    setPasted("")
    setError("")
    setReview(null)
    setReplace(new Set())
  }

  const handleOpenChange = (next: boolean) => {
    setOpen(next)
    if (!next) reset()
  }

  const copyPrompt = async () => {
    const prompt = buildPrompt(t("apply_ai.prompt", { gathering }), questions)
    try {
      await navigator.clipboard.writeText(prompt)
      setCopied(true)
    } catch {
      setManualPrompt(prompt)
    }
  }

  const apply = (
    { incoming, skipped }: Pick<Review, "incoming" | "skipped">,
    targets: string[],
  ) => {
    for (const target of targets) {
      const question = byTarget.get(target) as AiQuestion
      for (const [name, value] of formChanges(question, incoming[target])) {
        onChange(name, value)
      }
    }
    if (targets.length) {
      toast.success(t("apply_ai.filled", { count: targets.length }))
    }
    setSkipped(skipped)
    handleOpenChange(false)
  }

  const fillForm = () => {
    const parsed = parseAnswers(pasted, questions, schema)
    if (!parsed) {
      setError(t("apply_ai.error_format"))
      return
    }
    const next = {
      incoming: parsed.values,
      skipped: parsed.skipped,
      ...planMerge(values, parsed.values),
    }
    if (next.conflicts.length) {
      setError("")
      setReview(next)
      return
    }
    if (!next.fill.length && !next.skipped.length) {
      toast(t("apply_ai.nothing_new"))
    }
    apply(next, next.fill)
  }

  const show = (value: unknown) =>
    Array.isArray(value) ? value.join(", ") : String(value)

  // A name drops off once the person has answered it themselves.
  const unanswered = skipped.filter(
    ({ target }) =>
      !target || isBlank(values[target]) || values[target] === false,
  )

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      {unanswered.length > 0 && (
        <output className="order-last block max-w-prose text-right text-sm text-heading-secondary break-words">
          {t("apply_ai.skipped", {
            fields: unanswered.map((s) => s.name).join(", "),
          })}
        </output>
      )}
      <DialogTrigger asChild>
        <Button type="button" variant="outline">
          <Sparkles />
          {t("apply_ai.button")}
        </Button>
      </DialogTrigger>
      <DialogContent className="max-h-[90dvh] w-[calc(100%-2rem)] overflow-y-auto rounded-lg">
        <DialogHeader>
          <DialogTitle>{t("apply_ai.button")}</DialogTitle>
          <DialogDescription>
            {review ? t("apply_ai.conflicts") : t("apply_ai.instructions")}
          </DialogDescription>
        </DialogHeader>
        {review ? (
          <>
            <ul className="space-y-3">
              {review.conflicts.map(({ target, current, incoming }) => (
                <li key={target} className="flex items-start gap-3">
                  <Checkbox
                    id={`${id}-${target}`}
                    className="mt-0.5"
                    checked={replace.has(target)}
                    onCheckedChange={(checked) => {
                      const next = new Set(replace)
                      if (checked === true) next.add(target)
                      else next.delete(target)
                      setReplace(next)
                    }}
                  />
                  <label
                    htmlFor={`${id}-${target}`}
                    className="min-w-0 space-y-1 text-sm break-words"
                  >
                    <span className="block font-medium">
                      {byTarget.get(target)?.field.label}
                    </span>
                    <span className="block text-muted-foreground line-through line-clamp-3">
                      {show(current)}
                    </span>
                    <span className="block whitespace-pre-wrap line-clamp-6">
                      {show(incoming)}
                    </span>
                  </label>
                </li>
              ))}
            </ul>
            <Button
              type="button"
              onClick={() => apply(review, [...review.fill, ...replace])}
            >
              {t("apply_ai.fill")}
            </Button>
          </>
        ) : (
          <div className="grid min-w-0 gap-4">
            <Button type="button" variant="outline" onClick={copyPrompt}>
              {copied ? <Check /> : <Copy />}
              {copied ? t("apply_ai.copied") : t("apply_ai.copy_prompt")}
            </Button>
            {manualPrompt && (
              <Textarea
                readOnly
                rows={6}
                aria-label={t("apply_ai.copy_prompt")}
                value={manualPrompt}
                onFocus={(e) => e.currentTarget.select()}
              />
            )}
            <Textarea
              rows={7}
              aria-label={t("apply_ai.paste_placeholder")}
              placeholder={t("apply_ai.paste_placeholder")}
              value={pasted}
              spellCheck={false}
              aria-invalid={!!error}
              onChange={(e) => {
                setPasted(e.target.value)
                setError("")
              }}
            />
            {error && (
              <p role="alert" className="text-sm text-red-500 break-words">
                {error}
              </p>
            )}
            <Button type="button" disabled={!pasted.trim()} onClick={fillForm}>
              {t("apply_ai.fill")}
            </Button>
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}
