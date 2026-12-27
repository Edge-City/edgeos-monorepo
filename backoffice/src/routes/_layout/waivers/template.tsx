import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { createFileRoute } from "@tanstack/react-router"
import { ArrowDown, ArrowUp, FileSignature, Plus, Trash2 } from "lucide-react"
import { useEffect, useMemo, useState } from "react"

import {
  type ApiError,
  type WaiverContent,
  type WaiverSettings,
  WaiversService,
  type WaiverTemplatePublic,
  type WaiverVersionPublic,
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
import { Skeleton } from "@/components/ui/skeleton"
import { Switch } from "@/components/ui/switch"
import { Textarea } from "@/components/ui/textarea"
import {
  apiStatus,
  conflictCode,
  formatDateTime,
} from "@/components/waivers/common"
import { WaiversSubNav } from "@/components/waivers/SubNav"
import { WaiverDocument } from "@/components/waivers/WaiverDocument"
import { useWorkspace } from "@/contexts/WorkspaceContext"
import useAuth from "@/hooks/useAuth"
import useCustomToast from "@/hooks/useCustomToast"
import { createErrorHandler } from "@/utils"

export const Route = createFileRoute("/_layout/waivers/template")({
  component: TemplatePage,
  head: () => ({ meta: [{ title: "Waiver template - EdgeOS" }] }),
})

type Form = { content: WaiverContent; settings: Required<WaiverSettings> }

const newId = (prefix: string) =>
  `${prefix}-${Math.random().toString(36).slice(2, 10)}`

function blankForm(): Form {
  return {
    content: {
      title: "",
      intro: "",
      clauses: [{ id: newId("clause"), heading: "", body: "" }],
      closing: "",
      esign_notice: "",
      guardian_notice: "",
      photo_prompt: null,
      required_acknowledgments: [],
      pending_counsel_review: true,
    },
    settings: {
      majority_age: 18,
      require_child_signature: false,
      photo_consent_enabled: false,
    },
  }
}

function formFromTemplate(template: WaiverTemplatePublic): Form {
  return {
    content: {
      ...template.draft_content,
      required_acknowledgments:
        template.draft_content.required_acknowledgments ?? [],
    },
    settings: {
      majority_age: template.majority_age,
      require_child_signature: template.require_child_signature,
      photo_consent_enabled: template.photo_consent_enabled,
    },
  }
}

function payload(form: Form) {
  return {
    content: {
      ...form.content,
      photo_prompt: form.content.photo_prompt?.trim()
        ? form.content.photo_prompt
        : null,
    },
    settings: form.settings,
  }
}

function TemplatePage() {
  const { isContextReady, selectedPopupId } = useWorkspace()
  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Waiver template</h1>
        <p className="text-muted-foreground">
          Edit the draft, then publish it as a new version
        </p>
      </div>
      <WaiversSubNav active="template" />
      {!isContextReady || !selectedPopupId ? (
        <WorkspaceAlert resource="the waiver template" />
      ) : (
        <QueryErrorBoundary>
          <Editor popupId={selectedPopupId} />
        </QueryErrorBoundary>
      )}
    </div>
  )
}

function Editor({ popupId }: { popupId: string }) {
  const { isAdmin } = useAuth()
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const readOnly = !isAdmin

  const {
    data: template,
    error,
    isLoading,
  } = useQuery({
    queryKey: ["waiver-template", popupId],
    queryFn: () => WaiversService.readWaiverTemplate({ popupId }),
    retry: (count, err) => apiStatus(err) !== 404 && count < 2,
  })

  const [form, setForm] = useState<Form | null>(null)
  const [baseline, setBaseline] = useState("")
  const [publishOpen, setPublishOpen] = useState(false)

  // Load the saved draft into the editor; keep local edits across refetches.
  useEffect(() => {
    if (!template) return
    const next = formFromTemplate(template)
    setForm(next)
    setBaseline(JSON.stringify(payload(next)))
  }, [template])

  const dirty = form !== null && JSON.stringify(payload(form)) !== baseline

  const save = useMutation({
    mutationFn: (current: Form) =>
      template
        ? WaiversService.updateWaiverTemplate({
            popupId,
            requestBody: payload(current),
          })
        : WaiversService.createWaiverTemplate({
            popupId,
            requestBody: payload(current),
          }),
    onSuccess: (saved) => {
      showSuccessToast("Draft saved")
      queryClient.setQueryData(["waiver-template", popupId], saved)
    },
    onError: createErrorHandler(showErrorToast),
  })

  if (isLoading) return <Skeleton className="h-96 w-full" />

  if (apiStatus(error) === 404 && !form) {
    return (
      <EmptyState
        icon={FileSignature}
        title="No waiver template yet"
        description={
          isAdmin
            ? "Start a draft. Nothing is shown to attendees until you publish it."
            : "An admin hasn't started the waiver template for this gathering."
        }
        action={
          isAdmin ? (
            <Button
              onClick={() => {
                const blank = blankForm()
                setForm(blank)
                setBaseline("")
              }}
            >
              Start a draft
            </Button>
          ) : undefined
        }
      />
    )
  }
  if (!form) {
    return (
      <p className="text-sm text-destructive">Could not load the template.</p>
    )
  }

  const { content, settings } = form
  const setContent = (patch: Partial<WaiverContent>) =>
    setForm({ ...form, content: { ...content, ...patch } })
  const setSettings = (patch: Partial<Form["settings"]>) =>
    setForm({ ...form, settings: { ...settings, ...patch } })

  const clauses = content.clauses
  const moveClause = (index: number, delta: number) => {
    const next = [...clauses]
    const [item] = next.splice(index, 1)
    next.splice(index + delta, 0, item)
    setContent({ clauses: next })
  }
  const acks = content.required_acknowledgments ?? []

  return (
    <div className="grid gap-6 lg:grid-cols-[1fr_20rem]">
      <div className="space-y-6">
        {readOnly && (
          <Alert>
            <AlertTitle>Read only</AlertTitle>
            <AlertDescription>
              Only admins can edit or publish the waiver.
            </AlertDescription>
          </Alert>
        )}

        <Card>
          <CardHeader>
            <CardTitle>Text</CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="space-y-2">
              <Label htmlFor="waiver-title">Title</Label>
              <Input
                id="waiver-title"
                value={content.title}
                disabled={readOnly}
                onChange={(event) => setContent({ title: event.target.value })}
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="waiver-intro">Introduction</Label>
              <Textarea
                id="waiver-intro"
                rows={4}
                value={content.intro}
                disabled={readOnly}
                onChange={(event) => setContent({ intro: event.target.value })}
              />
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="flex-row items-center justify-between">
            <CardTitle>Clauses</CardTitle>
            {!readOnly && (
              <Button
                variant="outline"
                size="sm"
                onClick={() =>
                  setContent({
                    clauses: [
                      ...clauses,
                      { id: newId("clause"), heading: "", body: "" },
                    ],
                  })
                }
              >
                <Plus className="mr-2 h-4 w-4" />
                Add clause
              </Button>
            )}
          </CardHeader>
          <CardContent className="space-y-4">
            {clauses.map((clause, index) => (
              <div key={clause.id} className="space-y-3 rounded-md border p-4">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-sm font-medium text-muted-foreground">
                    Clause {index + 1}
                  </span>
                  {!readOnly && (
                    <div className="flex gap-1">
                      <Button
                        variant="ghost"
                        size="icon"
                        aria-label="Move clause up"
                        disabled={index === 0}
                        onClick={() => moveClause(index, -1)}
                      >
                        <ArrowUp className="h-4 w-4" />
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        aria-label="Move clause down"
                        disabled={index === clauses.length - 1}
                        onClick={() => moveClause(index, 1)}
                      >
                        <ArrowDown className="h-4 w-4" />
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        aria-label="Remove clause"
                        disabled={clauses.length === 1}
                        onClick={() =>
                          setContent({
                            clauses: clauses.filter((_, i) => i !== index),
                          })
                        }
                      >
                        <Trash2 className="h-4 w-4" />
                      </Button>
                    </div>
                  )}
                </div>
                <Input
                  aria-label={`Clause ${index + 1} heading`}
                  placeholder="Heading"
                  value={clause.heading}
                  disabled={readOnly}
                  onChange={(event) =>
                    setContent({
                      clauses: clauses.map((item, i) =>
                        i === index
                          ? { ...item, heading: event.target.value }
                          : item,
                      ),
                    })
                  }
                />
                <Textarea
                  aria-label={`Clause ${index + 1} text`}
                  placeholder="Text"
                  rows={4}
                  value={clause.body}
                  disabled={readOnly}
                  onChange={(event) =>
                    setContent({
                      clauses: clauses.map((item, i) =>
                        i === index
                          ? { ...item, body: event.target.value }
                          : item,
                      ),
                    })
                  }
                />
              </div>
            ))}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Closing and notices</CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
            {(
              [
                ["closing", "Closing", content.closing],
                [
                  "esign_notice",
                  "Electronic signature notice",
                  content.esign_notice,
                ],
                [
                  "guardian_notice",
                  "Parent or guardian notice",
                  content.guardian_notice,
                ],
              ] as const
            ).map(([key, label, value]) => (
              <div key={key} className="space-y-2">
                <Label htmlFor={`waiver-${key}`}>{label}</Label>
                <Textarea
                  id={`waiver-${key}`}
                  rows={3}
                  value={value}
                  disabled={readOnly}
                  onChange={(event) =>
                    setContent({ [key]: event.target.value })
                  }
                />
              </div>
            ))}
            <div className="space-y-2">
              <Label htmlFor="waiver-photo">Photo question</Label>
              <Textarea
                id="waiver-photo"
                rows={2}
                value={content.photo_prompt ?? ""}
                disabled={readOnly}
                onChange={(event) =>
                  setContent({ photo_prompt: event.target.value })
                }
              />
              <p className="text-xs text-muted-foreground">
                Shown only when photo consent is turned on below.
              </p>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="flex-row items-center justify-between">
            <CardTitle>Required acknowledgments</CardTitle>
            {!readOnly && (
              <Button
                variant="outline"
                size="sm"
                onClick={() =>
                  setContent({
                    required_acknowledgments: [
                      ...acks,
                      { id: newId("ack"), text: "" },
                    ],
                  })
                }
              >
                <Plus className="mr-2 h-4 w-4" />
                Add acknowledgment
              </Button>
            )}
          </CardHeader>
          <CardContent className="space-y-3">
            {acks.length === 0 && (
              <p className="text-sm text-muted-foreground">
                None. Each acknowledgment is a separate checkbox the signer must
                tick.
              </p>
            )}
            {acks.map((ack, index) => (
              <div key={ack.id} className="flex items-start gap-2">
                <Textarea
                  aria-label={`Acknowledgment ${index + 1}`}
                  rows={2}
                  value={ack.text}
                  disabled={readOnly}
                  onChange={(event) =>
                    setContent({
                      required_acknowledgments: acks.map((item, i) =>
                        i === index
                          ? { ...item, text: event.target.value }
                          : item,
                      ),
                    })
                  }
                />
                {!readOnly && (
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label="Remove acknowledgment"
                    onClick={() =>
                      setContent({
                        required_acknowledgments: acks.filter(
                          (_, i) => i !== index,
                        ),
                      })
                    }
                  >
                    <Trash2 className="h-4 w-4" />
                  </Button>
                )}
              </div>
            ))}
          </CardContent>
        </Card>
      </div>

      <aside className="space-y-6 lg:sticky lg:top-4 lg:self-start">
        <Card>
          <CardHeader>
            <CardTitle>Status</CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="flex flex-wrap gap-2">
              {template?.current_published_version_id ? (
                <Badge variant="secondary">Published</Badge>
              ) : (
                <Badge variant="outline">Not published</Badge>
              )}
              {dirty && <Badge variant="outline">Unsaved changes</Badge>}
              {content.pending_counsel_review && (
                <Badge className="border-transparent bg-warning-soft text-warning">
                  Pending counsel review
                </Badge>
              )}
            </div>
            <div className="flex items-start justify-between gap-3">
              <Label htmlFor="waiver-counsel" className="leading-snug">
                Pending counsel review
                <span className="block text-xs font-normal text-muted-foreground">
                  Marks the waiver and its PDFs until a lawyer signs off.
                </span>
              </Label>
              <Switch
                id="waiver-counsel"
                checked={content.pending_counsel_review ?? false}
                disabled={readOnly}
                onCheckedChange={(checked) =>
                  setContent({ pending_counsel_review: checked })
                }
              />
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Settings</CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="space-y-2">
              <Label htmlFor="waiver-majority">Age of majority</Label>
              <Input
                id="waiver-majority"
                type="number"
                min={13}
                max={25}
                value={settings.majority_age}
                disabled={readOnly}
                onChange={(event) =>
                  setSettings({ majority_age: Number(event.target.value) })
                }
              />
              <p className="text-xs text-muted-foreground">
                People younger than this are signed for by a parent or guardian.
              </p>
            </div>
            <div className="flex items-center gap-3">
              <Checkbox
                id="waiver-child-sig"
                checked={settings.require_child_signature}
                disabled={readOnly}
                onCheckedChange={(checked) =>
                  setSettings({ require_child_signature: checked === true })
                }
              />
              <Label htmlFor="waiver-child-sig">Require child signature</Label>
            </div>
            <div className="flex items-center gap-3">
              <Checkbox
                id="waiver-photo-consent"
                checked={settings.photo_consent_enabled}
                disabled={readOnly}
                onCheckedChange={(checked) =>
                  setSettings({ photo_consent_enabled: checked === true })
                }
              />
              <Label htmlFor="waiver-photo-consent">
                Ask for photo consent
              </Label>
            </div>
          </CardContent>
        </Card>

        {!readOnly && (
          <div className="flex flex-col gap-2">
            <LoadingButton
              loading={save.isPending}
              disabled={!dirty}
              onClick={() => save.mutate(form)}
            >
              Save draft
            </LoadingButton>
            <Button
              variant="outline"
              disabled={dirty || !template}
              onClick={() => setPublishOpen(true)}
            >
              Publish
            </Button>
            {dirty && (
              <p className="text-xs text-muted-foreground">
                Save the draft before publishing.
              </p>
            )}
          </div>
        )}

        <Versions popupId={popupId} />
      </aside>

      {publishOpen && template && (
        <PublishDialog
          popupId={popupId}
          expectedDraftSha256={template.draft_sha256}
          onClose={() => setPublishOpen(false)}
        />
      )}
    </div>
  )
}

function PublishDialog({
  popupId,
  expectedDraftSha256,
  onClose,
}: {
  popupId: string
  expectedDraftSha256: string
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const [resign, setResign] = useState<boolean | null>(null)
  const [reviewedDraftSha256] = useState(expectedDraftSha256)
  const [conflict, setConflict] = useState<"changed" | "unchanged" | null>(null)

  // A 409 carries a machine-readable code: the draft moved since this dialog
  // opened, or the draft equals the live version while "Everyone signs again"
  // was chosen.
  const explainConflict = (error: unknown) => {
    const code = conflictCode(error)
    if (code === "resign_unchanged") setConflict("unchanged")
    else setConflict("changed")
  }

  const publish = useMutation({
    mutationFn: () =>
      WaiversService.publishWaiverVersion({
        popupId,
        requestBody: {
          expected_draft_sha256: reviewedDraftSha256,
          requires_resign: resign === true,
        },
      }),
    onSuccess: (version) => {
      showSuccessToast(`Version ${version.version_number} published`)
      queryClient.invalidateQueries({ queryKey: ["waiver-template", popupId] })
      queryClient.invalidateQueries({ queryKey: ["waiver-versions", popupId] })
      queryClient.invalidateQueries({ queryKey: ["waiver-roster"] })
      onClose()
    },
    onError: (error) => {
      if (apiStatus(error) === 409) {
        explainConflict(error)
        return
      }
      createErrorHandler(showErrorToast)(error as ApiError)
    },
  })

  const options = [
    {
      value: false,
      title: "Keep existing signatures",
      text: "People who already signed stay signed. New signers see the new text.",
    },
    {
      value: true,
      title: "Everyone signs again",
      text: "Earlier signatures stop counting. Everyone shows as outdated until they sign the new version.",
    },
  ]

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Publish this draft?</DialogTitle>
          <DialogDescription>
            Published versions can't be edited. To change the text later,
            publish a new version.
          </DialogDescription>
        </DialogHeader>
        <div
          className="space-y-3"
          role="radiogroup"
          aria-label="Existing signatures"
        >
          {options.map((option) => (
            <label
              key={String(option.value)}
              className={`flex cursor-pointer items-start gap-3 rounded-md border p-3 ${
                resign === option.value
                  ? "border-primary bg-accent"
                  : "hover:bg-accent"
              }`}
            >
              <input
                type="radio"
                name="waiver-resign"
                className="mt-1"
                checked={resign === option.value}
                onChange={() => {
                  setResign(option.value)
                  if (conflict === "unchanged") setConflict(null)
                }}
              />
              <span>
                <span className="block text-sm font-medium">
                  {option.title}
                </span>
                <span className="block text-sm text-muted-foreground">
                  {option.text}
                </span>
              </span>
            </label>
          ))}
        </div>
        {conflict === "changed" && (
          <Alert variant="destructive">
            <AlertTitle>Draft changed</AlertTitle>
            <AlertDescription>
              Someone else changed the draft. Reload before publishing.
            </AlertDescription>
          </Alert>
        )}
        {conflict === "unchanged" && (
          <Alert>
            <AlertTitle>Nothing changed</AlertTitle>
            <AlertDescription>
              This draft is the same as the published version, so nothing was
              published and no one was asked to sign again. Change the waiver
              first, or choose "Keep existing signatures".
            </AlertDescription>
          </Alert>
        )}
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          {conflict === "changed" ? (
            <Button
              onClick={() => {
                queryClient.invalidateQueries({
                  queryKey: ["waiver-template", popupId],
                })
                onClose()
              }}
            >
              Reload draft
            </Button>
          ) : (
            <LoadingButton
              loading={publish.isPending}
              disabled={resign === null}
              onClick={() => {
                setConflict(null)
                publish.mutate()
              }}
            >
              Publish
            </LoadingButton>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function Versions({ popupId }: { popupId: string }) {
  const [open, setOpen] = useState<WaiverVersionPublic | null>(null)
  const { data, isLoading } = useQuery({
    queryKey: ["waiver-versions", popupId],
    queryFn: () => WaiversService.listWaiverVersions({ popupId, limit: 50 }),
  })
  const versions = useMemo(() => data ?? [], [data])

  return (
    <Card>
      <CardHeader>
        <CardTitle>Versions</CardTitle>
      </CardHeader>
      <CardContent>
        {isLoading && <Skeleton className="h-16 w-full" />}
        {!isLoading && versions.length === 0 && (
          <p className="text-sm text-muted-foreground">
            Nothing published yet.
          </p>
        )}
        <ul className="divide-y">
          {versions.map((version) => (
            <li key={version.id}>
              <button
                type="button"
                className="w-full space-y-1 py-3 text-left hover:bg-accent/50"
                onClick={() => setOpen(version)}
              >
                <span className="flex items-center justify-between text-sm font-medium">
                  Version {version.version_number}
                  {version.requires_resign && (
                    <Badge variant="outline">Everyone re-signed</Badge>
                  )}
                </span>
                <span className="block text-xs text-muted-foreground">
                  {formatDateTime(version.published_at)}
                </span>
                <span className="block break-all font-mono text-[10px] text-muted-foreground">
                  {version.content_sha256}
                </span>
              </button>
            </li>
          ))}
        </ul>
      </CardContent>
      <Dialog open={!!open} onOpenChange={(value) => !value && setOpen(null)}>
        <DialogContent className="max-h-[90vh] max-w-3xl overflow-y-auto">
          <DialogHeader>
            <DialogTitle>Version {open?.version_number}</DialogTitle>
            <DialogDescription className="break-all font-mono text-xs">
              {open?.content_sha256}
            </DialogDescription>
          </DialogHeader>
          {open && <WaiverDocument version={open} />}
        </DialogContent>
      </Dialog>
    </Card>
  )
}
