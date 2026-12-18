import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query"
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router"
import type { ColumnDef } from "@tanstack/react-table"
import {
  Download,
  EllipsisVertical,
  FileSignature,
  History,
  Send,
} from "lucide-react"
import { useState } from "react"

import {
  AttendeeCategoriesService,
  PopupsService,
  type WaiverReminderOutcome,
  type WaiverRosterEntry,
  type WaiverRosterSearch,
  type WaiverStatus,
  WaiversService,
} from "@/client"
import { DataTable } from "@/components/Common/DataTable"
import { EmptyState } from "@/components/Common/EmptyState"
import { QueryErrorBoundary } from "@/components/Common/QueryErrorBoundary"
import { WorkspaceAlert } from "@/components/Common/WorkspaceAlert"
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
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { LoadingButton } from "@/components/ui/loading-button"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import {
  formatDateTime,
  ROLE_CANNOT_READ_ROSTER,
  STATUS_LABELS,
  StatusBadge,
  saveBlob,
  type WaiverStatusKey,
} from "@/components/waivers/common"
import { SignatureDrawer } from "@/components/waivers/SignatureDrawer"
import { WaiversSubNav } from "@/components/waivers/SubNav"
import { useWorkspace } from "@/contexts/WorkspaceContext"
import useAuth from "@/hooks/useAuth"
import useCustomToast from "@/hooks/useCustomToast"
import {
  type TableSearchParams,
  useTableSearchParams,
  validateTableSearch,
} from "@/hooks/useTableSearchParams"
import { createErrorHandler } from "@/utils"

type WaiversSearch = TableSearchParams & {
  status?: WaiverStatusKey
  required?: "yes" | "no"
  category?: string
  minor?: "yes" | "no"
}

const STATUSES: WaiverStatusKey[] = [
  "signed",
  "missing",
  "outdated",
  "legacy",
  "unverifiable",
]

export const Route = createFileRoute("/_layout/waivers/")({
  component: WaiversPage,
  validateSearch: (raw: Record<string, unknown>): WaiversSearch => ({
    ...validateTableSearch({ ...raw, search: undefined }),
    ...(STATUSES.includes(raw.status as WaiverStatusKey)
      ? { status: raw.status as WaiverStatusKey }
      : {}),
    ...(raw.required === "yes" || raw.required === "no"
      ? { required: raw.required }
      : {}),
    ...(typeof raw.category === "string" &&
    raw.category.length > 0 &&
    raw.category.length <= 64
      ? { category: raw.category }
      : {}),
    ...(raw.minor === "yes" || raw.minor === "no" ? { minor: raw.minor } : {}),
  }),
  head: () => ({ meta: [{ title: "Waivers - EdgeOS" }] }),
})

function requiredParam(value: WaiversSearch["required"]) {
  return value === "yes" ? true : value === "no" ? false : undefined
}

const REMINDER_RESULT_TEXT: Record<WaiverReminderOutcome["result"], string> = {
  sent: "Reminder sent",
  not_required: "A waiver is not required for this attendee",
  recently_sent: "A reminder was sent in the last 24 hours",
  no_email: "This attendee has no email address",
  not_sent: "The reminder could not be sent",
}

function WaiversPage() {
  const { isContextReady, selectedPopupId } = useWorkspace()
  const { user, isOperatorOrAbove } = useAuth()

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Waivers</h1>
        <p className="text-muted-foreground">
          Who has signed, who still needs to, and reminders
        </p>
      </div>
      <WaiversSubNav active="roster" />
      {!isContextReady || !selectedPopupId ? (
        <WorkspaceAlert resource="waivers" />
      ) : user?.role === ROLE_CANNOT_READ_ROSTER ? (
        <EmptyState
          icon={FileSignature}
          title="Roster not available"
          description="Your role can sign waivers at the door but can't see the roster."
          action={
            <Button asChild>
              <Link to="/waiver-kiosk">Open the waiver kiosk</Link>
            </Button>
          }
        />
      ) : (
        <QueryErrorBoundary>
          <Roster popupId={selectedPopupId} canAct={isOperatorOrAbove} />
        </QueryErrorBoundary>
      )}
    </div>
  )
}

function DisabledState({ popupId }: { popupId: string }) {
  const { isAdmin } = useAuth()
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const enable = useMutation({
    mutationFn: () =>
      PopupsService.updatePopup({
        popupId,
        requestBody: { waivers_enabled: true },
      }),
    onSuccess: () => {
      showSuccessToast("Waivers turned on")
      queryClient.invalidateQueries({ queryKey: ["waiver-config"] })
      queryClient.invalidateQueries({ queryKey: ["waiver-roster"] })
      queryClient.invalidateQueries({ queryKey: ["popups"] })
    },
    onError: createErrorHandler(showErrorToast),
  })

  return (
    <EmptyState
      icon={FileSignature}
      title="Waivers are turned off"
      description={
        isAdmin
          ? "Turn waivers on for this gathering to start collecting signatures. You can prepare the template first."
          : "Waivers are turned off for this gathering. Ask an admin to turn them on."
      }
      action={
        isAdmin ? (
          <div className="flex gap-2">
            <LoadingButton
              loading={enable.isPending}
              onClick={() => enable.mutate()}
            >
              Turn on waivers
            </LoadingButton>
            <Button asChild variant="outline">
              <Link to="/waivers/template">Edit template</Link>
            </Button>
          </div>
        ) : undefined
      }
    />
  )
}

async function exportRosterCsv(
  popupId: string,
  filters: Omit<WaiverRosterSearch, "limit" | "offset">,
) {
  const limit = 200
  const rows: string[] = []
  let header = ""
  for (let offset = 0; ; offset += limit) {
    const text = await WaiversService.exportWaiverRoster({
      popupId,
      requestBody: { ...filters, limit, offset },
    })
    const [head, ...lines] = text
      .split(/\r?\n/)
      .filter((line) => line.length > 0)
    header = head
    rows.push(...lines)
    if (lines.length < limit) break
  }
  saveBlob(
    new Blob([[header, ...rows].join("\r\n"), "\r\n"], {
      type: "text/csv;charset=utf-8",
    }),
    "waiver-roster.csv",
  )
}

function Roster({ popupId, canAct }: { popupId: string; canAct: boolean }) {
  const { isAdmin } = useAuth()
  const navigate = useNavigate()
  const searchParams = Route.useSearch()
  const { pagination, setPagination } = useTableSearchParams(
    searchParams,
    "/waivers",
  )
  // Free-text search is kept out of the URL and browser history: names and
  // emails must not leak into history, logs or shared links.
  const [search, setSearchText] = useState("")
  const setSearch = (value: string) => {
    setSearchText(value)
    setPagination({ pageIndex: 0, pageSize: pagination.pageSize })
  }
  const { showSuccessToast, showErrorToast, showWarningToast } =
    useCustomToast()
  const queryClient = useQueryClient()
  const [drawerAttendee, setDrawerAttendee] = useState<{
    id: string
    name: string
  } | null>(null)
  const [bulkOpen, setBulkOpen] = useState(false)
  const [exporting, setExporting] = useState(false)

  const status = searchParams.status
  const required = requiredParam(searchParams.required)
  const category = searchParams.category
  const isMinor = requiredParam(searchParams.minor)

  const { data: categories } = useQuery({
    queryKey: ["waiver-roster-categories", popupId],
    queryFn: () =>
      AttendeeCategoriesService.listAttendeeCategories({ popupId }),
    retry: false,
  })
  const categoryKeys = [
    ...new Set([
      ...(categories?.results.map((item) => item.key) ?? []),
      ...(category ? [category] : []),
    ]),
  ]

  const { data: config } = useQuery({
    queryKey: ["waiver-config", popupId],
    queryFn: () => WaiversService.getWaiverConfig({ popupId }),
  })
  const enabled = config?.waivers_enabled === true

  const { data, isLoading } = useQuery({
    enabled,
    queryKey: [
      "waiver-roster",
      popupId,
      { page: pagination.pageIndex, size: pagination.pageSize },
      search,
      status,
      required,
      category,
      isMinor,
    ],
    queryFn: () =>
      WaiversService.searchWaiverRoster({
        popupId,
        requestBody: {
          limit: pagination.pageSize,
          offset: pagination.pageIndex * pagination.pageSize,
          search: search || undefined,
          status,
          required,
          category,
          is_minor: isMinor,
        },
      }),
    placeholderData: keepPreviousData,
  })

  const remind = useMutation({
    mutationFn: (attendeeId: string) =>
      WaiversService.remindWaiverAttendee({ popupId, attendeeId }),
    onSuccess: (outcome) => {
      if (outcome.result === "sent") showSuccessToast(REMINDER_RESULT_TEXT.sent)
      else showWarningToast(REMINDER_RESULT_TEXT[outcome.result])
      queryClient.invalidateQueries({ queryKey: ["waiver-roster"] })
    },
    onError: createErrorHandler(showErrorToast),
  })

  const setFilter = (patch: Partial<WaiversSearch>) =>
    navigate({
      to: "/waivers",
      search: (prev: Record<string, unknown>) => ({
        ...prev,
        ...patch,
        page: 0,
      }),
      replace: true,
    })

  if (!config) return <Skeleton className="h-64 w-full" />
  if (!enabled) return <DisabledState popupId={popupId} />
  if (isLoading || !data) return <Skeleton className="h-64 w-full" />

  const canRemind = (entry: WaiverRosterEntry) =>
    canAct &&
    entry.required &&
    (entry.status === "missing" || entry.status === "outdated")

  const columns: ColumnDef<WaiverRosterEntry>[] = [
    {
      id: "name",
      header: "Name",
      cell: ({ row }) => (
        <span className="font-medium">{row.original.name}</span>
      ),
    },
    {
      id: "category",
      header: "Category",
      cell: ({ row }) => (
        <span className="capitalize text-muted-foreground">
          {row.original.category ?? "—"}
        </span>
      ),
    },
    {
      id: "minor",
      header: "Minor",
      cell: ({ row }) =>
        row.original.is_minor === null ? (
          <span className="text-muted-foreground">—</span>
        ) : row.original.is_minor ? (
          <Badge variant="outline">Minor</Badge>
        ) : (
          <span className="text-muted-foreground">No</span>
        ),
    },
    {
      id: "email",
      header: "Email",
      cell: ({ row }) => (
        <span className="text-muted-foreground">
          {row.original.email ?? "—"}
        </span>
      ),
    },
    {
      id: "status",
      header: "Status",
      cell: ({ row }) => <StatusBadge status={row.original.status} />,
    },
    {
      id: "required",
      header: "Required",
      cell: ({ row }) =>
        row.original.required ? (
          <Badge variant="outline">Required</Badge>
        ) : (
          <span className="text-muted-foreground">Not required</span>
        ),
    },
    {
      id: "last_reminded_at",
      header: "Last reminder",
      cell: ({ row }) => (
        <span className="text-muted-foreground">
          {row.original.last_reminded_at
            ? formatDateTime(row.original.last_reminded_at)
            : "—"}
        </span>
      ),
    },
    ...(canAct
      ? [
          {
            id: "actions",
            header: () => <span className="sr-only">Actions</span>,
            cell: ({ row }: { row: { original: WaiverRosterEntry } }) => (
              <div className="flex justify-end">
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={`Actions for ${row.original.name}`}
                    >
                      <EllipsisVertical className="h-4 w-4" />
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end">
                    <DropdownMenuItem
                      onSelect={() =>
                        setDrawerAttendee({
                          id: row.original.attendee_id,
                          name: row.original.name,
                        })
                      }
                    >
                      <History className="mr-2 h-4 w-4" />
                      Signatures
                    </DropdownMenuItem>
                    {canRemind(row.original) && (
                      <DropdownMenuItem
                        disabled={remind.isPending}
                        onSelect={() => remind.mutate(row.original.attendee_id)}
                      >
                        <Send className="mr-2 h-4 w-4" />
                        Send reminder
                      </DropdownMenuItem>
                    )}
                  </DropdownMenuContent>
                </DropdownMenu>
              </div>
            ),
          } satisfies ColumnDef<WaiverRosterEntry>,
        ]
      : []),
  ]

  const filtersActive = !!(
    search ||
    status ||
    required !== undefined ||
    category ||
    isMinor !== undefined
  )

  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <Select
            value={status ?? "all"}
            onValueChange={(value) =>
              setFilter({
                status:
                  value === "all" ? undefined : (value as WaiverStatusKey),
              })
            }
          >
            <SelectTrigger className="w-40" aria-label="Filter by status">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All statuses</SelectItem>
              {STATUSES.map((value) => (
                <SelectItem key={value} value={value}>
                  {STATUS_LABELS[value]}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select
            value={searchParams.required ?? "all"}
            onValueChange={(value) =>
              setFilter({
                required: value === "all" ? undefined : (value as "yes" | "no"),
              })
            }
          >
            <SelectTrigger className="w-44" aria-label="Filter by requirement">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">Required or not</SelectItem>
              <SelectItem value="yes">Required only</SelectItem>
              <SelectItem value="no">Not required</SelectItem>
            </SelectContent>
          </Select>
          <Select
            value={category ?? "all"}
            onValueChange={(value) =>
              setFilter({ category: value === "all" ? undefined : value })
            }
          >
            <SelectTrigger className="w-44" aria-label="Filter by category">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All categories</SelectItem>
              {categoryKeys.map((key) => (
                <SelectItem key={key} value={key} className="capitalize">
                  {key}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select
            value={searchParams.minor ?? "all"}
            onValueChange={(value) =>
              setFilter({
                minor: value === "all" ? undefined : (value as "yes" | "no"),
              })
            }
          >
            <SelectTrigger className="w-40" aria-label="Filter by minor">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">Minor or not</SelectItem>
              <SelectItem value="yes">Minors only</SelectItem>
              <SelectItem value="no">Not minors</SelectItem>
            </SelectContent>
          </Select>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {canAct && (
            <Button variant="outline" onClick={() => setBulkOpen(true)}>
              <Send className="mr-2 h-4 w-4" />
              Remind everyone missing
            </Button>
          )}
          <Button
            variant="outline"
            disabled={exporting}
            onClick={async () => {
              setExporting(true)
              try {
                await exportRosterCsv(popupId, {
                  status,
                  required,
                  category,
                  is_minor: isMinor,
                  search: search || undefined,
                })
              } catch {
                showErrorToast("The export failed. Try again.")
              } finally {
                setExporting(false)
              }
            }}
          >
            <Download className="mr-2 h-4 w-4" />
            {exporting
              ? "Exporting..."
              : filtersActive
                ? "Export filtered CSV"
                : "Export CSV"}
          </Button>
        </div>
      </div>

      {status === "outdated" && (
        <p className="text-sm text-muted-foreground">
          Outdated means the attendee needs to sign again: they signed an
          earlier version that was replaced with a required re-sign, or signed
          before signatures were sealed.
        </p>
      )}

      {status === "unverifiable" && (
        <p className="text-sm text-muted-foreground">
          Needs staff review means a signature is on file but its seal can't be
          verified, so it doesn't count as cleared. Open Signatures to review
          it. An admin can void it with a reason, after which the person can
          sign again.
        </p>
      )}

      <DataTable
        columns={columns}
        data={data.results}
        searchPlaceholder="Search by name or email..."
        searchValue={search}
        onSearchChange={setSearch}
        onRowClick={
          canAct
            ? (row) =>
                setDrawerAttendee({ id: row.attendee_id, name: row.name })
            : undefined
        }
        serverPagination={{
          total: data.total,
          pagination,
          onPaginationChange: setPagination,
        }}
        emptyState={
          !filtersActive ? (
            <EmptyState
              icon={FileSignature}
              title="No attendees yet"
              description="Attendees with a ticket will appear here once they exist."
            />
          ) : undefined
        }
      />

      <SignatureDrawer
        popupId={popupId}
        attendee={drawerAttendee}
        canVoid={isAdmin}
        onClose={() => setDrawerAttendee(null)}
      />
      {bulkOpen && (
        <BulkRemindDialog
          popupId={popupId}
          onClose={() => setBulkOpen(false)}
        />
      )}
    </>
  )
}

const REMIND_STATUSES: WaiverStatus[] = ["missing", "outdated"]

function BulkRemindDialog({
  popupId,
  onClose,
}: {
  popupId: string
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const [summary, setSummary] = useState<Record<string, number> | null>(null)
  const [progress, setProgress] = useState<{
    done: number
    total: number
  } | null>(null)

  const { data: counts } = useQuery({
    queryKey: ["waiver-roster-counts", popupId],
    queryFn: async () => {
      const totals = await Promise.all(
        REMIND_STATUSES.map((status) =>
          WaiversService.searchWaiverRoster({
            popupId,
            requestBody: { status, required: true, limit: 1 },
          }).then((page) => page.total),
        ),
      )
      return totals.reduce((sum, value) => sum + value, 0)
    },
    gcTime: 0,
  })

  const run = useMutation({
    mutationFn: async () => {
      const outcomes: Record<string, number> = {}
      let done = 0
      for (const status of REMIND_STATUSES) {
        const ids: string[] = []
        for (let offset = 0; ; offset += 200) {
          const page = await WaiversService.searchWaiverRoster({
            popupId,
            requestBody: { status, required: true, limit: 200, offset },
          })
          ids.push(...page.results.map((entry) => entry.attendee_id))
          if (offset + 200 >= page.total) break
        }
        for (const attendeeId of ids) {
          const outcome = await WaiversService.remindWaiverAttendee({
            popupId,
            attendeeId,
          })
          outcomes[outcome.result] = (outcomes[outcome.result] ?? 0) + 1
          done += 1
          setProgress({ done, total: counts ?? done })
        }
      }
      return outcomes
    },
    onSuccess: (outcomes) => {
      setSummary(outcomes)
      queryClient.invalidateQueries({ queryKey: ["waiver-roster"] })
    },
  })

  return (
    <Dialog open onOpenChange={(open) => !open && !run.isPending && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Remind everyone missing</DialogTitle>
          <DialogDescription>
            Sends one email to each required attendee whose waiver is missing or
            outdated. People reminded in the last 24 hours are skipped.
          </DialogDescription>
        </DialogHeader>
        {summary ? (
          <ul className="space-y-1 text-sm">
            {Object.entries(summary).map(([result, count]) => (
              <li key={result}>
                {count} ·{" "}
                {
                  REMINDER_RESULT_TEXT[
                    result as WaiverReminderOutcome["result"]
                  ]
                }
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm">
            {counts === undefined
              ? "Counting..."
              : `${counts} attendee${counts === 1 ? "" : "s"} will be emailed.`}
            {progress && ` Sent ${progress.done} of ${progress.total}.`}
          </p>
        )}
        {run.isError && (
          <p role="alert" className="text-sm text-destructive">
            Something stopped the send. Some reminders may have gone out.
          </p>
        )}
        <DialogFooter>
          <Button variant="outline" disabled={run.isPending} onClick={onClose}>
            {summary ? "Close" : "Cancel"}
          </Button>
          {!summary && (
            <LoadingButton
              loading={run.isPending}
              disabled={!counts}
              onClick={() => run.mutate()}
            >
              Send reminders
            </LoadingButton>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
