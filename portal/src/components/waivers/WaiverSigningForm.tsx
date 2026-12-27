"use client"

import { useMutation } from "@tanstack/react-query"
import { Loader2 } from "lucide-react"
import { useState } from "react"
import { useTranslation } from "react-i18next"
import {
  type WaiverPortalAttendee,
  type WaiverSignatureSummary,
  WaiversService,
  type WaiverVersionPublic,
} from "@/client"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Input } from "@/components/ui/input"
import { SignatureInput } from "@/components/waivers/SignatureInput"
import { cn } from "@/lib/utils"
import {
  buildWaiverSignRequest,
  classifyWaiverSignError,
  validateWaiverForm,
  type WaiverFormErrors,
  type WaiverFormState,
} from "@/lib/waiver"

interface Props {
  popupSlug: string
  version: WaiverVersionPublic
  attendees: WaiverPortalAttendee[]
  onSigned: (signature: WaiverSignatureSummary) => void
  onConflict: (kind: "stale" | "already_signed" | "unverifiable") => void
}

function initialState(attendees: WaiverPortalAttendee[]): WaiverFormState {
  return {
    selected: Object.fromEntries(
      attendees.map((item) => [
        item.attendee_id,
        item.required && item.status !== "signed",
      ]),
    ),
    signerName: attendees.find((item) => item.role === "self")?.name ?? "",
    signerDob: "",
    guardianName: null,
    guardianPhone: "",
    guardianAttestation: false,
    participants: Object.fromEntries(
      attendees.map((item) => [
        item.attendee_id,
        {
          legalName: item.name,
          dateOfBirth: "",
          photoConsent: null,
          childSignature: null,
        },
      ]),
    ),
    acknowledgments: {},
    esignConsent: false,
    signature: null,
  }
}

function FieldError({ show }: { show?: boolean | string }) {
  const { t } = useTranslation()
  if (!show) return null
  return (
    <p role="alert" className="mt-1 text-xs text-destructive">
      {typeof show === "string" ? show : t("waivers.required_field")}
    </p>
  )
}

function Field({
  id,
  label,
  error,
  children,
}: {
  id: string
  label: string
  error?: boolean | string
  children: React.ReactNode
}) {
  return (
    <div>
      <label htmlFor={id} className="mb-1 block text-sm font-medium">
        {label}
      </label>
      {children}
      <FieldError show={error} />
    </div>
  )
}

function Check({
  id,
  checked,
  onChange,
  error,
  children,
}: {
  id: string
  checked: boolean
  onChange: (checked: boolean) => void
  error?: boolean | string
  children: React.ReactNode
}) {
  return (
    <div>
      <div className="flex items-start gap-3">
        <Checkbox
          id={id}
          checked={checked}
          onCheckedChange={(value) => onChange(value === true)}
          className={cn("mt-0.5 h-5 w-5", error && "border-destructive")}
        />
        <label htmlFor={id} className="text-sm leading-snug">
          {children}
        </label>
      </div>
      <FieldError show={error} />
    </div>
  )
}

export function WaiverSigningForm({
  popupSlug,
  version,
  attendees,
  onSigned,
  onConflict,
}: Props) {
  const { t } = useTranslation()
  const [form, setForm] = useState(() => initialState(attendees))
  const [errors, setErrors] = useState<WaiverFormErrors>({})
  const [serverError, setServerError] = useState<string | null>(null)
  const settings = version.content.settings
  const today = new Date().toISOString().slice(0, 10)

  const chosen = attendees.filter((item) => form.selected[item.attendee_id])
  const hasMinors = chosen.some((item) => item.role === "minor")
  const selfId = chosen.find((item) => item.role === "self")?.attendee_id
  const hasSelf = selfId !== undefined

  const patch = (next: Partial<WaiverFormState>) =>
    setForm((prev) => ({ ...prev, ...next }))
  const patchParticipant = (
    id: string,
    next: Partial<WaiverFormState["participants"][string]>,
  ) =>
    setForm((prev) => ({
      ...prev,
      participants: {
        ...prev.participants,
        [id]: { ...prev.participants[id], ...next },
      },
    }))

  const mutation = useMutation({
    mutationFn: () =>
      WaiversService.signMyWaiver({
        popupSlug,
        requestBody: buildWaiverSignRequest(form, attendees, version),
      }),
    onSuccess: onSigned,
    onError: (error) => {
      const failure = classifyWaiverSignError(error, chosen)
      switch (failure.kind) {
        case "stale":
          setServerError(t("waivers.changed"))
          onConflict("stale")
          return
        case "already_signed":
        case "unverifiable":
          onConflict(failure.kind)
          return
        case "rate_limited":
          setServerError(t("waivers.rate_limited"))
          return
        case "fields":
          setErrors(failure.fields)
          setServerError(failure.message)
          return
        case "message":
          setServerError(failure.message)
          return
        default:
          setServerError(t("waivers.sign_error"))
      }
    },
  })

  const submit = (event: React.FormEvent) => {
    event.preventDefault()
    setServerError(null)
    const found = validateWaiverForm(form, attendees, version)
    setErrors(found)
    if (Object.keys(found).length > 0) return
    mutation.mutate()
  }

  const acknowledgments = version.content.required_acknowledgments ?? []

  return (
    <form onSubmit={submit} noValidate className="space-y-6">
      <section className="space-y-3 rounded-xl border bg-card p-4 sm:p-6">
        <h2 className="text-lg font-semibold">{t("waivers.sign_title")}</h2>
        <fieldset className="space-y-2">
          <legend className="text-sm font-medium">
            {t("waivers.sign_for")}
          </legend>
          {attendees.map((item) => (
            <Check
              key={item.attendee_id}
              id={`select-${item.attendee_id}`}
              checked={form.selected[item.attendee_id] === true}
              onChange={(checked) =>
                patch({
                  selected: { ...form.selected, [item.attendee_id]: checked },
                })
              }
            >
              {t(
                item.role === "self"
                  ? "waivers.you_suffix"
                  : "waivers.minor_suffix",
                { name: item.name },
              )}
            </Check>
          ))}
          <FieldError show={errors.selected} />
        </fieldset>

        <Field
          id="signer-name"
          label={t("waivers.legal_name")}
          error={errors.signerName}
        >
          <Input
            id="signer-name"
            value={form.signerName}
            autoComplete="name"
            maxLength={255}
            onChange={(event) => patch({ signerName: event.target.value })}
            className="h-11"
          />
        </Field>
        {hasSelf && !chosen.find((item) => item.role === "self")?.dob_known && (
          <Field
            id="signer-dob"
            label={t("waivers.dob")}
            error={errors.signerDob}
          >
            <Input
              id="signer-dob"
              type="date"
              max={today}
              autoComplete="bday"
              value={form.signerDob}
              onChange={(event) => patch({ signerDob: event.target.value })}
              className="h-11"
            />
          </Field>
        )}
        {settings.photo_consent_enabled && selfId && (
          <PhotoChoice
            id="photo-self"
            name={form.signerName}
            prompt={version.content.photo_prompt}
            value={form.participants[selfId]?.photoConsent ?? null}
            error={Boolean(errors[`${selfId}:photo`])}
            onChange={(value) =>
              patchParticipant(selfId, { photoConsent: value })
            }
          />
        )}
      </section>

      {chosen
        .filter((item) => item.role === "minor")
        .map((item) => {
          const entry = form.participants[item.attendee_id]
          return (
            <section
              key={item.attendee_id}
              className="space-y-3 rounded-xl border bg-card p-4 sm:p-6"
            >
              <h3 className="font-semibold">{item.name}</h3>
              <Field
                id={`name-${item.attendee_id}`}
                label={t("waivers.legal_name")}
                error={errors[`${item.attendee_id}:name`]}
              >
                <Input
                  id={`name-${item.attendee_id}`}
                  value={entry.legalName}
                  maxLength={255}
                  onChange={(event) =>
                    patchParticipant(item.attendee_id, {
                      legalName: event.target.value,
                    })
                  }
                  className="h-11"
                />
              </Field>
              {!item.dob_known && (
                <Field
                  id={`dob-${item.attendee_id}`}
                  label={t("waivers.dob")}
                  error={errors[`${item.attendee_id}:dob`]}
                >
                  <Input
                    id={`dob-${item.attendee_id}`}
                    type="date"
                    max={today}
                    value={entry.dateOfBirth}
                    onChange={(event) =>
                      patchParticipant(item.attendee_id, {
                        dateOfBirth: event.target.value,
                      })
                    }
                    className="h-11"
                  />
                </Field>
              )}
              {settings.photo_consent_enabled && (
                <PhotoChoice
                  id={`photo-${item.attendee_id}`}
                  name={item.name}
                  prompt={version.content.photo_prompt}
                  value={entry.photoConsent}
                  error={Boolean(errors[`${item.attendee_id}:photo`])}
                  onChange={(value) =>
                    patchParticipant(item.attendee_id, { photoConsent: value })
                  }
                />
              )}
              {settings.require_child_signature && (
                <div>
                  <SignatureInput
                    id={`child-signature-${item.attendee_id}`}
                    label={t("waivers.child_signature", { name: item.name })}
                    value={entry.childSignature}
                    invalid={Boolean(errors[`${item.attendee_id}:signature`])}
                    onChange={(value) =>
                      patchParticipant(item.attendee_id, {
                        childSignature: value,
                      })
                    }
                  />
                  <FieldError show={errors[`${item.attendee_id}:signature`]} />
                </div>
              )}
            </section>
          )
        })}

      {hasMinors && (
        <section className="space-y-3 rounded-xl border bg-card p-4 sm:p-6">
          <h3 className="font-semibold">{t("waivers.guardian_title")}</h3>
          <Field
            id="guardian-name"
            label={t("waivers.guardian_name")}
            error={errors.guardianName}
          >
            <Input
              id="guardian-name"
              value={form.guardianName ?? form.signerName}
              maxLength={255}
              onChange={(event) => patch({ guardianName: event.target.value })}
              className="h-11"
            />
          </Field>
          <Field
            id="guardian-phone"
            label={t("waivers.guardian_phone")}
            error={errors.guardianPhone}
          >
            <Input
              id="guardian-phone"
              type="tel"
              autoComplete="tel"
              maxLength={64}
              value={form.guardianPhone}
              onChange={(event) => patch({ guardianPhone: event.target.value })}
              className="h-11"
            />
          </Field>
          <Check
            id="guardian-attestation"
            checked={form.guardianAttestation}
            error={errors.guardianAttestation}
            onChange={(checked) => patch({ guardianAttestation: checked })}
          >
            {t("waivers.guardian_attestation")}
          </Check>
        </section>
      )}

      <section className="space-y-4 rounded-xl border bg-card p-4 sm:p-6">
        {acknowledgments.length > 0 && (
          <fieldset className="space-y-3">
            <legend className="mb-1 font-semibold">
              {t("waivers.acknowledgments_title")}
            </legend>
            {acknowledgments.map((item) => (
              <Check
                key={item.id}
                id={`ack-${item.id}`}
                checked={form.acknowledgments[item.id] === true}
                error={errors[`ack:${item.id}`]}
                onChange={(checked) =>
                  patch({
                    acknowledgments: {
                      ...form.acknowledgments,
                      [item.id]: checked,
                    },
                  })
                }
              >
                {item.text}
              </Check>
            ))}
          </fieldset>
        )}
        <div>
          <SignatureInput
            id="signature"
            label={t("waivers.signature")}
            value={form.signature}
            invalid={Boolean(errors.signature)}
            onChange={(value) => patch({ signature: value })}
          />
          <FieldError show={errors.signature} />
        </div>
        <Check
          id="esign-consent"
          checked={form.esignConsent}
          error={errors.esignConsent}
          onChange={(checked) => patch({ esignConsent: checked })}
        >
          {t("waivers.esign_consent")}
        </Check>
      </section>

      {(serverError || Object.keys(errors).length > 0) && (
        <div
          role="alert"
          className="rounded-lg border border-destructive/30 bg-destructive/10 px-4 py-3 text-sm text-destructive"
        >
          {serverError ?? t("waivers.fix_errors")}
        </div>
      )}

      <Button
        type="submit"
        size="lg"
        className="h-12 w-full text-base"
        disabled={mutation.isPending}
      >
        {mutation.isPending ? (
          <>
            <Loader2 className="mr-2 h-4 w-4 animate-spin" aria-hidden="true" />
            {t("waivers.signing")}
          </>
        ) : (
          t("waivers.submit")
        )}
      </Button>
    </form>
  )
}

function PhotoChoice({
  id,
  name,
  prompt,
  value,
  error,
  onChange,
}: {
  id: string
  name: string
  prompt?: string | null
  value: boolean | null
  error: boolean
  onChange: (value: boolean) => void
}) {
  const { t } = useTranslation()
  return (
    <fieldset>
      <legend className="mb-1 text-sm font-medium">
        {t("waivers.photo_for", { name })}
      </legend>
      {prompt && (
        <p className="mb-2 whitespace-pre-line text-sm text-muted-foreground">
          {prompt}
        </p>
      )}
      <div className="flex gap-3">
        {([true, false] as const).map((option) => (
          <label
            key={String(option)}
            htmlFor={`${id}-${option}`}
            className={cn(
              "flex min-h-11 flex-1 cursor-pointer items-center justify-center rounded-md border text-sm font-medium",
              value === option && "border-primary bg-primary/10",
              error && value === null && "border-destructive",
            )}
          >
            <input
              id={`${id}-${option}`}
              type="radio"
              name={id}
              className="sr-only"
              checked={value === option}
              onChange={() => onChange(option)}
            />
            {t(option ? "waivers.yes" : "waivers.no")}
          </label>
        ))}
      </div>
      <FieldError show={error} />
    </fieldset>
  )
}
