import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { createFileRoute } from "@tanstack/react-router"
import { FileSignature, Upload } from "lucide-react"
import { useState } from "react"

import {
  type ApiError,
  type LegacyImportReport,
  type LegacyWaiverPublic,
  PopupsService,
  WaiversService,
} from "@/client"
import { EmptyState } from "@/components/Common/EmptyState"
import { QueryErrorBoundary } from "@/components/Common/QueryErrorBoundary"
import { WorkspaceAlert } from "@/components/Common/WorkspaceAlert"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Checkbox } from "@/components/ui/checkbox"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { LoadingButton } from "@/components/ui/loading-button"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { Textarea } from "@/components/ui/textarea"
import {
  authedFetch,
  conflictCode,
  formatDateTime,
} from "@/components/waivers/common"
import { WaiversSubNav } from "@/components/waivers/SubNav"
import { useWorkspace } from "@/contexts/WorkspaceContext"
import useAuth from "@/hooks/useAuth"
import useCustomToast from "@/hooks/useCustomToast"
import { createErrorHandler } from "@/utils"

export const Route = createFileRoute("/_layout/waivers/imported")({
  component: ImportedPage,
  head: () => ({ meta: [{ title: "Imported waivers - EdgeOS" }] }),
})

type LegacyRecord = LegacyWaiverPublic
type RecordStatus = LegacyRecord["status"]
const STATUS_TEXT: Record<RecordStatus, string> = {
  unmatched: "Not matched",
  proposed: "Needs review",
  legacy: "Matched",
  rejected: "Rejected",
}
const STATUSES = Object.keys(STATUS_TEXT) as RecordStatus[]
const PAGE = 20

const ROW_ISSUES: Record<string, string> = {
  invalid_field: "A value in this row is not valid.",
  invalid_waiver_id: "The waiver ID is missing or not valid.",
  missing_name: "The name is missing.",
  invalid_date_of_birth: "The date of birth could not be read.",
  invalid_signed_at: "The signed date could not be read.",
  invalid_email: "The email address is not valid.",
  invalid_photo_consent: "The photo consent answer was not recognised.",
  wrong_column_count: "The row has the wrong number of columns.",
  conflicting_signed_at: "The same waiver has different signed times.",
}
const FILE_ISSUES: Record<string, string> = {
  invalid_filename: "Use the original filename or Waiver ID.pdf.",
  ambiguous_pdf:
    "More than one waiver ID matches. Check the PDF and name it Waiver ID.pdf.",
  invalid_archive_entry: "This ZIP entry isn’t a supported file.",
  duplicate_pdf: "This PDF was uploaded more than once.",
  invalid_pdf: "This is not a readable PDF.",
  pdf_conflict: "A different PDF is already stored for this waiver.",
}
const OUTCOME_TEXT = {
  imported: "Imported",
  duplicate: "Already imported",
  invalid: "Skipped",
} as const

function ImportedPage() {
  const { isContextReady, selectedPopupId } = useWorkspace()
  const { isAdmin } = useAuth()
  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Imported waivers</h1>
        <p className="text-muted-foreground">
          Bring in signed SmartWaiver history and match it to attendees
        </p>
      </div>
      <WaiversSubNav active="imported" />
      {!isContextReady || !selectedPopupId ? (
        <WorkspaceAlert resource="imported waivers" />
      ) : !isAdmin ? (
        <p className="text-sm text-muted-foreground">
          Only admins can import and review SmartWaiver history.
        </p>
      ) : (
        <QueryErrorBoundary>
          <UploadCard key={selectedPopupId} popupId={selectedPopupId} />
          <Records popupId={selectedPopupId} />
        </QueryErrorBoundary>
      )}
    </div>
  )
}

function UploadCard({ popupId }: { popupId: string }) {
  const queryClient = useQueryClient()
  const { showErrorToast } = useCustomToast()
  const [csv, setCsv] = useState<File | null>(null)
  const [pdfs, setPdfs] = useState<File[]>([])
  const [zip, setZip] = useState<File | null>(null)
  const [report, setReport] = useState<LegacyImportReport | null>(null)
  const [confirmOpen, setConfirmOpen] = useState(false)
  // The component is keyed by gathering, so files and the last report never
  // carry over to a different gathering. The name below says where they go.
  const { data: popup } = useQuery({
    queryKey: ["popups", "waiver-import-name", popupId],
    queryFn: () => PopupsService.getPopup({ popupId }),
  })
  const gatheringName = popup?.name ?? "this gathering"

  const run = useMutation({
    mutationFn: (dryRun: boolean) =>
      WaiversService.importLegacyWaivers({
        popupId,
        dryRun,
        formData: {
          participant_csv: csv as File,
          ...(zip ? { pdf_zip: zip } : pdfs.length ? { pdfs } : {}),
        },
      }),
    onSuccess: (result) => {
      setConfirmOpen(false)
      setReport(result)
      if (result.dry_run) return
      queryClient.invalidateQueries({ queryKey: ["waiver-legacy"] })
      queryClient.invalidateQueries({ queryKey: ["waiver-roster"] })
    },
    onError: (error) => {
      setConfirmOpen(false)
      createErrorHandler(showErrorToast)(error as ApiError)
    },
  })

  const problems = report?.rows.filter((row) => row.outcome === "invalid") ?? []
  const fileName = (index: number) =>
    !zip && pdfs[index - 1] ? pdfs[index - 1].name : `File ${index}`

  return (
    <Card>
      <CardHeader>
        <CardTitle>Import from SmartWaiver</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <p className="text-sm text-muted-foreground">
          Use one gathering’s CSV with the original PDFs or a ZIP. Keep the
          SmartWaiver filenames or use Waiver ID.pdf. For large uploads, make
          separate ZIPs under 90 MB and check and import each with the same CSV.
          If a request times out, retry with fewer PDFs. Existing matches stay
          in place.
        </p>
        <fieldset
          className="grid gap-4 md:grid-cols-3"
          disabled={run.isPending}
          onChange={() => setReport(null)}
        >
          <div className="space-y-2">
            <Label htmlFor="legacy-csv">Participant CSV</Label>
            <Input
              id="legacy-csv"
              type="file"
              accept=".csv,text/csv"
              onChange={(event) => setCsv(event.target.files?.[0] ?? null)}
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="legacy-pdfs">PDFs</Label>
            <Input
              id="legacy-pdfs"
              type="file"
              accept=".pdf,application/pdf"
              multiple
              disabled={!!zip}
              onChange={(event) =>
                setPdfs(Array.from(event.target.files ?? []))
              }
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="legacy-zip">Or a ZIP of PDFs</Label>
            <Input
              id="legacy-zip"
              type="file"
              accept=".zip,application/zip"
              disabled={pdfs.length > 0}
              onChange={(event) => setZip(event.target.files?.[0] ?? null)}
            />
          </div>
        </fieldset>
        <LoadingButton
          loading={run.isPending && !confirmOpen}
          disabled={!csv || run.isPending}
          onClick={() => run.mutate(true)}
        >
          <Upload className="mr-2 h-4 w-4" />
          Check files
        </LoadingButton>
        <Dialog open={confirmOpen} onOpenChange={setConfirmOpen}>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>Import into {gatheringName}?</DialogTitle>
              <DialogDescription>
                The records go to {gatheringName} only. Nothing is matched or
                approved automatically.
              </DialogDescription>
            </DialogHeader>
            <DialogFooter>
              <Button variant="outline" onClick={() => setConfirmOpen(false)}>
                Cancel
              </Button>
              <LoadingButton
                loading={run.isPending}
                disabled={!report?.dry_run}
                onClick={() => run.mutate(false)}
              >
                Import
              </LoadingButton>
            </DialogFooter>
          </DialogContent>
        </Dialog>

        {report && (
          <div className="space-y-3 rounded-md border p-4 text-sm">
            <p className="font-medium">
              {report.dry_run ? "Preview" : "Import complete"} · {report.total}{" "}
              rows: {report.imported} {report.dry_run ? "new" : "imported"},{" "}
              {report.duplicates} already imported, {report.invalid} invalid.
            </p>
            <p>
              Originals: {report.pdfs_linked}{" "}
              {report.dry_run ? "to link" : "newly linked"},{" "}
              {report.pdfs_missing} missing, {report.pdfs_not_in_csv} outside
              this CSV.
            </p>
            <p>Pending email verification: {report.pending_verification}</p>
            {report.photo_consent_warning && (
              <Alert className="break-words">
                <AlertTitle>Photo consent</AlertTitle>
                <AlertDescription>
                  {report.photo_consent_warning}
                </AlertDescription>
              </Alert>
            )}
            {report.dry_run && report.imported + report.pdfs_linked > 0 && (
              <Button
                disabled={run.isPending}
                onClick={() => setConfirmOpen(true)}
              >
                Import into {gatheringName}
              </Button>
            )}
            {problems.length > 0 && (
              <ul className="space-y-1">
                {problems.map((row) => (
                  <li key={row.row}>
                    Row {row.row}: {OUTCOME_TEXT[row.outcome]}
                    {row.issue && ` — ${ROW_ISSUES[row.issue] ?? row.issue}`}
                  </li>
                ))}
              </ul>
            )}
            {report.pdf_issues.length > 0 && (
              <ul className="space-y-1">
                {report.pdf_issues.map((issue) => (
                  <li key={`${issue.file}-${issue.issue}`}>
                    {fileName(issue.file)}:{" "}
                    {FILE_ISSUES[issue.issue] ?? issue.issue}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  )
}

function Records({ popupId }: { popupId: string }) {
  const [status, setStatus] = useState<RecordStatus | "all">("all")
  const [pendingOnly, setPendingOnly] = useState(false)
  const [offset, setOffset] = useState(0)
  const [pickFor, setPickFor] = useState<LegacyRecord | null>(null)

  const { data, isLoading } = useQuery({
    queryKey: ["waiver-legacy", popupId, status, pendingOnly, offset],
    queryFn: () =>
      WaiversService.getLegacyWaivers({
        popupId,
        status: status === "all" ? undefined : status,
        pendingOnly,
        limit: PAGE,
        offset,
      }),
  })

  return (
    <div className="space-y-4">
      <Alert>
        <AlertTitle>Matching is not approval</AlertTitle>
        <AlertDescription>
          Confirming or matching a record only says whose it is. It does not let
          anyone in. Download and check the original PDF, then use "Approve
          coverage" to make the SmartWaiver record count for entry. Nothing new
          is signed.
        </AlertDescription>
      </Alert>
      <div className="flex items-center gap-2">
        <Select
          value={status}
          onValueChange={(value) => {
            setStatus(value as RecordStatus | "all")
            setOffset(0)
          }}
        >
          <SelectTrigger className="w-52" aria-label="Filter by review status">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All records</SelectItem>
            {STATUSES.map((value) => (
              <SelectItem key={value} value={value}>
                {STATUS_TEXT[value]}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Label>
          <Checkbox
            checked={pendingOnly}
            onCheckedChange={(checked) => {
              setPendingOnly(checked === true)
              setOffset(0)
            }}
          />
          Pending email verification
        </Label>
        {data && (
          <span className="text-sm text-muted-foreground">
            {data.total} record{data.total === 1 ? "" : "s"}
          </span>
        )}
      </div>

      {isLoading && <Skeleton className="h-48 w-full" />}
      {data && data.results.length === 0 && (
        <EmptyState
          icon={FileSignature}
          title="No imported records"
          description="Upload a SmartWaiver participant CSV to see records here."
        />
      )}
      <div className="space-y-3">
        {data?.results.map((record) => (
          <RecordCard
            key={record.id}
            popupId={popupId}
            record={record}
            onPick={() => setPickFor(record)}
          />
        ))}
      </div>
      {data && data.total > PAGE && (
        <div className="flex items-center justify-between">
          <Button
            variant="outline"
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - PAGE))}
          >
            Previous
          </Button>
          <span className="text-sm text-muted-foreground">
            {offset + 1}–{Math.min(offset + PAGE, data.total)} of {data.total}
          </span>
          <Button
            variant="outline"
            disabled={offset + PAGE >= data.total}
            onClick={() => setOffset(offset + PAGE)}
          >
            Next
          </Button>
        </div>
      )}
      {pickFor && (
        <PickAttendeeDialog
          popupId={popupId}
          record={pickFor}
          onClose={() => setPickFor(null)}
        />
      )}
    </div>
  )
}

function RecordCard({
  popupId,
  record,
  onPick,
}: {
  popupId: string
  record: LegacyRecord
  onPick: () => void
}) {
  const queryClient = useQueryClient()
  const { isOperatorOrAbove, isAdmin } = useAuth()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const [pdfLoading, setPdfLoading] = useState(false)
  const [approveOpen, setApproveOpen] = useState(false)
  const [checked, setChecked] = useState(false)
  // What the reviewer was looking at when the dialog opened. The server
  // refuses the approval if any of it changed since.
  const [review, setReview] = useState<{
    expected_attendee_id: string
    expected_archive_sha256: string
    expected_cutoff_version_id: string | null
    expected_approval_revision: string
    attendeeName: string
  } | null>(null)
  const person = record.participant

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["waiver-legacy"] })
    queryClient.invalidateQueries({ queryKey: ["waiver-roster"] })
  }
  const confirm = useMutation({
    mutationFn: (attendeeId: string) =>
      WaiversService.confirmLegacyWaiver({
        popupId,
        recordId: record.id,
        requestBody: { attendee_id: attendeeId },
      }),
    onSuccess: () => {
      showSuccessToast("Match saved")
      refresh()
    },
    onError: createErrorHandler(showErrorToast),
  })
  const [removeOpen, setRemoveOpen] = useState(false)
  const [reason, setReason] = useState("")
  // What the reviewer saw when the Remove/Reject action was opened; the
  // server refuses it if the match or any review state changed since.
  const [removeTarget, setRemoveTarget] = useState<RejectTarget | null>(null)
  const reject = useMutation({
    mutationFn: (variables: { target: RejectTarget; reason?: string }) =>
      WaiversService.rejectLegacyWaiver({
        popupId,
        recordId: record.id,
        requestBody: {
          expected_attendee_id: variables.target.expected_attendee_id,
          expected_approval_revision:
            variables.target.expected_approval_revision,
          ...(variables.reason ? { reason: variables.reason } : {}),
        },
      }),
    onSuccess: () => {
      showSuccessToast("Match rejected")
      setRemoveOpen(false)
      setRemoveTarget(null)
      setReason("")
      refresh()
    },
    onError: (error) => {
      setRemoveOpen(false)
      setRemoveTarget(null)
      setReason("")
      if (conflictCode(error) === "review_changed") {
        showErrorToast(
          "This record changed while you were reviewing. Review it again.",
        )
        refresh()
        return
      }
      createErrorHandler(showErrorToast)(error as ApiError)
    },
  })
  const captureReject = (): RejectTarget => ({
    expected_attendee_id: record.matched_attendee_id ?? null,
    expected_approval_revision: record.approval_revision,
  })

  const approve = useMutation({
    mutationFn: () => {
      if (!review) throw new Error("No review target")
      const { attendeeName: _name, ...requestBody } = review
      return WaiversService.verifyLegacyWaiverCoverage({
        popupId,
        recordId: record.id,
        requestBody,
      })
    },
    onSuccess: () => {
      showSuccessToast("Coverage approved")
      setApproveOpen(false)
      setChecked(false)
      setReview(null)
      refresh()
    },
    onError: (error) => {
      setApproveOpen(false)
      setChecked(false)
      setReview(null)
      if (conflictCode(error) === "guardian_required") {
        showErrorToast(
          "Coverage requires a guardian. The attendee may have been under 18 at signing, and no guardian is recorded.",
        )
        return
      }
      if (conflictCode(error) === "review_changed") {
        showErrorToast(
          "This record changed while you were reviewing. Review it again.",
        )
        refresh()
        return
      }
      createErrorHandler(showErrorToast)(error as ApiError)
    },
  })

  const downloadPdf = async () => {
    setPdfLoading(true)
    try {
      const response = await authedFetch(
        `/api/v1/waivers/${popupId}/legacy/${record.id}/pdf`,
      )
      // Always a download: the original is untrusted input and is never
      // rendered in the browser.
      const blob = new Blob([await response.blob()], {
        type: "application/octet-stream",
      })
      const url = URL.createObjectURL(blob)
      const link = document.createElement("a")
      link.href = url
      link.download = `smartwaiver-${record.source_waiver_id}.pdf`
      document.body.appendChild(link)
      link.click()
      link.remove()
      setTimeout(() => URL.revokeObjectURL(url), 10_000)
    } catch {
      showErrorToast("The original PDF is not available.")
    } finally {
      setPdfLoading(false)
    }
  }

  const name = person
    ? [person.first_name, person.middle_name, person.last_name]
        .filter(Boolean)
        .join(" ")
    : "Unknown"
  const busy = confirm.isPending || reject.isPending || approve.isPending
  const pending =
    person?.source_status?.toLowerCase() === "pending email verification"
  const source = person?.source_status && (
    <Badge variant={pending ? "destructive" : "outline"}>
      SmartWaiver: {person.source_status}
    </Badge>
  )
  const signed = person?.unzoned_waiver_date
    ? `${person.unzoned_waiver_date} (time zone unconfirmed)`
    : person && formatDateTime(person.signed_at)

  return (
    <Card>
      <CardContent className="space-y-3 pt-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <p className="font-medium">{name}</p>
            {person && (
              <p className="text-sm text-muted-foreground">
                Born {person.date_of_birth} · {person.email ?? "no email"} ·
                signed {signed}
              </p>
            )}
            <p className="font-mono text-xs text-muted-foreground">
              Waiver ID {record.source_waiver_id}
            </p>
            {source}
          </div>
          <div className="flex items-center gap-2">
            <Badge
              variant={record.status === "legacy" ? "secondary" : "outline"}
            >
              {STATUS_TEXT[record.status]}
            </Badge>
            {record.original_pdf_sha256 && isOperatorOrAbove && (
              <Button
                variant="outline"
                size="sm"
                disabled={pdfLoading}
                onClick={downloadPdf}
              >
                {pdfLoading ? "Loading..." : "Download original PDF"}
              </Button>
            )}
          </div>
        </div>

        {record.status === "legacy" && record.matched_attendee_id && (
          <div className="space-y-1 text-sm">
            <p>
              Matched to{" "}
              <span className="font-medium">
                {record.matched_attendee_name ?? "an attendee"}
              </span>
              {record.matched_at && ` on ${formatDateTime(record.matched_at)}`}.
            </p>
            {record.coverage_unverifiable ? (
              <p className="text-warning">
                Needs staff review. The approved coverage can't be verified, so
                this record does not count for entry. Restore the signing key,
                or remove the match with a reason.
              </p>
            ) : record.coverage_verified_at ? (
              <p className="text-success">
                Coverage approved {formatDateTime(record.coverage_verified_at)}.
                This record counts for entry.
              </p>
            ) : (
              <p className="text-muted-foreground">
                Coverage not approved. This record does not count for entry yet.
              </p>
            )}
          </div>
        )}

        {record.proposals.length > 0 && record.status !== "legacy" && (
          <div className="space-y-2">
            <p className="text-sm font-medium">Possible matches</p>
            <ul className="divide-y rounded-md border text-sm">
              {record.proposals.map((proposal) => (
                <li
                  key={proposal.attendee_id}
                  className="flex flex-wrap items-center justify-between gap-2 p-3"
                >
                  <span>
                    {proposal.attendee_name}
                    <span className="ml-2 text-muted-foreground">
                      score {proposal.score} · matched on{" "}
                      {proposal.matched_on
                        .map((item) =>
                          item === "date_of_birth" ? "date of birth" : item,
                        )
                        .join(", ")}
                    </span>
                  </span>
                  <Button
                    size="sm"
                    disabled={busy}
                    onClick={() => confirm.mutate(proposal.attendee_id)}
                  >
                    Confirm match
                  </Button>
                </li>
              ))}
            </ul>
          </div>
        )}

        <div className="flex flex-wrap gap-2">
          {record.status !== "legacy" && (
            <Button
              variant="outline"
              size="sm"
              disabled={busy}
              onClick={onPick}
            >
              Match manually
            </Button>
          )}
          {record.status !== "rejected" && (
            <Button
              variant="outline"
              size="sm"
              disabled={busy}
              onClick={() => {
                const target = captureReject()
                if (record.coverage_unverifiable) {
                  setRemoveTarget(target)
                  setRemoveOpen(true)
                } else {
                  reject.mutate({ target })
                }
              }}
            >
              {record.status === "legacy" ? "Remove match" : "Reject"}
            </Button>
          )}
          {record.status === "legacy" &&
            !record.coverage_verified_at &&
            !record.coverage_unverifiable &&
            isAdmin && (
              <Button
                size="sm"
                disabled={
                  busy ||
                  !record.matched_attendee_id ||
                  !record.original_pdf_sha256
                }
                onClick={() => {
                  if (
                    !record.matched_attendee_id ||
                    !record.original_pdf_sha256
                  )
                    return
                  setReview({
                    expected_attendee_id: record.matched_attendee_id,
                    expected_archive_sha256: record.original_pdf_sha256,
                    expected_approval_revision: record.approval_revision,
                    expected_cutoff_version_id:
                      record.current_cutoff_version_id ?? null,
                    attendeeName:
                      record.matched_attendee_name ?? "this attendee",
                  })
                  setApproveOpen(true)
                }}
              >
                Approve coverage
              </Button>
            )}
          {record.status === "legacy" &&
            !record.coverage_verified_at &&
            !record.coverage_unverifiable &&
            !record.original_pdf_sha256 && (
              <span className="self-center text-sm text-muted-foreground">
                Import the original PDF to approve coverage.
              </span>
            )}
          {record.status === "legacy" && !record.coverage_unverifiable && (
            <Button
              variant="outline"
              size="sm"
              disabled={busy}
              onClick={onPick}
            >
              Change match
            </Button>
          )}
        </div>
        <Dialog
          open={approveOpen}
          onOpenChange={(open) => {
            setApproveOpen(open)
            if (!open) {
              setChecked(false)
              setReview(null)
            }
          }}
        >
          <DialogContent>
            <DialogHeader>
              <DialogTitle>Approve coverage?</DialogTitle>
              <DialogDescription>
                This makes the SmartWaiver record count as a waiver for{" "}
                {review?.attendeeName ?? "this attendee"} at entry. It is not a
                new signature. Approve only after you have downloaded and
                checked the original PDF.
              </DialogDescription>
            </DialogHeader>
            <div className="space-y-2 text-sm">
              {source}
              {pending && (
                <p>
                  SmartWaiver has not confirmed ownership of this email. Check
                  the attendee’s identity before approving.
                </p>
              )}
              <p>Signed {signed}</p>
            </div>
            <div className="flex items-start gap-3">
              <Checkbox
                id={`approve-${record.id}`}
                checked={checked}
                onCheckedChange={(value) => setChecked(value === true)}
                className="mt-0.5"
              />
              <Label
                htmlFor={`approve-${record.id}`}
                className="font-normal leading-snug"
              >
                I checked the original PDF and it belongs to this attendee.
              </Label>
            </div>
            <DialogFooter>
              <Button variant="outline" onClick={() => setApproveOpen(false)}>
                Cancel
              </Button>
              <LoadingButton
                loading={approve.isPending}
                disabled={!checked || !review}
                onClick={() => approve.mutate()}
              >
                Approve coverage
              </LoadingButton>
            </DialogFooter>
          </DialogContent>
        </Dialog>
        <Dialog
          open={removeOpen}
          onOpenChange={(open) => {
            setRemoveOpen(open)
            if (!open) {
              setReason("")
              setRemoveTarget(null)
            }
          }}
        >
          <DialogContent>
            <DialogHeader>
              <DialogTitle>Remove this match?</DialogTitle>
              <DialogDescription>
                The approved coverage for this record can't be verified.
                Removing the match is recorded in the audit log with your
                reason.
              </DialogDescription>
            </DialogHeader>
            <Label htmlFor={`remove-reason-${record.id}`}>Reason</Label>
            <Textarea
              id={`remove-reason-${record.id}`}
              value={reason}
              maxLength={1000}
              onChange={(event) => setReason(event.target.value)}
            />
            <DialogFooter>
              <Button variant="outline" onClick={() => setRemoveOpen(false)}>
                Cancel
              </Button>
              <LoadingButton
                variant="destructive"
                loading={reject.isPending}
                disabled={!reason.trim() || !removeTarget}
                onClick={() => {
                  if (removeTarget) {
                    reject.mutate({
                      target: removeTarget,
                      reason: reason.trim(),
                    })
                  }
                }}
              >
                Remove match
              </LoadingButton>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      </CardContent>
    </Card>
  )
}

type RejectTarget = {
  expected_attendee_id: string | null
  expected_approval_revision: string
}

function PickAttendeeDialog({
  popupId,
  record,
  onClose,
}: {
  popupId: string
  record: LegacyRecord
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const [search, setSearch] = useState("")
  const [picked, setPicked] = useState<{ id: string; name: string } | null>(
    null,
  )

  const { data } = useQuery({
    queryKey: ["waiver-legacy-attendees", popupId, search],
    queryFn: () =>
      WaiversService.searchLegacyAttendees({
        popupId,
        requestBody: { search, limit: 10 },
      }),
    enabled: search.trim().length >= 2,
  })

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["waiver-legacy"] })
    queryClient.invalidateQueries({ queryKey: ["waiver-roster"] })
  }
  const match = useMutation({
    mutationFn: (attendeeId: string) =>
      WaiversService.matchLegacyWaiver({
        popupId,
        recordId: record.id,
        requestBody: {
          attendee_id: attendeeId,
          expected_attendee_id: record.matched_attendee_id ?? null,
          expected_approval_revision: record.approval_revision,
        },
      }),
    onSuccess: () => {
      showSuccessToast("Match saved")
      refresh()
      onClose()
    },
    onError: (error) => {
      if (conflictCode(error) === "review_changed") {
        showErrorToast(
          "This record changed while you were reviewing. Review it again.",
        )
        refresh()
        onClose()
        return
      }
      createErrorHandler(showErrorToast)(error as ApiError)
    },
  })

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Match to an attendee</DialogTitle>
          <DialogDescription>
            Pick the attendee this SmartWaiver record belongs to. This only sets
            who it belongs to; you still need to approve coverage.
          </DialogDescription>
        </DialogHeader>
        <Input
          aria-label="Search attendees"
          placeholder="Search by name..."
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />
        <ul className="max-h-60 divide-y overflow-y-auto rounded-md border">
          {data?.map((attendee) => (
            <li key={attendee.attendee_id}>
              <button
                type="button"
                className={`flex w-full items-center justify-between px-3 py-2 text-left text-sm hover:bg-accent ${
                  picked?.id === attendee.attendee_id ? "bg-accent" : ""
                }`}
                onClick={() =>
                  setPicked({ id: attendee.attendee_id, name: attendee.name })
                }
              >
                <span>{attendee.name}</span>
              </button>
            </li>
          ))}
        </ul>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <LoadingButton
            loading={match.isPending}
            disabled={!picked}
            onClick={() => picked && match.mutate(picked.id)}
          >
            {picked ? `Match to ${picked.name}` : "Match"}
          </LoadingButton>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
