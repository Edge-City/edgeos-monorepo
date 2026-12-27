"use client"

import { ExternalLink } from "lucide-react"
import { useId, useState } from "react"
import { useTranslation } from "react-i18next"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Label } from "@/components/ui/label"
import { useTenant } from "@/providers/tenantProvider"

// A fixed corner radius: the shared checkbox follows the theme radius, which
// turns the box into a circle (a radio button) in rounded themes.
const CHECKBOX_CLASS = "mt-0.5 rounded-[4px]"

export type ConsentModalProps = {
  termsUrl: string | null
  /** Offer the optional updates checkbox. */
  askUpdates: boolean
  isSubmitting: boolean
  /** "stale" = the terms version changed while the modal was open. */
  error: "stale" | "reauth" | "generic" | null
  /** `updatesOptIn` is true/false when the box was shown, null when hidden. */
  onAccept: (updatesOptIn: boolean | null) => void
  onSignOut: () => void
}

/**
 * First-login terms + updates prompt. Not dismissible: Esc and outside clicks
 * are swallowed, and the only other action is signing out. The parent keys
 * it by person and terms version, so a new version starts unchecked.
 */
export default function ConsentModal({
  termsUrl,
  askUpdates,
  isSubmitting,
  error,
  onAccept,
  onSignOut,
}: ConsentModalProps) {
  const { t } = useTranslation()
  const { tenant } = useTenant()
  const tenantName = tenant?.name ?? ""
  const termsId = useId()
  const updatesId = useId()
  const [termsChecked, setTermsChecked] = useState(false)
  const [updatesChecked, setUpdatesChecked] = useState(false)

  return (
    <Dialog open>
      <DialogContent
        hasCloseButton={false}
        className="max-h-[calc(100svh-2rem)] w-[calc(100%-2rem)] grid-cols-[minmax(0,1fr)] overflow-y-auto rounded-lg"
        onEscapeKeyDown={(e) => e.preventDefault()}
        onPointerDownOutside={(e) => e.preventDefault()}
        onInteractOutside={(e) => e.preventDefault()}
      >
        <DialogHeader>
          <DialogTitle>
            {t("consent.title", { tenant: tenantName })}
          </DialogTitle>
          <DialogDescription>{t("consent.description")}</DialogDescription>
        </DialogHeader>

        <div className="flex flex-col gap-4">
          <div className="flex items-start gap-3">
            <Checkbox
              id={termsId}
              className={CHECKBOX_CLASS}
              checked={termsChecked}
              onCheckedChange={(v) => setTermsChecked(v === true)}
              required
            />
            <Label htmlFor={termsId} className="cursor-pointer leading-snug">
              {t("consent.terms_label", { tenant: tenantName })}
            </Label>
          </div>
          {termsUrl && (
            <a
              href={termsUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex w-fit items-center gap-1.5 rounded-sm text-sm text-primary underline underline-offset-4 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"
            >
              {t("consent.terms_link")}
              <ExternalLink
                className="h-3.5 w-3.5 shrink-0"
                aria-hidden="true"
              />
            </a>
          )}

          {askUpdates && (
            <div className="flex items-start gap-3">
              <Checkbox
                id={updatesId}
                className={CHECKBOX_CLASS}
                checked={updatesChecked}
                onCheckedChange={(v) => setUpdatesChecked(v === true)}
                aria-describedby={`${updatesId}-hint`}
              />
              <div className="flex flex-col gap-1">
                <Label
                  htmlFor={updatesId}
                  className="cursor-pointer leading-snug"
                >
                  {t("consent.updates_label", { tenant: tenantName })}
                </Label>
                <p
                  id={`${updatesId}-hint`}
                  className="text-sm text-muted-foreground"
                >
                  {t("consent.updates_hint")}
                </p>
              </div>
            </div>
          )}

          <div role="alert">
            {error && (
              <p className="text-sm text-destructive">
                {t(`consent.error_${error}`)}
              </p>
            )}
          </div>
        </div>

        <DialogFooter className="flex-row flex-wrap items-center justify-between gap-x-4 gap-y-2 sm:space-x-0">
          <button
            type="button"
            className="rounded-sm text-sm text-muted-foreground underline underline-offset-4 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"
            onClick={onSignOut}
          >
            {t("consent.sign_out")}
          </button>
          <Button
            type="button"
            className="ml-auto h-auto min-h-9 whitespace-normal"
            disabled={!termsChecked || isSubmitting}
            onClick={() => onAccept(askUpdates ? updatesChecked : null)}
          >
            {isSubmitting ? t("consent.saving") : t("consent.continue")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
