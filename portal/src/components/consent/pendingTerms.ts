import type { ConsentPublic, HumanMe } from "@/client"

/**
 * The consent the signed-in person still owes, or null. The portal gate and
 * the login page both decide by this, so they cannot send each other in a
 * circle.
 */
export function pendingTerms(
  user: HumanMe | null,
): (ConsentPublic & { terms_version: string }) | null {
  const consent = user?.consent
  if (!consent?.needs_terms || !consent.terms_version) return null
  return { ...consent, terms_version: consent.terms_version }
}
