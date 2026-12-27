"use client"

import { useMutation, useQueryClient } from "@tanstack/react-query"
import { useState } from "react"
import { ApiError, HumansService } from "@/client"
import useAuth from "@/hooks/useAuth"
import { queryKeys } from "@/lib/query-keys"
import ConsentModal from "./ConsentModal"

type ConsentError = "stale" | "reauth" | "generic" | null

function conflictCode(error: unknown): string | undefined {
  if (!(error instanceof ApiError) || error.status !== 409) return undefined
  const detail = (error.body as { detail?: { code?: string } } | null)?.detail
  return detail?.code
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
  // Bumped on a stale conflict so the modal remounts unchecked right away,
  // even if the refetch fails or returns the same version.
  const [resetCount, setResetCount] = useState(0)
  const consent = user?.consent

  const accept = useMutation({
    mutationFn: ({
      termsVersion,
      updatesOptIn,
    }: {
      termsVersion: string
      updatesOptIn: boolean | null
    }) =>
      HumansService.submitConsent({
        requestBody: {
          terms_version: termsVersion,
          updates_opt_in: updatesOptIn,
        },
      }),
    onMutate: () => setError(null),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: queryKeys.profile.current }),
    onError: async (err) => {
      const code = conflictCode(err)
      if (code === "terms_version_stale") {
        setError("stale")
        setResetCount((n) => n + 1)
        await queryClient.invalidateQueries({
          queryKey: queryKeys.profile.current,
        })
      } else if (code === "terms_not_configured") {
        // The prompt may have been switched off: refetch and close if so.
        setError("generic")
        await queryClient.invalidateQueries({
          queryKey: queryKeys.profile.current,
        })
      } else if (code === "reauth_required") {
        setError("reauth")
      } else {
        setError("generic")
      }
    },
  })

  if (!user || !consent?.needs_terms || !consent.terms_version) return null
  const termsVersion = consent.terms_version

  return (
    <ConsentModal
      key={`${user.id}:${termsVersion}:${resetCount}`}
      termsUrl={consent.terms_url ?? null}
      askUpdates={consent.ask_updates}
      isSubmitting={accept.isPending}
      error={error}
      onAccept={(updatesOptIn) => accept.mutate({ termsVersion, updatesOptIn })}
      onSignOut={logout}
    />
  )
}
