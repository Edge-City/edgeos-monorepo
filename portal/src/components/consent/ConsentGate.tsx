"use client"

import { useMutation, useQueryClient } from "@tanstack/react-query"
import { useState } from "react"
import { ApiError, HumansService } from "@/client"
import useAuth from "@/hooks/useAuth"
import { queryKeys } from "@/lib/query-keys"
import ConsentModal from "./ConsentModal"

type ConsentError = "stale" | "generic" | null

function isStaleTerms(error: unknown): boolean {
  if (!(error instanceof ApiError) || error.status !== 409) return false
  const detail = (error.body as { detail?: { code?: string } } | null)?.detail
  return detail?.code === "terms_version_stale"
}

/**
 * Renders the terms/updates prompt over any portal page while the signed-in
 * person still owes consent. Driven by `consent` on the current-user query,
 * so nothing renders for people who already accepted (or tenants with the
 * prompt off).
 */
export default function ConsentGate() {
  const { user, logout } = useAuth()
  const queryClient = useQueryClient()
  const [error, setError] = useState<ConsentError>(null)
  const consent = user?.consent

  const accept = useMutation({
    mutationFn: (updatesOptIn: boolean | null) =>
      HumansService.submitConsent({
        requestBody: {
          terms_version: consent?.terms_version ?? "",
          updates_opt_in: updatesOptIn,
        },
      }),
    onMutate: () => setError(null),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: queryKeys.profile.current }),
    onError: async (err) => {
      if (isStaleTerms(err)) {
        // Pull the new version so the next Continue sends it.
        await queryClient.invalidateQueries({
          queryKey: queryKeys.profile.current,
        })
        setError("stale")
      } else {
        setError("generic")
      }
    },
  })

  if (!consent?.needs_terms) return null

  return (
    <ConsentModal
      termsUrl={consent.terms_url ?? null}
      askUpdates={consent.ask_updates}
      isSubmitting={accept.isPending}
      error={error}
      onAccept={(updatesOptIn) => accept.mutate(updatesOptIn)}
      onSignOut={logout}
    />
  )
}
