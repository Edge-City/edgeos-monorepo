"use client"

import { useMutation, useQueryClient } from "@tanstack/react-query"
import { useId, useState } from "react"
import { Trans, useTranslation } from "react-i18next"
import { ApiError, type HumanMe, HumansService } from "@/client"
import { ButtonAnimated } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { dispatchAuthChange } from "@/hooks/useIsAuthenticated"
import { conflictCode } from "@/lib/conflict-code"
import { queryKeys } from "@/lib/query-keys"
import { useTenant } from "@/providers/tenantProvider"

type TermsError = "stale" | "generic"

const LINK_CLASS =
  "rounded-sm text-primary underline underline-offset-4 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"

/** The login card's last step for someone who has not accepted the current
 *  terms: one unchecked box, Continue, and a way out. */
export default function TermsStep({
  version,
  termsUrl,
  privacyUrl,
}: {
  version: string
  termsUrl: string | null
  privacyUrl: string | null
}) {
  const { t } = useTranslation()
  const { tenant } = useTenant()
  const queryClient = useQueryClient()
  const checkboxId = useId()
  const labelId = useId()
  // The box is checked for one version, so a newer one starts unchecked.
  const [checkedVersion, setCheckedVersion] = useState<string | null>(null)
  const [error, setError] = useState<TermsError | null>(null)
  const checked = checkedVersion === version

  const refreshProfile = () =>
    queryClient.invalidateQueries({ queryKey: queryKeys.profile.current })

  const accept = useMutation({
    mutationFn: () =>
      HumansService.submitConsent({
        requestBody: { terms_version: version },
      }),
    onMutate: () => setError(null),
    onSuccess: (consent) => {
      // The login page moves on as soon as the profile says accepted; do not
      // make that depend on the refetch succeeding.
      queryClient.setQueryData<HumanMe>(
        queryKeys.profile.current,
        (me) => me && { ...me, consent },
      )
      refreshProfile()
    },
    onError: (err) => {
      const code = conflictCode(err)
      if (code === "terms_version_stale") {
        setError("stale")
        setCheckedVersion(null)
        refreshProfile()
      } else {
        setError("generic")
        // The terms may have been switched off: the refetch moves on if so.
        if (err instanceof ApiError && err.status === 409) refreshProfile()
      }
    },
  })

  const documentLink = termsUrl ? (
    // biome-ignore lint/a11y/useAnchorContent: Trans fills the link text.
    <a
      href={termsUrl}
      target="_blank"
      rel="noopener noreferrer"
      className={LINK_CLASS}
    />
  ) : (
    <span />
  )

  return (
    <form
      aria-labelledby={labelId}
      className="mx-auto max-w-xs space-y-6"
      onSubmit={(e) => {
        e.preventDefault()
        if (checked) accept.mutate()
      }}
    >
      <div className="flex items-start gap-3">
        <Checkbox
          id={checkboxId}
          // A fixed radius: the theme radius turns the box into a circle (a
          // radio button) in rounded themes.
          className="mt-0.5 rounded-[4px]"
          checked={checked}
          onCheckedChange={(v) =>
            setCheckedVersion(v === true ? version : null)
          }
          // The step replaces the code form, which held the focus.
          autoFocus
          required
        />
        {/* One run of text; the second link stays outside the label so that
            clicking it cannot toggle the box. */}
        <div className="min-w-0 text-sm leading-relaxed text-foreground">
          <label id={labelId} htmlFor={checkboxId} className="cursor-pointer">
            <Trans
              i18nKey="consent.terms_label"
              values={{ tenant: tenant?.name ?? "" }}
              components={{ terms: documentLink }}
            />
          </label>
          {privacyUrl && (
            <>
              {" "}
              <a
                href={privacyUrl}
                target="_blank"
                rel="noopener noreferrer"
                className={LINK_CLASS}
              >
                {t("consent.privacy_link")}
              </a>
            </>
          )}
        </div>
      </div>

      <div role="alert" className="text-sm text-destructive empty:hidden">
        {error && t(`consent.error_${error}`)}
      </div>

      <ButtonAnimated
        type="submit"
        className="w-full"
        disabled={!checked || accept.isSuccess}
        loading={accept.isPending}
      >
        {t("common.continue")}
      </ButtonAnimated>

      <div className="text-center">
        <button
          type="button"
          onClick={() => {
            localStorage.removeItem("token")
            dispatchAuthChange()
            queryClient.clear()
          }}
          className="rounded-sm text-sm text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"
        >
          {t("consent.sign_out")}
        </button>
      </div>
    </form>
  )
}
