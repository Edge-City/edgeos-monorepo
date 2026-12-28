/** "Apply with your AI": the person copies a prompt built from this form's
 * questions into their own assistant and pastes the reply back. Everything
 * here treats that reply as untrusted data. */
import { COUNTRIES } from "@edgeos/shared-form-ui"
import type {
  ApplicationFormSchema,
  FormFieldSchema,
  MultiSelectDetailedConfig,
} from "@/types/form-schema"

export interface AiQuestion {
  /** Name used in the prompt and in the reply. */
  key: string
  /** Name of the value in the form state. */
  target: string
  field: FormFieldSchema
  section?: string
  choices?: string[]
  /** The form lets the person type their own answer besides the choices. */
  ownWords?: boolean
}

export interface AnswerProblem {
  name: string
  reason: "unknown" | "choice" | "invalid"
}

export type ParsedAnswers =
  | { ok: true; values: Record<string, unknown> }
  | { ok: false; problems: AnswerProblem[] }

const MAX_LENGTH = 8000

const TEXT_TYPES = new Set(["text", "textarea", "email", "url", "phone"])
const SINGLE_CHOICE_TYPES = new Set([
  "select",
  "select_cards",
  "radio",
  "country_select",
])
const MULTI_CHOICE_TYPES = new Set(["multiselect", "multiselect_detailed"])
const PLAIN_TYPES = new Set(["number", "boolean", "date"])

// Consent, signature and payment stay with the person. Wording is matched in
// the portal's four languages because the schema arrives translated.
const NEVER_KEY =
  /consent|terms|waiver|signature|agree|payment|password|^info_not_shared$|^email$/i
const NEVER_WORDING =
  /signature|waiver|\bi (agree|accept|consent)\b|terms (and|&) conditions|code of conduct|credit card|card number|\biban\b|\bcvv\b|\bfirma\b|términos y condiciones|\bacepto\b|签名|签署|条款|undirskrift|ég samþykki/i
// Broader, for checkboxes and choices, where "I agree" takes many shapes.
const CONSENT_WORDING =
  /consent|\bagree|\baccept|\bterms\b|acknowledg|certif|attest|permission|opt.?in|privacy|liabilit|release|polic(y|ies)|\bconfirm|subscri|newsletter|acept|consient|consentimiento|de acuerdo|términos|condiciones|privacidad|autoriz|同意|条款|隐私|订阅|samþykk|skilmál|persónuvern/i

function choicesFor(field: FormFieldSchema): string[] | undefined {
  if (field.options?.length) return field.options
  if (field.type === "country_select") return COUNTRIES.map((c) => c.name)
  return undefined
}

export function aiQuestions(schema: ApplicationFormSchema): AiQuestion[] {
  const sections = new Map((schema.sections ?? []).map((s) => [s.id, s]))
  const questions: AiQuestion[] = []

  const add = (key: string, target: string, field: FormFieldSchema) => {
    const isChoice =
      SINGLE_CHOICE_TYPES.has(field.type) || MULTI_CHOICE_TYPES.has(field.type)
    // Uploads, signatures and rich text (the terms checkbox) are not here.
    if (
      !isChoice &&
      !TEXT_TYPES.has(field.type) &&
      !PLAIN_TYPES.has(field.type)
    )
      return
    const section = field.section_id
      ? sections.get(field.section_id)
      : undefined
    if (section && section.kind !== "standard") return
    const wording = `${field.label} ${field.help_text ?? ""}`
    if (NEVER_KEY.test(target) || NEVER_WORDING.test(wording)) return
    if (field.type === "boolean" || isChoice) {
      // A checkbox the form insists on is an agreement, whatever it says.
      if (field.type === "boolean" && field.required) return
      if (CONSENT_WORDING.test(`${key} ${wording} ${section?.label ?? ""}`))
        return
    }
    let choices = isChoice ? choicesFor(field) : undefined
    if (isChoice && !choices) return
    const ownWords = target === "gender" && choices?.includes("Specify")
    if (ownWords) choices = choices?.filter((c) => c !== "Specify")
    questions.push({
      key,
      target,
      field,
      section: section?.label,
      choices,
      ownWords,
    })
  }

  for (const [name, field] of Object.entries(schema.base_fields)) {
    add(name, name, field)
  }
  for (const [name, field] of Object.entries(schema.custom_fields)) {
    const key = Object.hasOwn(schema.base_fields, name)
      ? `custom_${name}`
      : name
    add(key, `custom_${name}`, field)
  }
  return questions
}

function selectionLimits(field: FormFieldSchema) {
  const config = field.config as MultiSelectDetailedConfig | undefined
  return {
    min: config?.min_selections || undefined,
    max: config?.max_selections || undefined,
  }
}

function maxLength(field: FormFieldSchema) {
  const limit = field.config?.max_length
  return typeof limit === "number" && limit > 0 ? limit : MAX_LENGTH
}

function describe(question: AiQuestion) {
  const { key, field, section, choices, ownWords } = question
  const multiple = MULTI_CHOICE_TYPES.has(field.type)
  return {
    key,
    section,
    question: field.label,
    help: field.help_text || undefined,
    required: field.required,
    type: field.type,
    // The assistant knows the country list; no need to spell it out.
    choices: field.type === "country_select" ? undefined : choices,
    own_words_allowed: ownWords || undefined,
    ...(multiple ? selectionLimits(field) : {}),
    ...(TEXT_TYPES.has(field.type) && field.config?.max_length
      ? { max_length: maxLength(field) }
      : {}),
    min_date: field.min_date || undefined,
    max_date: field.max_date || undefined,
  }
}

export function buildPrompt(intro: string, questions: AiQuestion[]) {
  // The example is deliberately not valid JSON, so pasting the prompt back by
  // mistake fills nothing.
  return `${intro}

\`\`\`json
{"answers": {"<key>": <value>, ...}}
\`\`\`

Use each "key" exactly. Values are strings, except: boolean = true or false; multiselect and multiselect_detailed = an array of choices; number = a number. Copy choices exactly. Dates are YYYY-MM-DD. country_select = the country's English name. phone = international format starting with +. url = a full https:// address. Leave out questions you have no answer for.

${questions.map((q) => JSON.stringify(describe(q))).join("\n")}`
}

function parseWrapper(text: string): Record<string, unknown> | null {
  try {
    const parsed: unknown = JSON.parse(text)
    if (!isObject(parsed) || !isObject(parsed.answers)) return null
    return parsed.answers
  } catch {
    return null
  }
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}

/** Find the answers in a reply that may have chat around them. */
function findAnswers(text: string): Record<string, unknown> | null {
  // Last block first: a corrected reply comes after the one it corrects.
  const fenced = [...text.matchAll(/```[a-z]*\s*\n?([\s\S]*?)```/gi)]
    .map((match) => match[1])
    .reverse()
  const bare: string[] = []
  const starts = [...text.matchAll(/\{\s*"answers"/g)]
  const start = starts.at(-1)?.index
  if (start !== undefined) {
    bare.push(text.slice(start, text.lastIndexOf("}") + 1))
  }
  for (const candidate of [...fenced, ...bare]) {
    const answers = parseWrapper(candidate.trim())
    if (answers) return answers
  }
  return null
}

const UNSAFE_CHARS =
  // biome-ignore lint/suspicious/noControlCharactersInRegex: rejecting them
  /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f\u202a-\u202e\u2066-\u2069]/

function matchChoice(choices: string[], value: unknown): string | null {
  if (typeof value !== "string") return null
  if (choices.includes(value)) return value
  const wanted = value.trim().toLowerCase()
  const matches = choices.filter((c) => c.trim().toLowerCase() === wanted)
  return matches.length === 1 ? matches[0] : null
}

function isDate(value: string) {
  return (
    /^\d{4}-\d{2}-\d{2}$/.test(value) &&
    !Number.isNaN(Date.parse(value)) &&
    new Date(value).toISOString().startsWith(value)
  )
}

/** The value the form state should hold, or why it cannot. */
function readAnswer(
  question: AiQuestion,
  raw: unknown,
): { value: unknown } | { reason: "choice" | "invalid" } {
  const { field, choices, target, ownWords } = question
  const invalid = { reason: "invalid" } as const

  if (MULTI_CHOICE_TYPES.has(field.type)) {
    const items = Array.isArray(raw) ? raw : [raw]
    const picked = items.map((item) => matchChoice(choices ?? [], item))
    if (picked.some((item) => item === null)) return { reason: "choice" }
    const value = [...new Set(picked as string[])]
    const { min, max } = selectionLimits(field)
    if ((min && value.length < min) || (max && value.length > max))
      return invalid
    return { value }
  }

  if (field.type === "boolean") {
    if (raw === true || raw === "true") return { value: true }
    if (raw === false || raw === "false") return { value: false }
    return invalid
  }

  if (typeof raw !== "string" && typeof raw !== "number") return invalid
  let text = String(raw).replace(/\r\n?/g, "\n").trim()
  if (UNSAFE_CHARS.test(text) || text.length > maxLength(field)) return invalid
  if (field.type !== "textarea") text = text.replace(/\s*\n\s*/g, " ")

  if (SINGLE_CHOICE_TYPES.has(field.type)) {
    const choice = matchChoice(choices ?? [], text)
    if (choice !== null) return { value: choice }
    return ownWords && text !== "Specify"
      ? { value: text }
      : { reason: "choice" }
  }

  switch (field.type) {
    case "number":
      return /^-?(\d+(\.\d*)?|\.\d+)$/.test(text) ? { value: text } : invalid
    case "date":
      return isDate(text) &&
        !(field.min_date && text < field.min_date) &&
        !(field.max_date && text > field.max_date)
        ? { value: text }
        : invalid
    case "email":
      return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(text) ? { value: text } : invalid
    case "url":
      return /^https?:\/\/\S+$/i.test(text) && URL.canParse(text)
        ? { value: text }
        : invalid
    case "phone": {
      const phone = text.replace(/[\s().-]/g, "")
      return /^\+\d{6,15}$/.test(phone) ? { value: phone } : invalid
    }
    default:
      // The Telegram input already shows the @.
      return { value: target === "telegram" ? text.replace(/^@/, "") : text }
  }
}

function isBlank(value: unknown) {
  return (
    value === null ||
    value === undefined ||
    (typeof value === "string" && !value.trim()) ||
    (Array.isArray(value) && value.length === 0)
  )
}

/** All or nothing: one bad answer and the form is left as it was. Returns null
 * when the text holds no answers at all. */
export function parseAnswers(
  text: string,
  questions: AiQuestion[],
): ParsedAnswers | null {
  const answers = findAnswers(text)
  if (!answers) return null
  const byKey = new Map(questions.map((q) => [q.key, q]))
  const values: Record<string, unknown> = {}
  const problems: AnswerProblem[] = []

  for (const [key, raw] of Object.entries(answers)) {
    const question = byKey.get(key)
    if (!question) {
      problems.push({ name: key.slice(0, 60), reason: "unknown" })
      continue
    }
    if (isBlank(raw)) continue
    const read = readAnswer(question, raw)
    if ("reason" in read) {
      problems.push({ name: question.field.label, reason: read.reason })
    } else if (!isBlank(read.value)) {
      values[question.target] = read.value
    }
  }

  if (problems.length) return { ok: false, problems }
  return Object.keys(values).length ? { ok: true, values } : null
}

/** What the person currently sees as their answer. */
function currentAnswer(current: Record<string, unknown>, target: string) {
  if (target === "gender" && current.gender === "Specify") {
    return current.gender_specify || "Specify"
  }
  return current[target]
}

export interface MergeConflict {
  target: string
  current: unknown
  incoming: unknown
}

/** Split incoming answers into empty fields, safe to fill, and fields the
 * person already answered differently, which only they may replace. */
export function planMerge(
  current: Record<string, unknown>,
  incoming: Record<string, unknown>,
) {
  const fill: string[] = []
  const conflicts: MergeConflict[] = []
  for (const [target, value] of Object.entries(incoming)) {
    const existing = currentAnswer(current, target)
    // An unticked box is indistinguishable from one never touched.
    if (isBlank(existing) || existing === false) {
      if (existing !== value) fill.push(target)
    } else if (JSON.stringify(existing) !== JSON.stringify(value)) {
      conflicts.push({ target, current: existing, incoming: value })
    }
  }
  return { fill, conflicts }
}

/** The form-state changes for one answer. */
export function formChanges(
  question: AiQuestion,
  value: unknown,
): [string, unknown][] {
  if (question.target !== "gender") return [[question.target, value]]
  const listed = question.choices?.includes(value as string)
  return !listed && question.ownWords
    ? [
        ["gender", "Specify"],
        ["gender_specify", value],
      ]
    : [
        ["gender", value],
        ["gender_specify", ""],
      ]
}
