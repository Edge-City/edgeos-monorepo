import { describe, expect, it } from "vitest"
import { aiEvidencePatch } from "./popupAiEvidencePatch"

describe("aiEvidencePatch", () => {
  it("sends the flag on create", () => {
    expect(
      aiEvidencePatch({ isEdit: false, current: false, loaded: false }),
    ).toEqual({ application_ai_evidence_enabled: false })
  })

  it("omits it on edit when toggled and reverted to the loaded value", () => {
    expect(
      aiEvidencePatch({ isEdit: true, current: true, loaded: true }),
    ).toEqual({})
  })

  it("sends it on edit when changed", () => {
    expect(
      aiEvidencePatch({ isEdit: true, current: false, loaded: true }),
    ).toEqual({ application_ai_evidence_enabled: false })
  })
})
