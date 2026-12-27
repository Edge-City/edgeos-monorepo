import { useMemo, useState } from "react"

import type { WaiverMark, WaiverSign, WaiverVersionPublic } from "@/client"
import { Checkbox } from "@/components/ui/checkbox"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { LoadingButton } from "@/components/ui/loading-button"
import { cn } from "@/lib/utils"
import { SignaturePad } from "./SignaturePad"
import { WaiverDocument } from "./WaiverDocument"

type MarkKind = "drawn" | "typed"

export function ageOn(dob: string, today: Date): number | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dob)
  if (!match) return null
  const [year, month, day] = [
    Number(match[1]),
    Number(match[2]),
    Number(match[3]),
  ]
  if (year < 1900) return null
  let age = today.getFullYear() - year
  const beforeBirthday =
    today.getMonth() + 1 < month ||
    (today.getMonth() + 1 === month && today.getDate() < day)
  if (beforeBirthday) age -= 1
  return age
}

const inputClass = "h-14 text-lg"

function Field({
  id,
  label,
  children,
}: {
  id: string
  label: string
  children: React.ReactNode
}) {
  return (
    <div className="space-y-2">
      <Label htmlFor={id} className="text-base">
        {label}
      </Label>
      {children}
    </div>
  )
}

function ChoiceButton({
  selected,
  onClick,
  children,
}: {
  selected: boolean
  onClick: () => void
  children: React.ReactNode
}) {
  return (
    <button
      type="button"
      aria-pressed={selected}
      onClick={onClick}
      className={cn(
        "h-14 min-w-28 flex-1 rounded-lg border-2 px-6 text-lg font-medium transition-colors",
        selected
          ? "border-primary bg-primary text-primary-foreground"
          : "border-input bg-background hover:bg-accent",
      )}
    >
      {children}
    </button>
  )
}

function CheckRow({
  id,
  checked,
  onChange,
  children,
}: {
  id: string
  checked: boolean
  onChange: (checked: boolean) => void
  children: React.ReactNode
}) {
  return (
    <div className="flex items-start gap-4 rounded-lg border p-4">
      <Checkbox
        id={id}
        checked={checked}
        onCheckedChange={(value) => onChange(value === true)}
        className="mt-0.5 size-7"
      />
      <Label
        htmlFor={id}
        className="flex-1 cursor-pointer text-base leading-relaxed font-normal"
      >
        {children}
      </Label>
    </div>
  )
}

function MarkInput({
  idPrefix,
  label,
  typedLabel,
  onChange,
}: {
  idPrefix: string
  label: string
  typedLabel: string
  onChange: (mark: WaiverMark | null) => void
}) {
  const [kind, setKind] = useState<MarkKind>("drawn")
  const [typed, setTyped] = useState("")
  const [drawn, setDrawn] = useState<string | null>(null)

  const emit = (
    nextKind: MarkKind,
    nextTyped: string,
    nextDrawn: string | null,
  ) => {
    if (nextKind === "typed") {
      onChange(
        nextTyped.trim() ? { kind: "typed", data: nextTyped.trim() } : null,
      )
    } else {
      onChange(nextDrawn ? { kind: "drawn", data: nextDrawn } : null)
    }
  }

  return (
    <div className="space-y-3">
      <div className="flex gap-3">
        <ChoiceButton
          selected={kind === "drawn"}
          onClick={() => {
            setKind("drawn")
            setDrawn(null)
            emit("drawn", typed, null)
          }}
        >
          Draw
        </ChoiceButton>
        <ChoiceButton
          selected={kind === "typed"}
          onClick={() => {
            setKind("typed")
            emit("typed", typed, drawn)
          }}
        >
          Type
        </ChoiceButton>
      </div>
      {kind === "drawn" ? (
        <SignaturePad
          label={label}
          onChange={(png) => {
            setDrawn(png)
            emit("drawn", typed, png)
          }}
        />
      ) : (
        <Field id={`${idPrefix}-typed`} label={typedLabel}>
          <Input
            id={`${idPrefix}-typed`}
            className={cn(inputClass, "font-serif italic")}
            value={typed}
            autoComplete="off"
            onChange={(event) => {
              setTyped(event.target.value)
              emit("typed", event.target.value, drawn)
            }}
          />
        </Field>
      )}
    </div>
  )
}

export type SigningFormProps = {
  version: WaiverVersionPublic
  attendeeId: string
  attendeeName: string
  /** The server says this attendee is a minor: a guardian signs, whatever the typed date. */
  knownMinor?: boolean
  submitting: boolean
  error: string | null
  onSubmit: (body: WaiverSign) => void
}

/** Kiosk signing form for one attendee. Mount it per attendee; it keeps its own state. */
export function SigningForm({
  version,
  attendeeId,
  attendeeName,
  knownMinor = false,
  submitting,
  error,
  onSubmit,
}: SigningFormProps) {
  const { content } = version
  const { settings } = content
  const majorityAge = settings.majority_age ?? 18

  const [legalName, setLegalName] = useState("")
  const [dob, setDob] = useState("")
  const [guardianName, setGuardianName] = useState("")
  const [guardianPhone, setGuardianPhone] = useState("")
  const [signature, setSignature] = useState<WaiverMark | null>(null)
  const [childSignature, setChildSignature] = useState<WaiverMark | null>(null)
  const [esign, setEsign] = useState(false)
  const [attested, setAttested] = useState(false)
  const [photo, setPhoto] = useState<boolean | null>(null)
  const [acks, setAcks] = useState<Record<string, boolean>>({})

  const age = useMemo(() => ageOn(dob, new Date()), [dob])
  const dobValid = age !== null && age >= 0 && age <= 125
  const isMinor = knownMinor || (dobValid && age < majorityAge)
  const needsChildSignature = isMinor && !!settings.require_child_signature
  const photoEnabled = !!settings.photo_consent_enabled
  const acknowledgments = content.required_acknowledgments ?? []

  const signerName = isMinor ? guardianName.trim() : legalName.trim()
  const complete =
    legalName.trim().length > 0 &&
    dobValid &&
    (!isMinor || (guardianName.trim() && guardianPhone.trim() && attested)) &&
    signature !== null &&
    (!needsChildSignature || childSignature !== null) &&
    esign &&
    (!photoEnabled || photo !== null) &&
    acknowledgments.every((item) => acks[item.id])

  const submit = () => {
    if (!complete || !signature) return
    onSubmit({
      version_id: version.id,
      content_sha256: version.content_sha256,
      signer_legal_name: signerName,
      guardian_name: isMinor ? guardianName.trim() : null,
      guardian_phone: isMinor ? guardianPhone.trim() : null,
      guardian_attestation: isMinor ? true : undefined,
      esign_consent: true,
      signature,
      acknowledgments: Object.fromEntries(
        acknowledgments.map((item) => [item.id, true]),
      ),
      participants: [
        {
          attendee_id: attendeeId,
          legal_name: legalName.trim(),
          date_of_birth: dob,
          photo_consent: photoEnabled ? photo : null,
          child_signature: needsChildSignature ? childSignature : null,
        },
      ],
    })
  }

  return (
    <div className="mx-auto w-full max-w-3xl space-y-8 pb-16">
      <div className="max-h-[45vh] overflow-y-auto rounded-xl border bg-card p-6">
        <WaiverDocument version={version} />
      </div>

      <section className="space-y-5">
        <h2 className="text-xl font-semibold">About {attendeeName}</h2>
        <Field id="kiosk-legal-name" label="Legal name of the attendee">
          <Input
            id="kiosk-legal-name"
            className={inputClass}
            value={legalName}
            autoComplete="off"
            onChange={(event) => setLegalName(event.target.value)}
          />
        </Field>
        <Field id="kiosk-dob" label="Date of birth">
          <Input
            id="kiosk-dob"
            type="date"
            className={inputClass}
            value={dob}
            max={new Date().toISOString().slice(0, 10)}
            onChange={(event) => setDob(event.target.value)}
          />
        </Field>
      </section>

      {isMinor && (
        <section className="space-y-5">
          <h2 className="text-xl font-semibold">Parent or guardian</h2>
          <p className="whitespace-pre-wrap text-base text-muted-foreground">
            {content.guardian_notice}
          </p>
          <Field id="kiosk-guardian-name" label="Guardian legal name">
            <Input
              id="kiosk-guardian-name"
              className={inputClass}
              value={guardianName}
              autoComplete="off"
              onChange={(event) => setGuardianName(event.target.value)}
            />
          </Field>
          <Field id="kiosk-guardian-phone" label="Guardian phone number">
            <Input
              id="kiosk-guardian-phone"
              type="tel"
              className={inputClass}
              value={guardianPhone}
              autoComplete="off"
              onChange={(event) => setGuardianPhone(event.target.value)}
            />
          </Field>
          <CheckRow
            id="kiosk-guardian-attest"
            checked={attested}
            onChange={setAttested}
          >
            I am this person's parent or legal guardian.
          </CheckRow>
        </section>
      )}

      {photoEnabled && (
        <section className="space-y-3">
          <h2 className="text-xl font-semibold">Photos</h2>
          {content.photo_prompt && (
            <p className="whitespace-pre-wrap text-base">
              {content.photo_prompt}
            </p>
          )}
          <div className="flex gap-3">
            <ChoiceButton
              selected={photo === true}
              onClick={() => setPhoto(true)}
            >
              Yes
            </ChoiceButton>
            <ChoiceButton
              selected={photo === false}
              onClick={() => setPhoto(false)}
            >
              No
            </ChoiceButton>
          </div>
        </section>
      )}

      {acknowledgments.length > 0 && (
        <section className="space-y-3">
          <h2 className="text-xl font-semibold">Acknowledgments</h2>
          {acknowledgments.map((item) => (
            <CheckRow
              key={item.id}
              id={`kiosk-ack-${item.id}`}
              checked={acks[item.id] === true}
              onChange={(checked) =>
                setAcks((prev) => ({ ...prev, [item.id]: checked }))
              }
            >
              {item.text}
            </CheckRow>
          ))}
        </section>
      )}

      <section className="space-y-3">
        <h2 className="text-xl font-semibold">Electronic signature</h2>
        <p className="whitespace-pre-wrap text-base text-muted-foreground">
          {content.esign_notice}
        </p>
        <CheckRow id="kiosk-esign" checked={esign} onChange={setEsign}>
          I agree to sign electronically.
        </CheckRow>
      </section>

      <section className="space-y-4">
        <h2 className="text-xl font-semibold">
          {isMinor ? "Guardian signature" : "Signature"}
        </h2>
        <MarkInput
          idPrefix="kiosk-signature"
          label={isMinor ? "Guardian signature" : "Signature"}
          typedLabel="Type your full name"
          onChange={setSignature}
        />
      </section>

      {needsChildSignature && (
        <section className="space-y-4">
          <h2 className="text-xl font-semibold">Child signature</h2>
          <MarkInput
            idPrefix="kiosk-child"
            label="Child signature"
            typedLabel="Type the child's name"
            onChange={setChildSignature}
          />
        </section>
      )}

      {error && (
        <p
          role="alert"
          className="rounded-lg bg-destructive/10 p-4 text-base text-destructive"
        >
          {error}
        </p>
      )}

      <LoadingButton
        type="button"
        className="h-16 w-full text-xl"
        loading={submitting}
        disabled={!complete}
        onClick={submit}
      >
        Sign waiver
      </LoadingButton>
    </div>
  )
}
