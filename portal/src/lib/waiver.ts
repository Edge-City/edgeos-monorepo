import type {
  WaiverMark,
  WaiverPortalAttendee,
  WaiverPortalParticipantInput,
  WaiverPortalSign,
  WaiverPortalStatus,
  WaiverStatus,
  WaiverVersionPublic,
} from "@/client"
import { ApiError, OpenAPI } from "@/client"

/** Required attendees who must still sign (missing, or signed an older version). */
export function outstandingWaiverAttendees(
  attendees: WaiverPortalAttendee[] | undefined,
): WaiverPortalAttendee[] {
  return (attendees ?? []).filter(
    (item) =>
      item.required &&
      (item.status === "missing" || item.status === "outdated"),
  )
}

/** A required waiver is covered only by a verified current or approved earlier signature. */
export function summarizeWaiverCoverage(statuses: Iterable<WaiverStatus>) {
  let hasRequired = false
  let outstanding = 0
  let needsStaffReview = false
  for (const status of statuses) {
    hasRequired = true
    if (status === "missing" || status === "outdated") {
      outstanding++
    } else if (status !== "signed" && status !== "legacy") {
      needsStaffReview = true
    }
  }
  return { hasRequired, outstanding, needsStaffReview }
}

export function waiverCompletion(status: WaiverPortalStatus) {
  const online = summarizeWaiverCoverage(
    status.attendees.filter((item) => item.required).map((item) => item.status),
  )
  let { hasRequired, needsStaffReview } = online
  const { outstanding } = online
  let signingInPerson = false
  for (const attendee of status.in_person_attendees ?? []) {
    hasRequired = true
    if (attendee.reason === "staff_review") needsStaffReview = true
    else signingInPerson = true
  }
  return {
    hasRequired,
    outstanding,
    needsStaffReview,
    signingInPerson,
    allCovered:
      hasRequired && !outstanding && !needsStaffReview && !signingInPerson,
  }
}

/** The server could not verify this person's earlier signature seal. */
export function isUnverifiable(status: string): boolean {
  return status === "unverifiable"
}

/**
 * People the signing form offers: only those who still need to sign
 * (`missing`, `outdated`). Legacy, signed and unverifiable people are never
 * selectable; an unrecognised status is not offered either.
 */
export function signableWaiverAttendees(
  attendees: WaiverPortalAttendee[] | undefined,
): WaiverPortalAttendee[] {
  return (attendees ?? []).filter(
    (item) => item.status === "missing" || item.status === "outdated",
  )
}

export interface WaiverParticipantForm {
  legalName: string
  dateOfBirth: string
  photoConsent: boolean | null
  childSignature: WaiverMark | null
}

export interface WaiverFormState {
  selected: Record<string, boolean>
  signerName: string
  signerDob: string
  guardianName: string | null
  guardianPhone: string
  guardianAttestation: boolean
  participants: Record<string, WaiverParticipantForm>
  acknowledgments: Record<string, boolean>
  esignConsent: boolean
  signature: WaiverMark | null
}

/** `true` = client-side "required"; a string is the server's field message. */
export type WaiverFormErrors = Record<string, true | string>

export function validateWaiverForm(
  form: WaiverFormState,
  attendees: WaiverPortalAttendee[],
  version: WaiverVersionPublic,
): WaiverFormErrors {
  const errors: WaiverFormErrors = {}
  const chosen = attendees.filter((item) => form.selected[item.attendee_id])
  const settings = version.content.settings
  if (chosen.length === 0) errors.selected = true
  if (!form.signerName.trim()) errors.signerName = true
  const hasMinors = chosen.some((item) => item.role === "minor")
  for (const item of chosen) {
    const entry = form.participants[item.attendee_id]
    if (item.role === "self") {
      if (!item.dob_known && !form.signerDob) errors.signerDob = true
    } else {
      if (!entry?.legalName.trim()) errors[`${item.attendee_id}:name`] = true
      if (!item.dob_known && !entry?.dateOfBirth) {
        errors[`${item.attendee_id}:dob`] = true
      }
      if (settings.require_child_signature && !entry?.childSignature) {
        errors[`${item.attendee_id}:signature`] = true
      }
    }
    if (settings.photo_consent_enabled && entry?.photoConsent == null) {
      errors[`${item.attendee_id}:photo`] = true
    }
  }
  if (hasMinors) {
    if (!(form.guardianName ?? form.signerName).trim()) {
      errors.guardianName = true
    }
    if (!form.guardianPhone.trim()) errors.guardianPhone = true
    if (!form.guardianAttestation) errors.guardianAttestation = true
  }
  for (const item of version.content.required_acknowledgments ?? []) {
    if (!form.acknowledgments[item.id]) errors[`ack:${item.id}`] = true
  }
  if (!form.esignConsent) errors.esignConsent = true
  if (!form.signature) errors.signature = true
  return errors
}

/** Build the API body for the exact version the person was shown. */
export function buildWaiverSignRequest(
  form: WaiverFormState,
  attendees: WaiverPortalAttendee[],
  version: WaiverVersionPublic,
): WaiverPortalSign {
  const chosen = attendees.filter((item) => form.selected[item.attendee_id])
  const settings = version.content.settings
  const hasMinors = chosen.some((item) => item.role === "minor")
  const participants: WaiverPortalParticipantInput[] = chosen.map((item) => {
    const entry = form.participants[item.attendee_id]
    const isSelf = item.role === "self"
    const participant: WaiverPortalParticipantInput = {
      attendee_id: item.attendee_id,
      legal_name: (isSelf ? form.signerName : entry.legalName).trim(),
    }
    if (!item.dob_known) {
      participant.date_of_birth = isSelf ? form.signerDob : entry.dateOfBirth
    }
    if (settings.photo_consent_enabled) {
      participant.photo_consent = entry?.photoConsent ?? null
    }
    if (!isSelf && settings.require_child_signature && entry.childSignature) {
      participant.child_signature = entry.childSignature
    }
    return participant
  })
  return {
    version_id: version.id,
    content_sha256: version.content_sha256,
    signer_legal_name: form.signerName.trim(),
    guardian_name: hasMinors
      ? (form.guardianName ?? form.signerName).trim()
      : null,
    guardian_phone: hasMinors ? form.guardianPhone.trim() : null,
    guardian_attestation: hasMinors,
    esign_consent: form.esignConsent,
    signature: form.signature as WaiverMark,
    acknowledgments: Object.fromEntries(
      (version.content.required_acknowledgments ?? []).map((item) => [
        item.id,
        form.acknowledgments[item.id] === true,
      ]),
    ),
    participants,
  }
}

export type WaiverSignFailure =
  | { kind: "stale" }
  | { kind: "already_signed" }
  | { kind: "unverifiable" }
  | { kind: "rate_limited" }
  | { kind: "fields"; fields: WaiverFormErrors; message: string | null }
  | { kind: "message"; message: string }
  | { kind: "unknown" }

/** Machine-readable `detail.code` of a conflict response; never message text. */
function conflictCode(error: ApiError): string | null {
  const body: unknown = error.body
  if (!body || typeof body !== "object" || !("detail" in body)) return null
  const detail = body.detail
  if (!detail || typeof detail !== "object" || !("code" in detail)) return null
  return typeof detail.code === "string" ? detail.code : null
}

const TOP_LEVEL_FIELDS: Record<string, string> = {
  signer_legal_name: "signerName",
  guardian_name: "guardianName",
  guardian_phone: "guardianPhone",
  guardian_attestation: "guardianAttestation",
  esign_consent: "esignConsent",
  signature: "signature",
}

/**
 * Map a failed sign request onto form inputs. Validation responses carry only
 * `loc`, `type` and `msg` (never the submitted value), so inputs are located by
 * `loc` alone; the participants index follows the order the request was built.
 */
export function classifyWaiverSignError(
  error: unknown,
  chosen: WaiverPortalAttendee[],
): WaiverSignFailure {
  if (!(error instanceof ApiError)) return { kind: "unknown" }
  if (error.status === 409 || error.status === 423) {
    const code = conflictCode(error)
    if (code === "already_signed") return { kind: "already_signed" }
    if (code === "evidence_unverifiable") return { kind: "unverifiable" }
    if (error.status === 409) return { kind: "stale" }
  }
  if (error.status === 429) return { kind: "rate_limited" }
  if (error.status >= 500) return { kind: "unknown" }
  const body = error.body as { detail?: unknown } | null
  const detail = body?.detail
  if (typeof detail === "string") return { kind: "message", message: detail }
  if (!Array.isArray(detail)) return { kind: "unknown" }

  const fields: WaiverFormErrors = {}
  let message: string | null = null
  for (const issue of detail) {
    if (!issue || typeof issue !== "object") continue
    const { loc, msg } = issue as { loc?: unknown; msg?: unknown }
    const text = typeof msg === "string" ? msg : null
    const path = Array.isArray(loc) ? loc.slice(1) : []
    const [head, index, leaf] = path
    let key: string | null = null
    if (typeof head === "string" && head in TOP_LEVEL_FIELDS) {
      key = TOP_LEVEL_FIELDS[head]
    } else if (head === "participants" && typeof index === "number") {
      const item = chosen[index]
      if (item) {
        const self = item.role === "self"
        if (leaf === "legal_name") {
          key = self ? "signerName" : `${item.attendee_id}:name`
        } else if (leaf === "date_of_birth") {
          key = self ? "signerDob" : `${item.attendee_id}:dob`
        } else if (leaf === "photo_consent") {
          key = `${item.attendee_id}:photo`
        } else if (leaf === "child_signature") {
          key = `${item.attendee_id}:signature`
        }
      }
    }
    if (key) fields[key] = text ?? true
    else message = message ?? text
  }
  return Object.keys(fields).length > 0 || message
    ? { kind: "fields", fields, message }
    : { kind: "unknown" }
}

/** Download an authenticated waiver PDF (the generated client cannot stream binary). */
export async function downloadWaiverPdf(signatureId: string): Promise<void> {
  const token =
    typeof OpenAPI.TOKEN === "function"
      ? await OpenAPI.TOKEN({ method: "GET", url: "" })
      : OpenAPI.TOKEN
  const headers: Record<string, string> = { Accept: "application/pdf" }
  if (token) headers.Authorization = `Bearer ${token}`
  const tenantId = localStorage.getItem("portal_tenant_id")
  if (tenantId) headers["X-Tenant-Id"] = tenantId
  const response = await fetch(
    `${OpenAPI.BASE}/api/v1/waivers/my/signatures/${signatureId}/pdf`,
    { headers },
  )
  if (!response.ok) throw new Error(`HTTP ${response.status}`)
  const blobUrl = URL.createObjectURL(await response.blob())
  const link = document.createElement("a")
  link.href = blobUrl
  link.download = `signed-waiver-${signatureId.slice(0, 8)}.pdf`
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  URL.revokeObjectURL(blobUrl)
}
