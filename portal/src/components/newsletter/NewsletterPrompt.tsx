"use client"

import { useMutation } from "@tanstack/react-query"
import { X } from "lucide-react"
import { useEffect, useId, useState } from "react"
import { useTranslation } from "react-i18next"
import { HumansService } from "@/client"
import { Button } from "@/components/ui/button"
import useAuth from "@/hooks/useAuth"
import { conflictCode } from "@/lib/conflict-code"
import { useTenant } from "@/providers/tenantProvider"

/** Lets the page settle, and gives the live region time to be registered
 *  before content lands in it, so screen readers announce it. */
export const NEWSLETTER_PROMPT_DELAY_MS = 500

const send = (action: "seen" | "yes" | "no") =>
  HumansService.submitNewsletter({ requestBody: { action } })

/**
 * The one-time newsletter question: a small non-modal card that takes its own
 * space at the bottom of the screen on phones and floats in the corner on
 * desktop. It is marked seen as soon as it shows, so it stays up for this
 * visit from its own state, whatever the profile says afterwards.
 *
 * `suppressed` hides it where someone is in the middle of a task.
 */
export default function NewsletterPrompt({
  suppressed,
}: {
  suppressed: boolean
}) {
  const { t } = useTranslation()
  const { user } = useAuth()
  const { tenant } = useTenant()
  const textId = useId()
  const [shownEmail, setShownEmail] = useState<string | null>(null)
  const [closed, setClosed] = useState(false)

  // Fire and forget: `seen` and `no` never hold anyone up.
  const { mutate: record } = useMutation({ mutationFn: send })
  const subscribe = useMutation({
    mutationFn: () => send("yes"),
    onSuccess: () => setClosed(true),
  })

  const email = user?.newsletter?.ask ? user.newsletter.email : null

  useEffect(() => {
    if (!email || suppressed || shownEmail) return
    const timer = setTimeout(() => {
      setShownEmail(email)
      record("seen")
    }, NEWSLETTER_PROMPT_DELAY_MS)
    return () => clearTimeout(timer)
  }, [email, suppressed, shownEmail, record])

  const visible = shownEmail !== null && !closed && !suppressed
  // The sentence is one translated string; it is cut around the address so the
  // address can be kept on one line.
  const [beforeEmail, afterEmail] = visible
    ? t("newsletter.prompt", {
        email: shownEmail,
        tenant: tenant?.name ?? "",
      }).split(shownEmail)
    : []

  return (
    <div aria-live="polite">
      {visible && (
        <section
          data-newsletter-prompt=""
          aria-labelledby={textId}
          onKeyDown={(e) => {
            if (e.key === "Escape") setClosed(true)
          }}
          className={[
            "portal-theme-card relative border-t bg-card p-5 text-card-foreground",
            "lg:fixed lg:bottom-4 lg:right-4 lg:z-40 lg:w-96 lg:rounded-lg lg:border lg:shadow-lg",
            // Clear of a page's fixed mobile bottom bar and of the floating
            // help button.
            "max-lg:[body:has([data-portal-bottom-bar])_&]:mb-16",
            "max-lg:[body:has([data-portal-help-button])_&]:pr-20",
            "lg:[body:has([data-portal-help-button])_&]:bottom-20",
          ].join(" ")}
        >
          <p
            id={textId}
            // The floated spacer keeps only the first line clear of the X.
            className="text-pretty text-sm leading-6 [overflow-wrap:anywhere] before:float-right before:h-6 before:w-8 before:content-['']"
          >
            {beforeEmail}
            {/* An inline block moves to the next line whole, and only breaks
                inside when the address is wider than the card. */}
            <span className="inline-block max-w-full font-medium">
              {shownEmail}
            </span>
            {afterEmail}
          </p>
          <div
            role="alert"
            className="mt-3 text-sm text-destructive empty:hidden"
          >
            {subscribe.isError &&
              t(
                conflictCode(subscribe.error) === "reauth_required"
                  ? "newsletter.error_reauth"
                  : "consent.error_generic",
              )}
          </div>
          <div className="mt-4 flex gap-1">
            <Button
              type="button"
              size="sm"
              className="min-w-20"
              disabled={subscribe.isPending}
              onClick={() => subscribe.mutate()}
            >
              {t("common.yes")}
            </Button>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              className="min-w-20 text-muted-foreground hover:bg-muted hover:text-foreground"
              disabled={subscribe.isPending}
              onClick={() => {
                record("no")
                setClosed(true)
              }}
            >
              {t("common.no")}
            </Button>
          </div>
          <button
            type="button"
            aria-label={t("newsletter.close")}
            onClick={() => setClosed(true)}
            className="absolute right-3.5 top-[1.125rem] rounded-sm p-1.5 text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <X className="size-4" aria-hidden="true" />
          </button>
        </section>
      )}
    </div>
  )
}
