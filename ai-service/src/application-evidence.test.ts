import { createHmac } from "node:crypto"
import { Hono } from "hono"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { registerApplicationEvidence } from "./application-evidence.js"

const unique = (n: number) => `c14d6112-9120-43b1-aab3-70de9f31000${n}`
const id = unique(1),
  human_id = unique(2),
  popup_id = unique(3),
  tenant_id = unique(4)
const sample = {
  id,
  human_id,
  popup_id,
  tenant_id,
  human: { first_name: "Demo", last_name: null },
  submitted_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:01:02.123456Z",
  custom_fields: [
    ["days", [1, "七"]],
    ["goal", "I can teach sewing."],
    ["\u{10000}", false],
    ["\ue000", null],
  ],
}
// Golden digest from the v1 publisher's applicationRevision on the matching
// EdgeOS list row (custom_fields is a map on the list, pairs in the context).
const revision =
  "8eea8a4a2c45df3df372fafc9568df4b524a222ed1e5e92081e36b147f00f199"
const questions = Array.from({ length: 20 }, (_, index) => ({
  question: `Question ${index}`,
  value: index ? null : 7,
  evidence: index ? "" : "F1 sewing clinic",
}))
const original = {
  revision,
  checks: { relevance: null, examined: 0, review: null },
  version: "application-evidence-v1",
  project: {
    name: "Needle Works",
    status: "verified",
    description:
      "A neighborhood workshop where people repair clothing together.",
    quote:
      "The organization runs a neighborhood workshop for clothing repairs.",
    source: "Project home page",
    url: "https://example.org/workshop",
    question: "",
  },
  state: "Reviewed",
  lead: "Offers a sewing clinic.",
  read: "",
  ask: "What tools will you need?",
  notice: "",
  sources: [],
  questions,
  created: Date.now() - 1000,
  expires: Date.now() + 200000,
}
const overall = {
  score: null,
  scored_count: 1,
  question_count: 20,
  min_scored: 5,
}
const app = new Hono()
const base = "https://backend.invalid"
const origin = "https://evidence.example"
const key = "e".repeat(64)
registerApplicationEvidence(app, base)
const headers = {
  Authorization: "Bearer synthetic",
  "X-Tenant-Id": tenant_id,
}
const path = `/api/ai/applications/${id}/evidence?popup_id=${popup_id}`
const contextUrl = `${base}/api/v1/applications/${id}/evidence-context?popup_id=${popup_id}`
const get = (h: HeadersInit = headers) => app.request(path, { headers: h })
const publisher = vi.fn(async (_input: string, _init: RequestInit) =>
  Response.json(original),
)
const request = vi.fn(async (url: string, init: RequestInit) => {
  if (url === contextUrl) return Response.json(sample)
  return publisher(url, init)
})

beforeEach(() => {
  vi.stubEnv("APPLICATION_EVIDENCE_TENANT_ID", tenant_id)
  vi.stubEnv("APPLICATION_EVIDENCE_POPUP_ID", popup_id)
  vi.stubEnv("APPLICATION_EVIDENCE_ORIGIN", origin)
  vi.stubEnv("APPLICATION_EVIDENCE_SECRET", key)
  vi.stubGlobal("fetch", request)
})
afterEach(() => {
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

it("checks reviewer access before each read and binds the GET to the publisher's revision", async () => {
  const result = await get()
  expect(result.status).toBe(200)
  expect(result.headers.get("cache-control")).toBe("private, no-store")
  expect(await result.json()).toEqual({ ...original, overall })
  expect(request).toHaveBeenNthCalledWith(
    1,
    contextUrl,
    expect.objectContaining({
      redirect: "error",
      headers: { ...headers, Accept: "application/json" },
    }),
  )
  expect((await app.request(path, { method: "POST", headers })).status).toBe(
    404,
  )
  request.mockResolvedValueOnce(new Response(null, { status: 404 }))
  expect((await get()).status).toBe(404)
  expect(publisher).toHaveBeenCalledTimes(1)
  const [url, init] = publisher.mock.calls[0]
  expect(url).toBe("https://evidence.example/v1/application-evidence")
  expect(init?.method).toBe("GET")
  expect(init?.redirect).toBe("error")
  expect(init?.body).toBeUndefined()
  const h = new Headers(init?.headers)
  expect(h.get("Authorization")).toBeNull()
  expect(h.get("X-Evidence-Revision")).toBe(revision)
  const stamp = h.get("X-Evidence-Time")
  expect(Math.abs(Number(stamp) - Date.now())).toBeLessThan(300_000)
  expect(h.get("X-Evidence-Signature")).toBe(
    createHmac("sha256", key)
      .update(`GET\n/v1/application-evidence\n${stamp}\n${revision}`)
      .digest("hex"),
  )
  for (const omitted of [
    key,
    id,
    human_id,
    tenant_id,
    popup_id,
    sample.human.first_name,
    headers.Authorization,
  ])
    expect(JSON.stringify(init)).not.toContain(omitted)
})

it("does not supply a selected tenant if the user did not choose one", async () => {
  expect((await get({ Authorization: headers.Authorization })).status).toBe(200)
  expect(new Headers(request.mock.calls[0][1].headers).has("X-Tenant-Id")).toBe(
    false,
  )
})

it("rejects anonymous and mismatched requests without contacting either service", async () => {
  expect((await get({})).status).toBe(404)
  expect((await get({ ...headers, "X-Tenant-Id": unique(6) })).status).toBe(404)
  expect((await get({ ...headers, "X-Popup-Id": unique(6) })).status).toBe(404)
  expect(
    (await app.request(path.replace(popup_id, unique(6)), { headers })).status,
  ).toBe(404)
  expect((await app.request(path.split("?")[0], { headers })).status).toBe(404)
  expect(request).not.toHaveBeenCalled()
})

it.each([
  401, 403, 404, 500,
])("never calls the publisher after backend %i", async (status) => {
  request.mockResolvedValueOnce(new Response("private", { status }))
  const response = await get()
  expect(response.status).toBe(status === 500 ? 502 : 404)
  expect(response.headers.get("cache-control")).toBe("private, no-store")
  expect(await response.text()).not.toContain("private")
  expect(publisher).not.toHaveBeenCalled()
})

it("rejects mismatched or incomplete context before signing", async () => {
  for (const bad of [
    { id: unique(6) },
    { tenant_id: unique(6) },
    { popup_id: unique(6) },
    { human_id: undefined },
    { human: null },
    { custom_fields: {} },
  ]) {
    request.mockResolvedValueOnce(Response.json({ ...sample, ...bad }))
    expect((await get()).status).toBe(404)
  }
  expect(publisher).not.toHaveBeenCalled()
})

it("rejects reports from before a form change or reassignment", async () => {
  for (const edit of [{ custom_fields: [] }, { human_id: unique(6) }]) {
    request.mockResolvedValueOnce(Response.json({ ...sample, ...edit }))
    expect((await get()).status).toBe(502)
  }
})

it("accepts a publisher URL that expands past 1,100 characters when encoded", async () => {
  const url = new URL(`https://example.com/${"地".repeat(130)}`).href
  const project = { ...original.project, url }
  const sources = [{ label: project.source, url, note: "" }]
  publisher.mockResolvedValueOnce(
    Response.json({
      ...original,
      project,
      sources,
      checks: { ...original.checks, examined: 1 },
    }),
  )
  const response = await get()
  expect(response.status).toBe(200)
  expect(await response.json()).toMatchObject({ project, sources })
})

it("returns null for missing or expired reports but not for publisher errors", async () => {
  for (const miss of [
    new Response(null, { status: 404 }),
    Response.json({ ...original, expires: Date.now() }),
  ]) {
    publisher.mockResolvedValueOnce(miss)
    const response = await get()
    expect(response.status).toBe(200)
    expect(await response.json()).toBeNull()
  }
  for (const failure of [
    new Response(null, { status: 403 }),
    new Response("private", { status: 500 }),
    new Response(JSON.stringify(original)),
    new Response("{private", {
      headers: { "Content-Type": "application/json" },
    }),
    new Response(JSON.stringify(original).padEnd(64_001), {
      headers: { "Content-Type": "application/json" },
    }),
  ]) {
    publisher.mockResolvedValueOnce(failure)
    const response = await get()
    expect(response.status).toBe(502)
    expect(await response.text()).not.toContain("private")
  }
})

const withSources = {
  ...original,
  checks: { ...original.checks, examined: 2 },
  sources: ["one", "two"].map((label) => ({
    label,
    url: `https://example.org/${label}`,
    note: "",
  })),
}
const brief = {
  who: { text: "Runs Needle Works.", evidence_ids: ["project", "source:2"] },
  plans: { text: original.lead, evidence_ids: ["form"] },
  done: null,
  missing: { text: "No dates.", evidence_ids: [] },
}

it.each([
  null,
  brief,
])("passes through a nullable cited brief: %j", async (value) => {
  const body = { ...withSources, brief: value }
  publisher.mockResolvedValueOnce(Response.json(body))
  expect(await (await get()).json()).toEqual({ ...body, overall })
})

it.each([
  "other",
  "source:3",
  "project",
])("rejects unresolved citation %s", async (id) => {
  const project =
    id === "project"
      ? {
          name: "Needle Works",
          status: "unknown",
          description: "",
          source: "",
          url: "",
          quote: "",
          question: "Who runs it?",
        }
      : original.project
  publisher.mockResolvedValueOnce(
    Response.json({
      ...withSources,
      project,
      brief: { ...brief, who: { ...brief.who, evidence_ids: [id] } },
    }),
  )
  expect((await get()).status).toBe(502)
})

it("does not accept malformed, expired or misbound evidence", async () => {
  for (const bad of [
    { created: Date.now() + 60_000 },
    { expires: original.created + 604_800_001 },
    { expires: original.created },
    { revision: "0".repeat(64) },
    { questions: questions.slice(1) },
    { version: "ec-contribution-v1/worker-3" },
    { project: undefined },
    { project: { ...original.project, status: "unknown" } },
    { project: { ...original.project, status: "reported" } },
    { project: { ...original.project, quote: "" } },
    { project: { ...original.project, url: "http://example.org" } },
    { project: { ...original.project, url: "https://other@host.invalid/" } },
    { project: { ...original.project, url: "javascript:alert(1)" } },
    { project: { ...original.project, decision: "yes" } },
    { decision: "yes" },
    { overall: { score: 10 } },
    { checks: { ...original.checks, review: { kind: "opinion" } } },
    { checks: { ...original.checks, relevance: { origin: "A1" } } },
    { checks: { ...original.checks, examined: 1 } },
    { questions: [questions[1], ...questions.slice(1)] },
    { state: "Needs review" },
    { sources: [{ label: "open", url: "javascript:alert(1)", note: "" }] },
  ]) {
    publisher.mockResolvedValueOnce(Response.json({ ...original, ...bad }))
    expect((await get()).status).toBe(502)
  }
})

it("distinguishes missing project details from a self-reported description", async () => {
  for (const project of [
    {
      name: "Needle Works",
      status: "unknown",
      description: "",
      source: "",
      url: "",
      quote: "",
      question: "What does Needle Works do, and who uses it?",
    },
    {
      ...original.project,
      status: "reported",
      url: "",
      source: "Written goals",
    },
  ]) {
    publisher.mockResolvedValueOnce(Response.json({ ...original, project }))
    const r = await get()
    expect(r.status).toBe(200)
    expect(await r.json()).toEqual({ ...original, project, overall })
  }
})

it("rejects invalid or missing configuration", async () => {
  for (const field of ["TENANT_ID", "POPUP_ID", "ORIGIN", "SECRET"]) {
    vi.stubEnv(`APPLICATION_EVIDENCE_${field}`, "")
    expect((await get()).status).toBe(404)
    vi.unstubAllEnvs()
    vi.stubEnv("APPLICATION_EVIDENCE_TENANT_ID", tenant_id)
    vi.stubEnv("APPLICATION_EVIDENCE_POPUP_ID", popup_id)
    vi.stubEnv("APPLICATION_EVIDENCE_ORIGIN", origin)
    vi.stubEnv("APPLICATION_EVIDENCE_SECRET", key)
  }
  for (const origin of [
    "http://evidence.example",
    "http://127.0.0.1:18000",
    "https://user@evidence.example",
    "https://evidence.example/endpoint",
    "https://evidence.example?token",
    "https://127.0.0.1",
    "https://localhost",
    "https://example.org:1234",
  ]) {
    vi.stubEnv("APPLICATION_EVIDENCE_ORIGIN", origin)
    expect((await get()).status).toBe(404)
  }
  vi.stubEnv("APPLICATION_EVIDENCE_ORIGIN", "https://evidence.example")
  vi.stubEnv("APPLICATION_EVIDENCE_SECRET", "short")
  expect((await get()).status).toBe(404)
  expect(request).not.toHaveBeenCalled()
})

it("rejects malformed or unsupported scores", async () => {
  for (const value of [true, "7", -1, 10.1, 7.55, null]) {
    publisher.mockResolvedValueOnce(
      Response.json({
        ...original,
        questions: [{ ...questions[0], value }, ...questions.slice(1)],
      }),
    )
    expect((await get()).status).toBe(502)
  }
})

it.each([
  { values: [], score: null },
  { values: [10, 10, 10, 10], score: null },
  { values: [0, 0, 0, 0, 0], score: 0 },
  { values: [0, 7, 8, 9, 10], score: 6.8 },
  { values: [6.7, 6.7, 6.7, 6.7, 6.9], score: 6.7 },
  { values: [6.7, 6.7, 6.7, 6.8, 6.8, 6.8], score: 6.8 },
  { values: [0.1, 0.1, 0.1, 0.2, 0.2, 0.2], score: 0.2 },
])("computes $score with coverage for $values", async ({ values, score }) => {
  publisher.mockResolvedValueOnce(
    Response.json({
      ...original,
      questions: questions.map(({ question }, i) => ({
        question,
        value: values[i] ?? null,
        evidence: i < values.length ? "Application" : "",
      })),
    }),
  )
  const response = await get()
  expect(await response.json()).toMatchObject({
    overall: { ...overall, score, scored_count: values.length },
  })
})
