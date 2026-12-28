import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Download, Mail, Upload } from "lucide-react"
import { useRef } from "react"
import {
  type ApiError,
  HumansService,
  type NewsletterStatus,
  type NewsletterUploadResult,
  TenantsService,
} from "@/client"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog"
import { Skeleton } from "@/components/ui/skeleton"
import useAuth from "@/hooks/useAuth"
import useCustomToast from "@/hooks/useCustomToast"
import { downloadCsv } from "@/lib/export"

const STATUS_KEY = ["newsletter-status"]

const UPLOAD_ERRORS: Record<string, string> = {
  invalid_csv:
    'The file must be a CSV with an "email" column of valid addresses.',
  empty_subscribers: "The file has no email addresses.",
  file_too_large: "The file is larger than 10 MB.",
}

function uploadErrorMessage(error: unknown): string {
  const body = (error as ApiError).body as
    | { detail?: { code?: string } }
    | undefined
  return UPLOAD_ERRORS[body?.detail?.code ?? ""] ?? "Couldn't upload the file."
}

function formatDate(value: string | null): string {
  if (!value) return "Not uploaded"
  return `Uploaded ${new Date(value).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  })}`
}

/** Why the portal's newsletter popup is off, or null when it is on. */
function popupOffReason(
  status: NewsletterStatus,
  hasNewsletterUrl: boolean,
): string | null {
  if (!hasNewsletterUrl) return "Add a Newsletter URL to the organization."
  if (!status.list_updated_at) return "Upload the subscriber list."
  if (!status.opt_outs_updated_at) return "Upload the opt-out list."
  if (!status.ready) return "The subscriber list is more than 14 days old."
  return null
}

function ListRow({
  title,
  count,
  updatedAt,
  uploadLabel,
  upload,
}: {
  title: string
  count: number
  updatedAt: string | null
  uploadLabel: string
  upload: (file: File) => Promise<NewsletterUploadResult>
}) {
  const inputRef = useRef<HTMLInputElement>(null)
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const mutation = useMutation({
    mutationFn: upload,
    onSuccess: ({ skipped, ...status }) => {
      queryClient.setQueryData(STATUS_KEY, status)
      showSuccessToast(
        skipped
          ? `${title} uploaded. Skipped ${skipped} invalid or blank ${skipped === 1 ? "row" : "rows"}.`
          : `${title} uploaded`,
      )
    },
    onError: (error) => showErrorToast(uploadErrorMessage(error)),
  })

  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div>
        <p className="text-sm font-medium">
          {title}: {count.toLocaleString("en-US")}
        </p>
        <p className="text-sm text-muted-foreground">{formatDate(updatedAt)}</p>
      </div>
      <input
        ref={inputRef}
        type="file"
        accept=".csv,text/csv"
        className="hidden"
        aria-label={uploadLabel}
        onChange={(e) => {
          const file = e.target.files?.[0]
          // Let the same file be picked again after a fix.
          e.target.value = ""
          if (file) mutation.mutate(file)
        }}
      />
      <Button
        variant="outline"
        size="sm"
        disabled={mutation.isPending}
        onClick={() => inputRef.current?.click()}
      >
        <Upload className="mr-2 h-4 w-4" />
        {mutation.isPending ? "Uploading..." : uploadLabel}
      </Button>
    </div>
  )
}

function NewsletterPanel({ tenantId }: { tenantId: string }) {
  const { showErrorToast } = useCustomToast()
  const status = useQuery({
    queryKey: STATUS_KEY,
    queryFn: () => HumansService.getNewsletterStatus(),
  })
  const tenant = useQuery({
    queryKey: ["tenants", tenantId],
    queryFn: () => TenantsService.getTenant({ tenantId }),
  })
  const download = useMutation({
    mutationFn: () => HumansService.exportNewsletterQueue(),
    // The generated type of a CSV response is unknown.
    onSuccess: (csv) => downloadCsv("newsletter-queue", csv as string),
    onError: () => showErrorToast("Couldn't download the queue."),
  })

  if (status.isError || tenant.isError) {
    return (
      <p role="alert" className="text-sm text-destructive">
        Couldn't load the newsletter status.
      </p>
    )
  }
  if (!status.data || !tenant.data) return <Skeleton className="h-40 w-full" />

  const data = status.data
  const offReason = popupOffReason(data, Boolean(tenant.data.newsletter_url))

  return (
    <div className="flex flex-col gap-5">
      <p className="text-sm">
        <span className="font-medium">Popup: {offReason ? "Off" : "On"}</span>
        {offReason && (
          <span className="text-muted-foreground"> · {offReason}</span>
        )}
      </p>
      <ListRow
        title="Subscribers"
        count={data.subscribers}
        updatedAt={data.list_updated_at}
        uploadLabel="Upload subscriber list"
        upload={(file) =>
          HumansService.uploadNewsletterSubscribers({ formData: { file } })
        }
      />
      <ListRow
        title="Opted out"
        count={data.opted_out}
        updatedAt={data.opt_outs_updated_at}
        uploadLabel="Upload opt-out list"
        upload={(file) =>
          HumansService.uploadNewsletterOptOuts({ formData: { file } })
        }
      />
      <div className="flex flex-wrap items-center justify-between gap-3 border-t pt-4">
        <p className="text-sm font-medium">
          To add in Substack: {data.queued.toLocaleString("en-US")}
        </p>
        <Button
          variant="outline"
          size="sm"
          disabled={download.isPending || data.queued === 0}
          onClick={() => download.mutate()}
        >
          <Download className="mr-2 h-4 w-4" />
          Download CSV
        </Button>
      </div>
    </div>
  )
}

/** Tenant-admin-only newsletter lists and signup queue. */
export function NewsletterDialog() {
  const { user } = useAuth()

  // The server allows tenant admins only (superadmins are rejected).
  if (user?.role !== "admin" || !user.tenant_id) return null

  return (
    <Dialog>
      <DialogTrigger asChild>
        <Button variant="outline">
          <Mail className="mr-2 h-4 w-4" />
          Newsletter
        </Button>
      </DialogTrigger>
      <DialogContent aria-describedby={undefined}>
        <DialogHeader>
          <DialogTitle>Newsletter</DialogTitle>
        </DialogHeader>
        <NewsletterPanel tenantId={user.tenant_id} />
      </DialogContent>
    </Dialog>
  )
}
