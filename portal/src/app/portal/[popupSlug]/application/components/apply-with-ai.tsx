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
  type MergeConflict,
  parseAnswers,
  planMerge,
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

  const apply = (incoming: Record<string, unknown>, targets: string[]) => {
    for (const target of targets) {
      const question = byTarget.get(target) as AiQuestion
      for (const [name, value] of formChanges(question, incoming[target])) {
        onChange(name, value)
      }
    }
    if (targets.length) {
      toast.success(t("apply_ai.filled", { count: targets.length }))
    }
    handleOpenChange(false)
  }

  const fillForm = () => {
    const parsed = parseAnswers(pasted, questions)
    if (!parsed) {
      setError(t("apply_ai.error_format"))
      return
    }
    if (!parsed.ok) {
      const problems = parsed.problems
        .slice(0, 5)
        .map(({ name, reason }) => t(`apply_ai.problem_${reason}`, { name }))
        .join("; ")
      setError(t("apply_ai.error_answers", { problems }))
      return
    }
    const plan = planMerge(values, parsed.values)
    if (plan.conflicts.length) {
      setError("")
      setReview({ incoming: parsed.values, ...plan })
      return
    }
    if (plan.fill.length === 0) toast(t("apply_ai.nothing_new"))
    apply(parsed.values, plan.fill)
  }

  const show = (value: unknown) => {
    if (Array.isArray(value)) return value.join(", ")
    if (typeof value === "boolean")
      return value ? t("common.yes") : t("common.no")
    return String(value)
  }

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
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
              onClick={() =>
                apply(review.incoming, [...review.fill, ...replace])
              }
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
