import { describe, expect, it } from "vitest"
import type { WaiverPortalAttendee, WaiverVersionPublic } from "@/client"
import { ApiError } from "@/client"
import {
  buildWaiverSignRequest,
  classifyWaiverSignError,
  outstandingWaiverAttendees,
  signableWaiverAttendees,
  validateWaiverForm,
  type WaiverFormState,
} from "./waiver"

const self: WaiverPortalAttendee = {
  attendee_id: "a1",
  name: "Ada Adult",
  role: "self",
  status: "missing",
  required: true,
}
const kid: WaiverPortalAttendee = {
  attendee_id: "k1",
  name: "Kit Kid",
  role: "minor",
  status: "outdated",
  required: true,
}
const done: WaiverPortalAttendee = {
  ...kid,
  attendee_id: "k2",
  status: "signed",
}

const version = (settings = {}): WaiverVersionPublic => ({
  id: "v1",
  version_number: 1,
  content_sha256: "hash",
  published_at: "2027-01-01T00:00:00Z",
  requires_resign: false,
  content: {
    title: "T",
    intro: "I",
    clauses: [],
    closing: "C",
    esign_notice: "E",
    guardian_notice: "G",
    required_acknowledgments: [{ id: "risk", text: "Risk" }],
    settings,
  },
})

const mark = { kind: "typed" as const, data: "Ada" }
const form = (patch: Partial<WaiverFormState> = {}): WaiverFormState => ({
  selected: { a1: true, k1: true },
  signerName: "Ada Adult",
  signerDob: "1990-01-01",
  guardianName: null,
  guardianPhone: "555-0100",
  guardianAttestation: true,
  participants: {
    a1: {
      legalName: "Ada Adult",
      dateOfBirth: "",
      photoConsent: true,
      childSignature: null,
    },
    k1: {
      legalName: "Kit Kid",
      dateOfBirth: "2018-05-05",
      photoConsent: false,
      childSignature: mark,
    },
  },
  acknowledgments: { risk: true },
  esignConsent: true,
  signature: mark,
  ...patch,
})

describe("waiver helpers", () => {
  it("lists outstanding and signable people", () => {
    const list = [
      self,
      kid,
      done,
      { ...self, attendee_id: "x", required: false },
    ]
    expect(outstandingWaiverAttendees(list).map((a) => a.attendee_id)).toEqual([
      "a1",
      "k1",
    ])
    expect(signableWaiverAttendees(list).map((a) => a.attendee_id)).toEqual([
      "a1",
      "k1",
      "x",
    ])
  })

  it("accepts a complete form and requires consent and acknowledgments", () => {
    expect(validateWaiverForm(form(), [self, kid], version())).toEqual({})
    const errors = validateWaiverForm(
      form({ esignConsent: false, acknowledgments: {}, signature: null }),
      [self, kid],
      version(),
    )
    expect(Object.keys(errors).sort()).toEqual([
      "ack:risk",
      "esignConsent",
      "signature",
    ])
  })

  it("requires photo choice and child signature only when the version asks", () => {
    const state = form({
      participants: {
        ...form().participants,
        k1: {
          ...form().participants.k1,
          photoConsent: null,
          childSignature: null,
        },
      },
    })
    expect(validateWaiverForm(state, [self, kid], version())).toEqual({})
    const errors = validateWaiverForm(
      state,
      [self, kid],
      version({ photo_consent_enabled: true, require_child_signature: true }),
    )
    expect(Object.keys(errors).sort()).toEqual(["k1:photo", "k1:signature"])
  })

  it("builds the request with the displayed version id and hash", () => {
    const body = buildWaiverSignRequest(
      form(),
      [self, kid],
      version({ photo_consent_enabled: true, require_child_signature: true }),
    )
    expect(body).toMatchObject({
      version_id: "v1",
      content_sha256: "hash",
      signer_legal_name: "Ada Adult",
      guardian_name: "Ada Adult",
      guardian_phone: "555-0100",
      guardian_attestation: true,
      esign_consent: true,
      acknowledgments: { risk: true },
    })
    expect(body.participants).toEqual([
      {
        attendee_id: "a1",
        legal_name: "Ada Adult",
        date_of_birth: "1990-01-01",
        photo_consent: true,
      },
      {
        attendee_id: "k1",
        legal_name: "Kit Kid",
        date_of_birth: "2018-05-05",
        photo_consent: false,
        child_signature: mark,
      },
    ])
  })

  it("omits guardian details and photo fields when not applicable", () => {
    const body = buildWaiverSignRequest(
      form({ selected: { a1: true } }),
      [self, kid],
      version(),
    )
    expect(body.guardian_name).toBeNull()
    expect(body.guardian_phone).toBeNull()
    expect(body.guardian_attestation).toBe(false)
    expect(body.participants[0]).not.toHaveProperty("photo_consent")
  })

  it("requires the guardian attestation only when minors are included", () => {
    const state = form({ guardianAttestation: false })
    expect(
      Object.keys(validateWaiverForm(state, [self, kid], version())),
    ).toEqual(["guardianAttestation"])
    expect(
      validateWaiverForm(
        { ...state, selected: { a1: true } },
        [self, kid],
        version(),
      ),
    ).toEqual({})
  })

  describe("classifyWaiverSignError", () => {
    const fail = (status: number, body: unknown) =>
      new ApiError(
        { method: "POST", url: "/x" },
        { url: "/x", ok: false, status, statusText: "", body },
        "err",
      )
    it("maps 409 and 429", () => {
      expect(classifyWaiverSignError(fail(409, {}), [self])).toEqual({
        kind: "stale",
      })
      expect(classifyWaiverSignError(fail(429, {}), [self])).toEqual({
        kind: "rate_limited",
      })
    })
    it("branches on the 409 detail code, never the message", () => {
      const coded = (code: string) =>
        fail(409, { detail: { code, message: "anything" } })
      expect(classifyWaiverSignError(coded("version_changed"), [self])).toEqual(
        { kind: "stale" },
      )
      expect(classifyWaiverSignError(coded("already_signed"), [self])).toEqual({
        kind: "already_signed",
      })
      expect(
        classifyWaiverSignError(coded("evidence_unverifiable"), [self]),
      ).toEqual({ kind: "unverifiable" })
      expect(
        classifyWaiverSignError(
          fail(409, { detail: { code: "x", message: "already signed" } }),
          [self],
        ),
      ).toEqual({ kind: "stale" })
    })
    it("keeps unverifiable people out of the signing form", () => {
      const review = { ...self, attendee_id: "u1", status: "unverifiable" }
      expect(
        signableWaiverAttendees([review as never, self]).map(
          (a) => a.attendee_id,
        ),
      ).toEqual(["a1"])
    })
    it("never offers legacy, signed or unverifiable people", () => {
      const legacy = { ...self, attendee_id: "l1", status: "legacy" as const }
      expect(signableWaiverAttendees([legacy])).toEqual([])
      expect(
        signableWaiverAttendees([
          legacy,
          done,
          { ...kid, attendee_id: "u1", status: "unverifiable" as const },
          self,
          kid,
        ]).map((a) => a.attendee_id),
      ).toEqual(["a1", "k1"])
    })
    it("maps value-free validation issues onto inputs by loc", () => {
      const result = classifyWaiverSignError(
        fail(422, {
          detail: [
            {
              loc: ["body", "participants", 0, "date_of_birth"],
              type: "date_parsing",
              msg: "Invalid date",
            },
            {
              loc: ["body", "participants", 1, "legal_name"],
              type: "string_too_short",
              msg: "Too short",
            },
            {
              loc: ["body", "guardian_phone"],
              type: "string_too_long",
              msg: "Too long",
            },
            {
              loc: ["body"],
              type: "value_error",
              msg: "Value error, List each attendee only once.",
            },
          ],
        }),
        [self, kid],
      )
      expect(result).toEqual({
        kind: "fields",
        fields: {
          signerDob: "Invalid date",
          "k1:name": "Too short",
          guardianPhone: "Too long",
        },
        message: "Value error, List each attendee only once.",
      })
    })
    it("passes string details through", () => {
      expect(
        classifyWaiverSignError(
          fail(422, { detail: "Enter the attendee's correct date of birth." }),
          [self],
        ),
      ).toEqual({
        kind: "message",
        message: "Enter the attendee's correct date of birth.",
      })
    })
  })

  it("omits DOB for known-DOB attendees and does not require it", () => {
    const known = { ...self, dob_known: true }
    const knownKid = { ...kid, dob_known: true }
    const state = form({
      signerDob: "",
      participants: {
        ...form().participants,
        k1: { ...form().participants.k1, dateOfBirth: "" },
      },
    })
    expect(validateWaiverForm(state, [known, knownKid], version())).toEqual({})
    const body = buildWaiverSignRequest(state, [known, knownKid], version())
    expect(body.participants.every((p) => !("date_of_birth" in p))).toBe(true)
    expect(
      Object.keys(validateWaiverForm(state, [self, kid], version())).sort(),
    ).toEqual(["k1:dob", "signerDob"])
  })
})
