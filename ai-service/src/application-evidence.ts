import { createHash, createHmac } from "node:crypto"
import type { Hono } from "hono"
import { z } from "zod"

const uuid = z.string().uuid()
const application = z.strictObject({
  id: uuid,
  human_id: uuid,
  tenant_id: uuid,
  popup_id: uuid,
  submitted_at: z.string().min(1).nullable(),
  updated_at: z.string().min(1),
  human: z.strictObject({
    first_name: z.string().nullable(),
    last_name: z.string().nullable(),
  }),
  custom_fields: z.array(z.tuple([z.string(), z.unknown()])),
})
const source = z.strictObject({
  label: z.string().min(1).max(255),
  // The publisher bounds the raw URL before percent encoding. The report
  // byte cap bounds the resulting href, which can exceed 1,100 characters.
  url: z.url({ protocol: /^https$/ }).refine((value) => {
    const parsed = new URL(value)
    return (
      !parsed.username &&
      !parsed.password &&
      !parsed.port &&
      parsed.hostname.includes(".")
    )
  }),
  note: z.string().max(1200),
})
const version = "application-evidence-v1"
const project = z
  .strictObject({
    name: z.string().trim().min(1).max(96),
    status: z.enum(["verified", "reported", "unknown"]),
    description: z.string().trim().max(350),
    question: z.string().trim().max(240),
    source: z.string().trim().max(255),
    url: z.union([z.literal(""), source.shape.url]),
    quote: z.string().trim().max(350),
  })
  .refine((p) => {
    if (p.status === "unknown")
      return Boolean(
        p.question && !p.description && !p.url && !p.source && !p.quote,
      )
    return Boolean(
      !p.question &&
        p.description.length >= 24 &&
        p.quote.length >= 20 &&
        p.source &&
        (p.status === "verified" ? p.url : !p.url),
    )
  })
const question = z
  .strictObject({
    question: z.string().min(1).max(256),
    value: z
      .number()
      .min(0)
      .max(10)
      .refine((n) => Number.isInteger(n * 10))
      .nullable(),
    evidence: z.string().max(2400),
  })
  .refine((q) =>
    q.value === null ? !q.evidence : q.evidence.trim().length > 0,
  )
const briefPart = z.strictObject({
  text: z
    .string()
    .min(1)
    .max(2048)
    .refine((s) => !!s.trim()),
  evidence_ids: z.array(z.string()),
})
const citedPart = briefPart.refine((p) => p.evidence_ids.length > 0).nullable()
const brief = z.strictObject({
  who: citedPart,
  plans: citedPart,
  done: citedPart,
  missing: briefPart.nullable(),
})
const report = z
  .strictObject({
    version: z.literal(version),
    brief: brief.nullish(),
    project,
    checks: z.strictObject({
      relevance: z.null(),
      examined: z.number().int().min(0).max(3),
      review: z.null(),
    }),
    revision: z.string().regex(/^[0-9a-f]{64}$/),
    created: z.number().int(),
    expires: z.number().int(),
    state: z.enum(["Reviewed", "Check claims", "Needs review"]),
    lead: z.string().min(1).max(1200),
    read: z.string().max(1200),
    ask: z.string().max(650),
    notice: z.string().max(1600),
    sources: z.array(source).max(3),
    questions: z.array(question).length(20),
  })
  .refine(
    (r) =>
      r.checks.examined === r.sources.length &&
      new Set(r.questions.map((q) => q.question)).size === 20 &&
      (r.state !== "Needs review" ||
        r.questions.every((q) => q.value === null)),
  )
  .refine(
    (r) =>
      !r.brief ||
      Object.values(r.brief).every(
        (p) =>
          !p ||
          p.evidence_ids.every(
            (id) =>
              id === "form" ||
              (id === "project" && r.project.status !== "unknown") ||
              (/^source:[1-3]$/.test(id) &&
                Number(id.slice(7)) <= r.sources.length),
          ),
      ),
  )

function applicationRevision(a: z.infer<typeof application>) {
  // FastAPI supplies the same sorted [key, value] pairs as the publisher.
  return createHash("sha256")
    .update(
      JSON.stringify([
        version,
        a.tenant_id,
        a.popup_id,
        a.id,
        a.human_id,
        a.submitted_at,
        a.updated_at,
        a.human.first_name,
        a.human.last_name,
        a.custom_fields,
      ]),
    )
    .digest("hex")
}

function overall(questions: z.infer<typeof question>[]) {
  const minScored = 5
  let tenths = 0
  let scored = 0
  for (const { value } of questions) {
    if (value === null) continue
    // Each value has at most one decimal. Keep ties exact until rounding.
    tenths += value * 10
    scored++
  }
  return {
    score: scored < minScored ? null : Math.round(tenths / scored) / 10,
    scored_count: scored,
    question_count: questions.length,
    min_scored: minScored,
  }
}

const bridgePath = "/v1/application-evidence"
type Source = {
  origin: string
  secret: string
  tenantId: string
  popupId: string
}

function configured(): Source | undefined {
  const {
    APPLICATION_EVIDENCE_ORIGIN: origin,
    APPLICATION_EVIDENCE_SECRET: secret,
    APPLICATION_EVIDENCE_TENANT_ID: tenantId,
    APPLICATION_EVIDENCE_POPUP_ID: popupId,
  } = process.env
  if (
    !tenantId ||
    !uuid.safeParse(tenantId).success ||
    !popupId ||
    !uuid.safeParse(popupId).success ||
    !origin ||
    !URL.canParse(origin) ||
    !secret ||
    !/^[a-f0-9]{64}$/.test(secret)
  )
    return
  const parsed = new URL(origin)
  if (parsed.origin !== origin) return
  const local =
    process.env.NODE_ENV === "development" &&
    parsed.protocol === "http:" &&
    parsed.hostname === "127.0.0.1"
  if (
    !local &&
    (parsed.protocol !== "https:" ||
      parsed.port ||
      !parsed.hostname.includes(".") ||
      !/[a-z]$/i.test(parsed.hostname))
  )
    return
  return { origin, secret, tenantId, popupId }
}

async function readEvidence(src: Source, key: string) {
  const stamp = String(Date.now())
  const mac = createHmac("sha256", src.secret)
    .update(["GET", bridgePath, stamp, key].join("\n"))
    .digest("hex")
  const result = await fetch(src.origin + bridgePath, {
    method: "GET",
    redirect: "error",
    signal: AbortSignal.timeout(5000),
    headers: {
      "X-Evidence-Revision": key,
      "X-Evidence-Time": stamp,
      "X-Evidence-Signature": mac,
      Accept: "application/json",
    },
  })
  if (result.status === 404) {
    await result.body?.cancel()
    return null
  }
  if (
    result.status !== 200 ||
    !result.body ||
    result.headers.get("content-type")?.split(";")[0] !== "application/json"
  ) {
    await result.body?.cancel()
    return
  }
  const reader = result.body.getReader()
  const decoder = new TextDecoder("utf-8", { fatal: true })
  let raw = ""
  let size = 0
  try {
    for (;;) {
      const { value, done } = await reader.read()
      if (done) break
      size += value.byteLength
      if (size > 64_000) return
      raw += decoder.decode(value, { stream: true })
    }
  } finally {
    await reader.cancel()
  }
  const data = report.safeParse(JSON.parse(raw + decoder.decode())).data
  const now = Date.now()
  if (
    !data ||
    data.revision !== key ||
    data.created > now + 30_000 ||
    data.expires <= data.created ||
    data.expires - data.created > 7 * 24 * 60 * 60 * 1000
  )
    return
  if (data.expires <= now) return null
  return { ...data, overall: overall(data.questions) }
}

export function registerApplicationEvidence(app: Hono, backend: string) {
  app.get("/api/ai/applications/:id/evidence", async (c) => {
    c.header("Cache-Control", "private, no-store")
    c.header("Vary", "Authorization, X-Tenant-Id, X-Popup-Id")
    const denied = () =>
      c.json({ detail: "Application evidence not found" }, 404)
    const unavailable = () =>
      c.json({ detail: "Application evidence unavailable" }, 502)
    const src = configured()
    const id = c.req.param("id")
    const authorization = c.req.header("Authorization")
    const tenantId = c.req.header("X-Tenant-Id")
    const popupHeader = c.req.header("X-Popup-Id")
    if (
      !src ||
      !authorization ||
      !uuid.safeParse(id).success ||
      c.req.query("popup_id") !== src.popupId ||
      (popupHeader !== undefined && popupHeader !== src.popupId) ||
      (tenantId !== undefined && tenantId !== src.tenantId)
    )
      return denied()

    try {
      const fresh = await fetch(
        `${backend}/api/v1/applications/${id}/evidence-context?popup_id=${src.popupId}`,
        {
          headers: {
            Authorization: authorization,
            ...(tenantId ? { "X-Tenant-Id": tenantId } : {}),
            Accept: "application/json",
          },
          signal: AbortSignal.timeout(10_000),
          redirect: "error",
        },
      )
      if (!fresh.ok) {
        await fresh.body?.cancel()
        return fresh.status >= 500 ? unavailable() : denied()
      }
      const context = application.safeParse(await fresh.json()).data
      if (
        !context ||
        context.id !== id ||
        context.tenant_id !== src.tenantId ||
        context.popup_id !== src.popupId
      )
        return denied()
      const result = await readEvidence(src, applicationRevision(context))
      return result === undefined ? unavailable() : c.json(result)
    } catch (error) {
      // Fetch, decoding and JSON failures must not expose private response bodies.
      if (
        error instanceof TypeError ||
        error instanceof SyntaxError ||
        error instanceof DOMException
      )
        return unavailable()
      throw error
    }
  })
}
