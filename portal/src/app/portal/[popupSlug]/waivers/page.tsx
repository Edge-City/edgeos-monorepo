"use client"

import { useQuery, useQueryClient } from "@tanstack/react-query"
import { CheckCircle2, Download, FileSignature } from "lucide-react"
import { useParams } from "next/navigation"
import { useState } from "react"
import { useTranslation } from "react-i18next"
import { toast } from "sonner"
import { type WaiverSignatureSummary, WaiversService } from "@/client"
import { Button } from "@/components/ui/button"
import { Loader } from "@/components/ui/Loader"
import { WaiverDocument } from "@/components/waivers/WaiverDocument"
import { WaiverSigningForm } from "@/components/waivers/WaiverSigningForm"
import { WaiverStatusBadge } from "@/components/waivers/WaiverStatusBadge"
import { useWaiverStatus, waiverStatusKey } from "@/hooks/useWaiverStatus"
import { queryKeys } from "@/lib/query-keys"
import {
  downloadWaiverPdf,
  isUnverifiable,
  signableWaiverAttendees,
} from "@/lib/waiver"
import { useCityProvider } from "@/providers/cityProvider"

function DownloadButton({ signatureId }: { signatureId: string }) {
  const { t } = useTranslation()
  const [busy, setBusy] = useState(false)
  return (
    <Button
      type="button"
      variant="outline"
      size="sm"
      className="min-h-10"
      disabled={busy}
      onClick={async () => {
        setBusy(true)
        try {
          await downloadWaiverPdf(signatureId)
        } catch {
          toast.error(t("waivers.download_error"))
        } finally {
          setBusy(false)
        }
      }}
    >
      <Download className="mr-2 h-4 w-4" aria-hidden="true" />
      {t("waivers.download")}
    </Button>
  )
}

function SignedHistory({ popupId }: { popupId: string }) {
  const { t } = useTranslation()
  const history = useQuery({
    queryKey: ["waivers", "mine", popupId],
    queryFn: () => WaiversService.listMyWaiverSignatures({ popupId }),
  })
  if (!history.data || history.data.length === 0) return null
  return (
    <section className="space-y-3">
      <h2 className="text-lg font-semibold">{t("waivers.history_title")}</h2>
      <ul className="divide-y rounded-xl border bg-card">
        {history.data.map((item) => (
          <li
            key={item.id}
            className="flex flex-wrap items-center justify-between gap-3 p-4"
          >
            <div className="text-sm">
              <p className="font-medium">
                {t("waivers.signed_on", {
                  date: new Intl.DateTimeFormat(undefined, {
                    dateStyle: "medium",
                    timeStyle: "short",
                  }).format(new Date(item.created_at)),
                })}
              </p>
              {item.voided_at && (
                <p className="text-muted-foreground">{t("waivers.voided")}</p>
              )}
            </div>
            <DownloadButton signatureId={item.id} />
          </li>
        ))}
      </ul>
    </section>
  )
}

export default function WaiversPage() {
  const { t } = useTranslation()
  const params = useParams<{ popupSlug: string }>()
  const popupSlug = params.popupSlug
  const queryClient = useQueryClient()
  const city = useCityProvider().getCity()
  const status = useWaiverStatus(popupSlug)
  const [signed, setSigned] = useState<WaiverSignatureSummary | null>(null)
  const [formKey, setFormKey] = useState(0)
  const [stale, setStale] = useState(false)
  const [conflict, setConflict] = useState<
    "already_signed" | "unverifiable" | null
  >(null)

  const reload = async () => {
    await queryClient.invalidateQueries({
      queryKey: waiverStatusKey(popupSlug),
    })
    setFormKey((key) => key + 1)
  }

  if (!city || (city.waivers_enabled && status.isLoading)) return <Loader />

  const version = status.data?.version ?? null
  if (!city.waivers_enabled || status.isError || !version || !status.data) {
    return (
      <div className="mx-auto max-w-2xl px-4 py-10">
        <h1 className="text-2xl font-bold tracking-tight">
          {t("waivers.nav")}
        </h1>
        <p className="mt-3 text-muted-foreground">
          {status.isError && city.waivers_enabled
            ? t("waivers.load_error")
            : t("waivers.not_available")}
        </p>
        {status.isError && city.waivers_enabled && (
          <Button className="mt-4" onClick={() => status.refetch()}>
            {t("waivers.retry")}
          </Button>
        )}
      </div>
    )
  }

  const attendees = status.data.attendees
  const signable = signableWaiverAttendees(attendees)
  const inPerson = status.data.in_person_attendees ?? []

  return (
    <div className="mx-auto max-w-2xl space-y-6 px-4 py-6 sm:py-10">
      <div>
        <p className="text-sm text-muted-foreground">{city.name}</p>
        <h1 className="text-2xl font-bold tracking-tight">
          {t("waivers.nav")}
        </h1>
      </div>

      {stale && (
        <div
          role="alert"
          className="rounded-lg border border-amber-500/40 bg-amber-50 px-4 py-3 text-sm text-amber-900"
        >
          {t("waivers.changed")}
        </div>
      )}

      {conflict === "already_signed" && (
        <output className="block rounded-lg border border-green-600/30 bg-green-50 px-4 py-3 text-sm text-green-900">
          {t("waivers.already_signed")}
        </output>
      )}

      {(conflict === "unverifiable" ||
        attendees.some((item) => isUnverifiable(item.status))) && (
        <div
          role="alert"
          className="rounded-lg border border-amber-500/40 bg-amber-50 px-4 py-3 text-sm text-amber-900"
        >
          {t("waivers.unverifiable")}
        </div>
      )}

      {signed && (
        <output className="block rounded-xl border border-green-600/30 bg-green-50 p-4 text-green-900">
          <div className="flex items-start gap-3">
            <CheckCircle2
              className="mt-0.5 h-5 w-5 shrink-0"
              aria-hidden="true"
            />
            <div className="min-w-0 flex-1">
              <p className="font-semibold">{t("waivers.done_title")}</p>
              <p className="text-sm">{t("waivers.done_body")}</p>
              <div className="mt-3">
                <DownloadButton signatureId={signed.id} />
              </div>
            </div>
          </div>
        </output>
      )}

      <section className="space-y-3">
        <h2 className="text-lg font-semibold">{t("waivers.people_title")}</h2>
        {attendees.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            {t("waivers.no_people")}
          </p>
        ) : (
          <ul className="divide-y rounded-xl border bg-card">
            {attendees.map((item) => (
              <li
                key={item.attendee_id}
                className="flex items-center justify-between gap-3 p-4"
              >
                <div className="min-w-0 text-sm">
                  <p className="truncate font-medium">{item.name}</p>
                  {item.status === "outdated" && item.outdated_reason && (
                    <p className="text-muted-foreground">
                      {t(`waivers.outdated_reason.${item.outdated_reason}`)}
                    </p>
                  )}
                  {isUnverifiable(item.status) && (
                    <p className="text-muted-foreground">
                      {t("waivers.unverifiable_row")}
                    </p>
                  )}
                  {!item.required && (
                    <p className="text-muted-foreground">
                      {t("waivers.not_required_yet")}
                    </p>
                  )}
                </div>
                <WaiverStatusBadge status={item.status} />
              </li>
            ))}
          </ul>
        )}
        {inPerson.length > 0 && (
          <div className="space-y-2">
            <h3 className="text-sm font-medium">
              {t("waivers.in_person_title")}
            </h3>
            <ul className="divide-y rounded-xl border bg-card">
              {inPerson.map((item) => (
                <li key={`${item.name}:${item.reason}`} className="p-4 text-sm">
                  <p className="font-medium">{item.name}</p>
                  <p className="text-muted-foreground">
                    {item.reason === "staff_review"
                      ? t("waivers.unverifiable_row")
                      : t(`waivers.in_person_reason.${item.reason}`)}
                  </p>
                </li>
              ))}
            </ul>
          </div>
        )}
      </section>

      <WaiverDocument version={version} />

      {signable.length > 0 && conflict !== "unverifiable" && (
        <WaiverSigningForm
          key={`${version.id}:${formKey}`}
          popupSlug={popupSlug}
          version={version}
          attendees={signable}
          onConflict={(kind) => {
            if (kind === "stale") {
              setStale(true)
              setConflict(null)
            } else {
              setStale(false)
              setConflict(kind)
            }
            reload()
          }}
          onSigned={(summary) => {
            setSigned(summary)
            setStale(false)
            queryClient.invalidateQueries({ queryKey: ["waivers"] })
            queryClient.invalidateQueries({
              queryKey: queryKeys.selfCheckIn.options(popupSlug),
            })
            window.scrollTo({ top: 0 })
            document.getElementById("portal-scroll")?.scrollTo({ top: 0 })
          }}
        />
      )}

      {signable.length === 0 &&
        attendees.length > 0 &&
        !signed &&
        !attendees.some((item) => isUnverifiable(item.status)) && (
          <p className="flex items-center gap-2 text-sm text-muted-foreground">
            <FileSignature className="h-4 w-4" aria-hidden="true" />
            {t("waivers.all_signed")}
          </p>
        )}

      <SignedHistory popupId={String(city.id)} />
    </div>
  )
}
