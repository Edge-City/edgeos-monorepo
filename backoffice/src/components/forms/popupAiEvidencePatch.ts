/**
 * The evidence flag goes out on create, and on edit only when it differs from
 * the value the form loaded with. Resubmitting an unchanged value would undo a
 * change made elsewhere since the form opened.
 */
export function aiEvidencePatch({
  isEdit,
  current,
  loaded,
}: {
  isEdit: boolean
  current: boolean
  loaded: boolean
}): { application_ai_evidence_enabled?: boolean } {
  return !isEdit || current !== loaded
    ? { application_ai_evidence_enabled: current }
    : {}
}
