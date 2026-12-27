import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Download, Eye } from "lucide-react"
import { useEffect, useState } from "react"

import { type WaiverSignatureSummary, WaiversService } from "@/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Label } from "@/components/ui/label"
import { LoadingButton } from "@/components/ui/loading-button"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import { Skeleton } from "@/components/ui/skeleton"
import { Textarea } from "@/components/ui/textarea"
import useCustomToast from "@/hooks/useCustomToast"
import { createErrorHandler } from "@/utils"
import { fetchWaiverPdf, formatDateTime, StatusBadge, saveBlob } from "./common"

type Props = {
  popupId: string
  attendee: { id: string; name: string } | null
  canVoid: boolean
  onClose: () => void
}

function Row({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[9rem_1fr] gap-2 text-sm">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="min-w-0 break-words">{value ?? "—"}</dd>
    </div>
  )
}

function Hash({ value }: { value: string | null }) {
  return <span className="font-mono text-xs break-all">{value ?? "—"}</span>
}

export function SignatureDrawer({
  popupId,
  attendee,
  canVoid,
  onClose,
}: Props) {
  const [selected, setSelected] = useState<string | null>(null)

  // Always start at the history list for a newly opened attendee.
  // biome-ignore lint/correctness/useExhaustiveDependencies: reset keyed by attendee
  useEffect(() => setSelected(null), [attendee?.id])

  return (
    <Sheet open={!!attendee} onOpenChange={(open) => !open && onClose()}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-xl">
        <SheetHeader>
          <SheetTitle>{attendee?.name}</SheetTitle>
          <SheetDescription>Waiver signature history</SheetDescription>
        </SheetHeader>
        {attendee && (
          <div className="px-4 pb-6">
            {selected ? (
              <SignatureDetail
                popupId={popupId}
                attendeeId={attendee.id}
                signatureId={selected}
                canVoid={canVoid}
                onBack={() => setSelected(null)}
              />
            ) : (
              <History
                popupId={popupId}
                attendeeId={attendee.id}
                onSelect={setSelected}
              />
            )}
          </div>
        )}
      </SheetContent>
    </Sheet>
  )
}

function useVersionNumbers(popupId: string) {
  const { data } = useQuery({
    queryKey: ["waiver-versions", popupId],
    queryFn: () => WaiversService.listWaiverVersions({ popupId, limit: 200 }),
  })
  return (id: string) => {
    const found = data?.find((version) => version.id === id)
    return found ? `Version ${found.version_number}` : "Version"
  }
}

function EvidenceBadge({
  state,
}: {
  state: WaiverSignatureSummary["evidence_state"]
}) {
  switch (state) {
    case "valid":
      return <Badge variant="secondary">Valid</Badge>
    case "voided":
      return <Badge variant="destructive">Voided</Badge>
    case "superseded":
      return <Badge variant="secondary">Superseded</Badge>
    default:
      return <StatusBadge status="unverifiable" />
  }
}

function History({
  popupId,
  attendeeId,
  onSelect,
}: {
  popupId: string
  attendeeId: string
  onSelect: (id: string) => void
}) {
  const versionLabel = useVersionNumbers(popupId)
  const { data, isLoading, isError } = useQuery({
    queryKey: ["waiver-attendee-signatures", popupId, attendeeId],
    queryFn: () =>
      WaiversService.listAttendeeWaiverSignatures({
        popupId,
        attendeeId,
        limit: 50,
      }),
  })

  if (isLoading) return <Skeleton className="h-32 w-full" />
  if (isError)
    return <p className="text-sm text-destructive">Could not load history.</p>
  if (!data || data.length === 0)
    return (
      <p className="text-sm text-muted-foreground">
        No signatures for this attendee.
      </p>
    )

  return (
    <ul className="divide-y rounded-md border">
      {data.map((signature: WaiverSignatureSummary) => (
        <li key={signature.id}>
          <button
            type="button"
            className="flex w-full items-center justify-between gap-3 px-3 py-3 text-left hover:bg-accent"
            onClick={() => onSelect(signature.id)}
          >
            <span>
              <span className="block text-sm font-medium">
                {formatDateTime(signature.created_at)}
              </span>
              <span className="block text-xs text-muted-foreground">
                {versionLabel(signature.version_id)}
              </span>
            </span>
            <EvidenceBadge state={signature.evidence_state} />
          </button>
        </li>
      ))}
    </ul>
  )
}

function SignatureDetail({
  popupId,
  attendeeId,
  signatureId,
  canVoid,
  onBack,
}: {
  popupId: string
  attendeeId: string
  signatureId: string
  canVoid: boolean
  onBack: () => void
}) {
  const versionLabel = useVersionNumbers(popupId)
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const [pdfUrl, setPdfUrl] = useState<string | null>(null)
  const [pdfLoading, setPdfLoading] = useState<"view" | "download" | null>(null)
  const [voidOpen, setVoidOpen] = useState(false)
  const [reason, setReason] = useState("")

  const { data, isLoading, isError } = useQuery({
    queryKey: ["waiver-signature", popupId, signatureId],
    queryFn: () => WaiversService.getWaiverSignature({ popupId, signatureId }),
  })

  useEffect(
    () => () => {
      if (pdfUrl) URL.revokeObjectURL(pdfUrl)
    },
    [pdfUrl],
  )

  const loadPdf = async (mode: "view" | "download") => {
    setPdfLoading(mode)
    try {
      const blob = await fetchWaiverPdf(popupId, signatureId)
      if (mode === "download") saveBlob(blob, `waiver-${signatureId}.pdf`)
      else setPdfUrl(URL.createObjectURL(blob))
    } catch {
      showErrorToast("The PDF is not available yet. Try again in a moment.")
    } finally {
      setPdfLoading(null)
    }
  }

  const voidMutation = useMutation({
    mutationFn: () =>
      WaiversService.voidWaiverSignature({
        popupId,
        signatureId,
        requestBody: { reason: reason.trim() },
      }),
    onSuccess: () => {
      showSuccessToast("Signature voided")
      setVoidOpen(false)
      setReason("")
      queryClient.invalidateQueries({ queryKey: ["waiver-signature"] })
      queryClient.invalidateQueries({
        queryKey: ["waiver-attendee-signatures", popupId, attendeeId],
      })
      queryClient.invalidateQueries({ queryKey: ["waiver-roster"] })
    },
    onError: createErrorHandler(showErrorToast),
  })

  return (
    <div className="space-y-5">
      <Button variant="ghost" size="sm" className="-ml-2" onClick={onBack}>
        ← All signatures
      </Button>
      {isLoading && <Skeleton className="h-64 w-full" />}
      {isError && (
        <p className="text-sm text-destructive">
          Could not load this signature.
        </p>
      )}
      {data && (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <EvidenceBadge state={data.evidence_state} />
            <span className="text-sm text-muted-foreground">
              {versionLabel(data.version_id)}
            </span>
          </div>

          <div className="flex flex-wrap gap-2">
            {data.evidence_state === "unverifiable" ? (
              <p className="text-sm">
                No PDF is available because the signature record couldn’t be
                verified. Staff review is required.
              </p>
            ) : (
              <>
                <Button
                  variant="outline"
                  disabled={pdfLoading !== null || !data.pdf_ready}
                  onClick={() => loadPdf("view")}
                >
                  <Eye className="mr-2 h-4 w-4" />
                  {pdfLoading === "view" ? "Loading..." : "View PDF"}
                </Button>
                <Button
                  variant="outline"
                  disabled={pdfLoading !== null || !data.pdf_ready}
                  onClick={() => loadPdf("download")}
                >
                  <Download className="mr-2 h-4 w-4" />
                  {pdfLoading === "download" ? "Loading..." : "Download PDF"}
                </Button>
              </>
            )}
            {canVoid && !data.voided_at && (
              <Button variant="destructive" onClick={() => setVoidOpen(true)}>
                Void
              </Button>
            )}
          </div>
          {data.evidence_state !== "unverifiable" && !data.pdf_ready && (
            <p className="text-xs text-muted-foreground">
              The PDF is still being prepared.
            </p>
          )}

          <dl className="space-y-2">
            <Row label="Signed" value={formatDateTime(data.created_at)} />
            <Row label="Source" value={data.source.replace("_", " ")} />
            <Row label="Signer" value={data.signer_legal_name} />
            <Row label="Signer email" value={data.signer_email} />
            <Row label="Guardian" value={data.guardian_name} />
            <Row label="Guardian phone" value={data.guardian_phone} />
            <Row
              label="E-sign consent"
              value={formatDateTime(data.esign_consent_at)}
            />
            <Row label="Signature" value={data.signature_kind} />
            {data.voided_at && (
              <>
                <Row label="Voided" value={formatDateTime(data.voided_at)} />
                <Row label="Void reason" value={data.void_reason} />
              </>
            )}
          </dl>

          <div className="space-y-2">
            <h3 className="text-sm font-semibold">Covered attendees</h3>
            <ul className="divide-y rounded-md border text-sm">
              {data.participants.map((participant) => (
                <li key={participant.attendee_id} className="space-y-1 p-3">
                  <div className="font-medium">
                    {participant.legal_name}{" "}
                    <span className="font-normal text-muted-foreground">
                      ({participant.role}, age {participant.age_at_signing})
                    </span>
                  </div>
                  <div className="text-muted-foreground">
                    Photo consent:{" "}
                    {participant.photo_consent === null
                      ? "Not asked"
                      : participant.photo_consent
                        ? "Yes"
                        : "No"}
                  </div>
                </li>
              ))}
            </ul>
          </div>

          {Object.keys(data.acknowledgments).length > 0 && (
            <div className="space-y-1">
              <h3 className="text-sm font-semibold">Acknowledgments</h3>
              <ul className="text-sm text-muted-foreground">
                {Object.entries(data.acknowledgments).map(([key, value]) => (
                  <li key={key}>
                    {key}: {value ? "Accepted" : "Not accepted"}
                  </li>
                ))}
              </ul>
            </div>
          )}

          <div className="space-y-2">
            <h3 className="text-sm font-semibold">Evidence</h3>
            <dl className="space-y-2">
              <Row
                label="Content hash"
                value={<Hash value={data.content_sha256} />}
              />
              <Row
                label="Signature hash"
                value={<Hash value={data.signature_sha256} />}
              />
              <Row
                label="Record digest"
                value={<Hash value={data.record_digest} />}
              />
              <Row
                label="Record HMAC"
                value={<Hash value={data.record_hmac} />}
              />
              <Row label="HMAC key" value={data.hmac_key_id} />
              <Row label="PDF hash" value={<Hash value={data.pdf_sha256} />} />
            </dl>
          </div>
        </>
      )}

      <Dialog open={!!pdfUrl} onOpenChange={(open) => !open && setPdfUrl(null)}>
        <DialogContent className="h-[90vh] max-w-4xl grid-rows-[auto_1fr]">
          <DialogHeader>
            <DialogTitle>Signed waiver</DialogTitle>
            <DialogDescription>
              PDF copy of the signed waiver.
            </DialogDescription>
          </DialogHeader>
          {pdfUrl && (
            <iframe
              title="Signed waiver PDF"
              src={pdfUrl}
              className="h-full w-full rounded-md border"
            />
          )}
        </DialogContent>
      </Dialog>

      <Dialog open={voidOpen} onOpenChange={setVoidOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Void this signature?</DialogTitle>
            <DialogDescription>
              The signature stays on record but no longer counts. The attendee
              will need to sign again.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-2">
            <Label htmlFor="void-reason">Reason</Label>
            <Textarea
              id="void-reason"
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              placeholder="Why is this signature being voided?"
            />
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setVoidOpen(false)}>
              Cancel
            </Button>
            <LoadingButton
              variant="destructive"
              loading={voidMutation.isPending}
              disabled={!reason.trim()}
              onClick={() => voidMutation.mutate()}
            >
              Void signature
            </LoadingButton>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
