import { useQueryClient } from "@tanstack/react-query"
import { createFileRoute, Link } from "@tanstack/react-router"
import {
  CheckCircle2,
  Delete,
  Lock,
  Search,
  ShieldAlert,
  ShieldQuestion,
} from "lucide-react"
import { useCallback, useEffect, useRef, useState } from "react"

import {
  ApiError,
  AuthService,
  type KioskHandoff,
  PopupsService,
  type WaiverDoorStatus,
  type WaiverKioskAttendee,
  type WaiverSign,
  WaiversService,
  type WaiverVersionPublic,
} from "@/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { LoadingButton } from "@/components/ui/loading-button"
import { Skeleton } from "@/components/ui/skeleton"
import {
  conflictCode,
  StatusBadge,
  type WaiverStatusKey,
} from "@/components/waivers/common"
import { SigningForm } from "@/components/waivers/SigningForm"
import { kioskCredentials, removeStoredStaffSessions } from "@/lib/kiosk-auth"

export const Route = createFileRoute("/waiver-kiosk")({
  component: KioskPage,
  head: () => ({ meta: [{ title: "Waiver kiosk - EdgeOS" }] }),
})

// Mirrors the server: selection locks after two idle minutes (any search, door
// or handoff request restarts the clock) and a handoff grant lasts ten.
const IDLE_MS = 2 * 60 * 1000
const MIN_PIN = 6
const MAX_PIN = 12

const WAIT_MESSAGE = "Too many requests. Wait a minute, then try again."

type Session = {
  popupId: string
  popupName: string
  version: WaiverVersionPublic
}

type LockReason =
  | "idle"
  | "required"
  | "cancel"
  | "done"
  | "expired"
  | "unconfirmed"
  | "dob_locked"
  | "changed"

type Screen =
  | { kind: "search" }
  | { kind: "status"; attendee: WaiverDoorStatus }
  | { kind: "sign" }
  | { kind: "locked"; reason: LockReason; detail?: string }

/**
 * Best effort, one attempt, never awaited: spend the grant server-side while
 * the screen has already moved on. The grant is detached first so the page can
 * forget it at once; the request keeps its own copy until it settles.
 */
function cancelInBackground(popupId: string) {
  kioskCredentials.detachGrantForCancel()
  void WaiversService.cancelWaiverKioskHandoff({ popupId })
    .catch(() => undefined)
    .finally(() => kioskCredentials.clearCancel())
}

function statusOf(error: unknown): number | null {
  return error instanceof ApiError ? error.status : null
}

function serverMessage(error: unknown, fallback: string): string {
  if (!(error instanceof ApiError)) return fallback
  const body: unknown = error.body
  if (!body || typeof body !== "object" || !("detail" in body)) return fallback
  const detail = body.detail
  if (typeof detail === "string") return detail
  if (Array.isArray(detail)) {
    const first: unknown = detail[0]
    if (first && typeof first === "object" && "msg" in first) {
      return String(first.msg)
    }
  }
  if (detail && typeof detail === "object" && "message" in detail) {
    if (typeof detail.message === "string") return detail.message
  }
  return fallback
}

function Shell({
  title,
  children,
  action,
}: {
  title?: string
  children: React.ReactNode
  action?: React.ReactNode
}) {
  return (
    <div className="fixed inset-0 overflow-y-auto bg-background">
      <div className="mx-auto flex min-h-full w-full max-w-4xl flex-col gap-8 px-6 py-8">
        <header className="flex items-center justify-between gap-4">
          <div>
            <p className="text-sm text-muted-foreground">Waiver kiosk</p>
            {title && (
              <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
            )}
          </div>
          {action}
        </header>
        {children}
      </div>
    </div>
  )
}

function PinPad({
  title,
  hint,
  submitLabel,
  busy,
  error,
  onSubmit,
}: {
  title: string
  hint?: string
  submitLabel: string
  busy: boolean
  error: string | null
  onSubmit: (pin: string) => void
}) {
  const [pin, setPin] = useState("")
  const pinRef = useRef(pin)
  pinRef.current = pin

  const add = useCallback(
    (digit: string) =>
      setPin((value) => (value.length < MAX_PIN ? value + digit : value)),
    [],
  )
  const submit = useCallback(() => {
    const value = pinRef.current
    if (value.length < MIN_PIN || busy) return
    setPin("")
    onSubmit(value)
  }, [busy, onSubmit])

  // Hardware keyboards work too. Fields elsewhere on the page keep their keys.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null
      if (target?.matches("input, textarea")) return
      if (/^[0-9]$/.test(event.key)) add(event.key)
      else if (event.key === "Backspace") setPin((value) => value.slice(0, -1))
      else if (event.key === "Enter") submit()
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [add, submit])

  const keyClass = "h-20 text-3xl font-medium"

  return (
    <div className="mx-auto flex w-full max-w-sm flex-col items-center gap-6 py-8">
      <h2 className="text-center text-2xl font-semibold">{title}</h2>
      {hint && <p className="text-center text-muted-foreground">{hint}</p>}
      <div
        className="flex h-8 items-center gap-3"
        role="img"
        aria-label={`${pin.length} digits entered`}
      >
        {Array.from({ length: Math.max(MIN_PIN, pin.length) }, (_, index) => (
          <span
            key={index}
            className={
              index < pin.length
                ? "size-4 rounded-full bg-foreground"
                : "size-4 rounded-full border-2 border-muted-foreground/40"
            }
          />
        ))}
      </div>
      <div className="grid w-full grid-cols-3 gap-3">
        {["1", "2", "3", "4", "5", "6", "7", "8", "9"].map((digit) => (
          <Button
            key={digit}
            type="button"
            variant="outline"
            className={keyClass}
            onClick={() => add(digit)}
          >
            {digit}
          </Button>
        ))}
        <Button
          type="button"
          variant="outline"
          className="h-20 text-lg"
          onClick={() => setPin("")}
        >
          Clear
        </Button>
        <Button
          type="button"
          variant="outline"
          className={keyClass}
          onClick={() => add("0")}
        >
          0
        </Button>
        <Button
          type="button"
          variant="outline"
          className="h-20"
          aria-label="Delete last digit"
          onClick={() => setPin((value) => value.slice(0, -1))}
        >
          <Delete className="size-7" />
        </Button>
      </div>
      {error && (
        <p role="alert" className="text-center text-destructive">
          {error}
        </p>
      )}
      <LoadingButton
        type="button"
        className="h-16 w-full text-xl"
        loading={busy}
        disabled={pin.length < MIN_PIN}
        onClick={submit}
      >
        {submitLabel}
      </LoadingButton>
    </div>
  )
}

function KioskPage() {
  const [session, setSession] = useState<Session | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const queryClient = useQueryClient()

  // The kiosk never coexists with a staff session: whatever the browser held
  // is removed now, and cached staff data is dropped with it.
  useEffect(() => {
    // A fresh mount always starts at staff sign-in: nothing from an earlier
    // visit survives, and any late reply from it is stale.
    kioskCredentials.clearAll()
    removeStoredStaffSessions()
    queryClient.clear()
    // Nothing credential-like outlives the page; bumping the generation turns
    // every in-flight callback into a no-op.
    return () => kioskCredentials.clearAll()
  }, [queryClient])

  const end = useCallback((message: string) => {
    kioskCredentials.clearAll()
    setNotice(message)
    setSession(null)
  }, [])

  if (!session) {
    return (
      <SignIn
        notice={notice}
        onSession={(next) => {
          setNotice(null)
          setSession(next)
        }}
      />
    )
  }
  return <Active session={session} onEnd={end} />
}

type PopupChoice = { id: string; name: string; waivers_enabled?: boolean }

function SignIn({
  notice,
  onSession,
}: {
  notice: string | null
  onSession: (session: Session) => void
}) {
  const queryClient = useQueryClient()
  const [step, setStep] = useState<
    "email" | "code" | "popup" | "pin" | "confirm"
  >("email")
  const [email, setEmail] = useState("")
  const [code, setCode] = useState("")
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [popups, setPopups] = useState<PopupChoice[] | null>(null)
  const [popup, setPopup] = useState<PopupChoice | null>(null)
  const [firstPin, setFirstPin] = useState("")

  const backToStart = useCallback((message: string) => {
    kioskCredentials.clearAll()
    setPopups(null)
    setPopup(null)
    setFirstPin("")
    setCode("")
    setBusy(false)
    setStep("email")
    setError(message)
  }, [])

  useEffect(() => {
    if (step !== "popup" || popups) return
    const gen = kioskCredentials.generation()
    let cancelled = false
    PopupsService.listCheckInPopups({ limit: 100 })
      .then((page) => {
        if (!cancelled && kioskCredentials.isCurrent(gen)) {
          setPopups(page.results)
        }
      })
      .catch((err) => {
        if (cancelled || !kioskCredentials.isCurrent(gen)) return
        if (statusOf(err) === 401) {
          backToStart("Your sign-in ended. Sign in again.")
        } else {
          setPopups([])
          setError(serverMessage(err, "We couldn't load the gatherings."))
        }
      })
    return () => {
      cancelled = true
    }
  }, [step, popups, backToStart])

  const requestCode = async () => {
    const gen = kioskCredentials.generation()
    setBusy(true)
    setError(null)
    try {
      await AuthService.scannerLogin({ requestBody: { email: email.trim() } })
      if (!kioskCredentials.isCurrent(gen)) return
      setStep("code")
    } catch (err) {
      if (!kioskCredentials.isCurrent(gen)) return
      setError(serverMessage(err, "We couldn't send a code."))
    } finally {
      if (kioskCredentials.isCurrent(gen)) setBusy(false)
    }
  }

  const verifyCode = async () => {
    const gen = kioskCredentials.generation()
    setBusy(true)
    setError(null)
    try {
      const token = await AuthService.scannerAuthenticate({
        requestBody: { email: email.trim(), code: code.trim() },
      })
      // The page was left (or reset) while the code was being checked: the
      // token is dropped, never stored.
      if (!kioskCredentials.setStaff(token.access_token, gen)) return
      // Held in memory only, and only until the kiosk session exists.
      removeStoredStaffSessions()
      queryClient.clear()
      setCode("")
      setStep("popup")
    } catch (err) {
      if (!kioskCredentials.isCurrent(gen)) return
      setError(serverMessage(err, "That code didn't work."))
    } finally {
      if (kioskCredentials.isCurrent(gen)) setBusy(false)
    }
  }

  const createSession = async (pin: string) => {
    if (!popup) return
    const gen = kioskCredentials.generation()
    setBusy(true)
    setError(null)
    try {
      const created = await WaiversService.createWaiverKioskSession({
        popupId: popup.id,
        requestBody: { pin },
      })
      if (!kioskCredentials.setDevice(created.token, gen)) return
      removeStoredStaffSessions()
      queryClient.clear()
      kioskCredentials.clearStaff()
      onSession({
        popupId: popup.id,
        popupName: popup.name,
        version: created.version,
      })
    } catch (err) {
      if (!kioskCredentials.isCurrent(gen)) return
      const status = statusOf(err)
      if (status === 401) {
        backToStart("Your sign-in ended. Sign in again.")
      } else if (status === 429) {
        setFirstPin("")
        setStep("pin")
        setError(WAIT_MESSAGE)
      } else {
        setFirstPin("")
        setStep("pin")
        setError(serverMessage(err, "We couldn't start the kiosk."))
      }
    } finally {
      if (kioskCredentials.isCurrent(gen)) setBusy(false)
    }
  }

  if (step === "pin" || step === "confirm") {
    return (
      <Shell
        title={popup?.name}
        action={
          <Button
            variant="outline"
            className="h-12 px-6"
            onClick={() => backToStart("")}
          >
            Cancel
          </Button>
        }
      >
        {step === "pin" ? (
          <PinPad
            key="pin"
            title="Set a staff PIN"
            hint="6 to 12 digits. You will enter it to unlock the kiosk between attendees."
            submitLabel="Continue"
            busy={false}
            error={error}
            onSubmit={(pin) => {
              setError(null)
              setFirstPin(pin)
              setStep("confirm")
            }}
          />
        ) : (
          <PinPad
            key="confirm"
            title="Enter the PIN again"
            submitLabel="Start kiosk"
            busy={busy}
            error={error}
            onSubmit={(pin) => {
              if (pin !== firstPin) {
                setFirstPin("")
                setStep("pin")
                setError("The PINs did not match. Start again.")
                return
              }
              void createSession(pin)
            }}
          />
        )}
      </Shell>
    )
  }

  if (step === "popup") {
    return (
      <Shell title="Choose a gathering">
        <div className="grid gap-3">
          {popups === null && <Skeleton className="h-16 w-full" />}
          {popups?.map((item) => (
            <Button
              key={item.id}
              variant="outline"
              className="h-16 justify-between text-lg"
              disabled={!item.waivers_enabled}
              onClick={() => {
                setPopup(item)
                setError(null)
                setStep("pin")
              }}
            >
              <span>{item.name}</span>
              {!item.waivers_enabled && (
                <span className="text-base text-muted-foreground">
                  Waivers are not turned on
                </span>
              )}
            </Button>
          ))}
          {popups?.length === 0 && (
            <p className="text-muted-foreground">No gatherings available.</p>
          )}
          {error && (
            <p role="alert" className="text-destructive">
              {error}
            </p>
          )}
          <Button
            variant="outline"
            className="h-14 text-lg"
            onClick={() => backToStart("")}
          >
            Use a different account
          </Button>
        </div>
      </Shell>
    )
  }

  return (
    <Shell
      title="Sign in to the kiosk"
      action={
        <Button asChild variant="outline" className="h-12 px-6">
          <Link to="/">Exit</Link>
        </Button>
      }
    >
      <form
        className="mx-auto w-full max-w-md space-y-5 py-12"
        onSubmit={(event) => {
          event.preventDefault()
          if (step === "email") void requestCode()
          else void verifyCode()
        }}
      >
        {notice && !error && (
          <output className="block rounded-lg bg-muted p-4 text-base text-foreground">
            {notice}
          </output>
        )}
        {step === "email" ? (
          <>
            <Label htmlFor="kiosk-email" className="text-lg">
              Staff email
            </Label>
            <Input
              id="kiosk-email"
              type="email"
              className="h-16 text-xl"
              autoComplete="email"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
            />
            <LoadingButton
              type="submit"
              className="h-16 w-full text-xl"
              loading={busy}
              disabled={!email.trim()}
            >
              Send code
            </LoadingButton>
            <p className="text-center text-sm text-muted-foreground">
              Starting the kiosk signs this browser out of the backoffice.
            </p>
          </>
        ) : (
          <>
            <Label htmlFor="kiosk-code-login" className="text-lg">
              Code sent to {email}
            </Label>
            <Input
              id="kiosk-code-login"
              inputMode="numeric"
              maxLength={6}
              autoComplete="one-time-code"
              className="h-16 text-center text-3xl tracking-widest"
              value={code}
              onChange={(event) => setCode(event.target.value)}
            />
            <LoadingButton
              type="submit"
              className="h-16 w-full text-xl"
              loading={busy}
              disabled={code.trim().length !== 6}
            >
              Continue
            </LoadingButton>
            <Button
              type="button"
              variant="outline"
              className="h-14 w-full text-lg"
              onClick={() => {
                // A verification still in flight must not install a staff
                // credential for the email that was just abandoned.
                kioskCredentials.clearAll()
                setBusy(false)
                setStep("email")
                setCode("")
                setError(null)
              }}
            >
              Use a different email
            </Button>
          </>
        )}
        {error && (
          <p role="alert" className="text-destructive">
            {error}
          </p>
        )}
      </form>
    </Shell>
  )
}

function Active({
  session,
  onEnd,
}: {
  session: Session
  onEnd: (message: string) => void
}) {
  const { popupId, popupName } = session
  const [version, setVersion] = useState(session.version)
  const [screen, setScreen] = useState<Screen>({ kind: "search" })
  const idleAt = useRef(Date.now() + IDLE_MS)
  const grantUntil = useRef(0)
  const signPending = useRef(false)
  const screenKind = screen.kind

  const touch = useCallback(() => {
    idleAt.current = Date.now() + IDLE_MS
  }, [])

  // Synchronous: the form unmounts and the PIN pad shows in this render. A
  // held grant is cancelled in the background, once.
  const lock = useCallback(
    (reason: LockReason, detail?: string) => {
      // Blanking while a sign request is in flight: its result is unknown.
      let effective = reason
      let message = detail
      if (signPending.current && reason !== "done") {
        effective = "unconfirmed"
        message = undefined
      }
      signPending.current = false
      if (effective !== "done" && kioskCredentials.hasGrant()) {
        cancelInBackground(popupId)
      } else {
        kioskCredentials.clearGrant()
      }
      // Ends this handoff: every reply still in flight is now stale.
      kioskCredentials.invalidate()
      setScreen({ kind: "locked", reason: effective, detail: message })
    },
    [popupId],
  )

  // Back must never reveal a previous attendee: the kiosk keeps no routes of
  // its own, and a back press just stays here.
  useEffect(() => {
    window.history.pushState(null, "", window.location.href)
    const stay = () => window.history.pushState(null, "", window.location.href)
    window.addEventListener("popstate", stay)
    return () => window.removeEventListener("popstate", stay)
  }, [])

  // Client-side locks: idle selection and an expired handoff grant. A sleeping
  // iPad can skip timers, so check wall-clock deadlines every second.
  useEffect(() => {
    const tick = setInterval(() => {
      const now = Date.now()
      if (
        (screenKind === "search" || screenKind === "status") &&
        now > idleAt.current
      ) {
        lock("idle")
      } else if (
        screenKind === "sign" &&
        now > grantUntil.current &&
        kioskCredentials.hasGrant()
      ) {
        lock("expired")
      }
    }, 1000)
    return () => clearInterval(tick)
  }, [screenKind, lock])

  /** Common handling for device-credential failures; returns a message to show, or null if the screen already moved. */
  const fail = useCallback(
    (error: unknown, fallback: string): string | null => {
      const status = statusOf(error)
      if (status === 401) {
        onEnd("This kiosk session ended. Staff: sign in again.")
        return null
      }
      if (status === 423) {
        lock("required")
        return null
      }
      if (status === 429) return WAIT_MESSAGE
      return serverMessage(error, fallback)
    },
    [lock, onEnd],
  )

  const lookup = useCallback(
    async (
      body: { code: string } | { attendee_id: string },
      notFound: string,
    ): Promise<string | null> => {
      touch()
      const gen = kioskCredentials.generation()
      try {
        const attendee = await WaiversService.lookupWaiverKioskDoor({
          popupId,
          requestBody: body,
        })
        if (!kioskCredentials.isCurrent(gen)) return null
        setScreen({ kind: "status", attendee })
        return null
      } catch (error) {
        if (!kioskCredentials.isCurrent(gen)) return null
        if (statusOf(error) === 404) return notFound
        return fail(error, "We couldn't check this attendee.")
      }
    },
    [popupId, touch, fail],
  )

  const handOver = useCallback(
    async (attendeeId: string): Promise<string | null> => {
      touch()
      const gen = kioskCredentials.generation()
      try {
        const handoff = await WaiversService.createWaiverKioskHandoff({
          popupId,
          requestBody: {
            attendee_id: attendeeId,
            version_id: version.id,
            content_sha256: version.content_sha256,
          },
        })
        // Locked, ended or unmounted meanwhile: the grant is never stored.
        if (!kioskCredentials.setGrant(handoff.grant, gen)) return null
        grantUntil.current = Date.parse(handoff.expires_at)
        setScreen({ kind: "sign" })
        return null
      } catch (error) {
        if (!kioskCredentials.isCurrent(gen)) return null
        if (statusOf(error) === 409) {
          lock(
            "changed",
            serverMessage(error, "The waiver changed. Start again."),
          )
          return null
        }
        return fail(error, "We couldn't hand over the kiosk.")
      }
    },
    [popupId, version, touch, lock, fail],
  )

  // Blank and forget first, synchronously; the server revoke follows in the
  // background and its completion only clears the credential slot it owns.
  const lockKiosk = useCallback(() => {
    const token = kioskCredentials.detachDeviceForRevoke()
    void WaiversService.revokeWaiverKiosk({ popupId })
      .catch(() => undefined)
      .finally(() => kioskCredentials.clearRevoke(token))
    onEnd("The kiosk is locked. Staff: sign in to start a new session.")
  }, [popupId, onEnd])

  if (screen.kind === "locked") {
    return (
      <Locked
        popupId={popupId}
        popupName={popupName}
        reason={screen.reason}
        detail={screen.detail}
        onUnlocked={(next) => {
          setVersion(next)
          touch()
          setScreen({ kind: "search" })
        }}
        onEnd={onEnd}
      />
    )
  }

  if (screen.kind === "sign") {
    return (
      <Shell title={popupName}>
        <SignStage
          popupId={popupId}
          onPending={(pending) => {
            signPending.current = pending
          }}
          onSigned={() => lock("done")}
          onCancel={() => lock("cancel")}
          onLost={(reason, detail) => lock(reason, detail)}
        />
      </Shell>
    )
  }

  const lockButton = (
    <Button variant="outline" className="h-12 px-6" onClick={lockKiosk}>
      <Lock className="size-4" />
      Lock kiosk
    </Button>
  )

  if (screen.kind === "status") {
    return (
      <Shell title={popupName} action={lockButton}>
        <StatusStage
          attendee={screen.attendee}
          onHandOver={() => handOver(screen.attendee.attendee_id)}
          onBack={() => setScreen({ kind: "search" })}
        />
      </Shell>
    )
  }

  return (
    <Shell title={popupName} action={lockButton}>
      <SearchStage
        popupId={popupId}
        touch={touch}
        fail={fail}
        onLookup={lookup}
      />
    </Shell>
  )
}

function SearchStage({
  popupId,
  touch,
  fail,
  onLookup,
}: {
  popupId: string
  touch: () => void
  fail: (error: unknown, fallback: string) => string | null
  onLookup: (
    body: { code: string } | { attendee_id: string },
    notFound: string,
  ) => Promise<string | null>
}) {
  const [text, setText] = useState("")
  const [results, setResults] = useState<WaiverKioskAttendee[]>([])
  const [searched, setSearched] = useState("")
  const [loading, setLoading] = useState(false)
  const [message, setMessage] = useState<string | null>(null)
  const [code, setCode] = useState("")
  const [looking, setLooking] = useState(false)
  const [codeError, setCodeError] = useState<string | null>(null)

  const query = text.trim()
  useEffect(() => {
    if (query.length < 2) {
      setResults([])
      setSearched("")
      setMessage(null)
      return
    }
    let cancelled = false
    const gen = kioskCredentials.generation()
    const handle = setTimeout(async () => {
      touch()
      setLoading(true)
      try {
        const found = await WaiversService.findWaiverKioskAttendees({
          popupId,
          requestBody: { search: query, limit: 20 },
        })
        if (cancelled || !kioskCredentials.isCurrent(gen)) return
        setResults(found)
        setSearched(query)
        setMessage(null)
      } catch (error) {
        if (cancelled || !kioskCredentials.isCurrent(gen)) return
        setResults([])
        setSearched("")
        setMessage(fail(error, "We couldn't search."))
      } finally {
        if (!cancelled) setLoading(false)
      }
    }, 350)
    return () => {
      cancelled = true
      clearTimeout(handle)
    }
  }, [query, popupId, touch, fail])

  return (
    <div className="space-y-10">
      <section className="space-y-3">
        <Label htmlFor="kiosk-search" className="text-lg">
          Find attendee
        </Label>
        <div className="relative">
          <Search className="absolute left-4 top-1/2 h-6 w-6 -translate-y-1/2 text-muted-foreground" />
          <Input
            id="kiosk-search"
            name="kiosk-search"
            className="h-16 pl-14 text-xl"
            placeholder="Name or email"
            autoComplete="off"
            autoCorrect="off"
            spellCheck={false}
            value={text}
            onChange={(event) => setText(event.target.value)}
          />
        </div>
        {message && (
          <p role="alert" className="text-destructive">
            {message}
          </p>
        )}
        <div className="space-y-2">
          {results.map((attendee) => (
            <button
              key={attendee.attendee_id}
              type="button"
              className="flex min-h-16 w-full items-center justify-between rounded-lg border px-5 text-left text-lg hover:bg-accent"
              onClick={() => {
                setLooking(true)
                void onLookup(
                  { attendee_id: attendee.attendee_id },
                  "We couldn't check this attendee.",
                ).then((error) => {
                  if (error) setMessage(error)
                  setLooking(false)
                })
              }}
              disabled={looking}
            >
              <span className="font-medium">{attendee.name}</span>
              <span className="flex items-center gap-3">
                {attendee.category && (
                  <span className="text-base capitalize text-muted-foreground">
                    {attendee.category}
                  </span>
                )}
                <StatusBadge status={attendee.status} className="text-sm" />
              </span>
            </button>
          ))}
          {query.length >= 2 &&
            searched === query &&
            !loading &&
            results.length === 0 &&
            !message && (
              <p className="py-4 text-muted-foreground">No one found.</p>
            )}
        </div>
      </section>

      <section className="space-y-3">
        <Label htmlFor="kiosk-code" className="text-lg">
          Or enter a ticket code
        </Label>
        <form
          className="flex gap-3"
          onSubmit={(event) => {
            event.preventDefault()
            setCodeError(null)
            if (!code.trim()) return
            setLooking(true)
            void onLookup(
              { code: code.trim() },
              "We couldn't find that ticket code.",
            ).then((error) => {
              if (error) setCodeError(error)
              setLooking(false)
            })
          }}
        >
          <Input
            id="kiosk-code"
            name="kiosk-code"
            className="h-16 text-xl uppercase"
            placeholder="Ticket code"
            autoComplete="off"
            autoCapitalize="characters"
            value={code}
            onChange={(event) => setCode(event.target.value)}
          />
          <LoadingButton
            type="submit"
            className="h-16 px-8 text-lg"
            loading={looking}
            disabled={!code.trim()}
          >
            Look up
          </LoadingButton>
        </form>
        {codeError && (
          <p role="alert" className="text-destructive">
            {codeError}
          </p>
        )}
      </section>
    </div>
  )
}

function StatusStage({
  attendee,
  onHandOver,
  onBack,
}: {
  attendee: WaiverDoorStatus
  onHandOver: () => Promise<string | null>
  onBack: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const needsSignature =
    attendee.required &&
    (attendee.status === "missing" || attendee.status === "outdated")
  const minor = attendee.is_minor === true
  const staffReview = attendee.staff_review_required === true

  return (
    <div className="mx-auto flex w-full max-w-xl flex-col items-center gap-8 py-12 text-center">
      <h2 className="text-3xl font-semibold">{attendee.name}</h2>
      <div className="flex items-center gap-3">
        <StatusBadge status={attendee.status} className="px-5 py-2 text-xl" />
        {minor && (
          <Badge variant="outline" className="px-5 py-2 text-xl">
            Minor
          </Badge>
        )}
      </div>
      {staffReview && (
        <div
          role="note"
          className="flex w-full items-start gap-3 rounded-lg border-2 border-warning bg-warning-soft p-5 text-left"
        >
          <ShieldAlert className="mt-1 size-6 shrink-0 text-warning" />
          <div className="space-y-1">
            <p className="text-lg font-semibold">Staff review needed</p>
            <p className="text-base">
              This attendee is, or may be, a minor. Check in person that the
              adult taking the iPad is their parent or guardian before you hand
              it over.
            </p>
          </div>
        </div>
      )}
      <p className="text-lg text-muted-foreground">
        {!attendee.required
          ? "A waiver is not required for this attendee."
          : attendee.status === "legacy"
            ? "Imported from SmartWaiver. A waiver is on file."
            : attendee.status === "signed"
              ? "A waiver is on file."
              : attendee.status === "outdated"
                ? "The waiver has changed. A new signature is needed."
                : (attendee.status as WaiverStatusKey) === "unverifiable"
                  ? "Needs staff review. Please ask event staff."
                  : "No waiver on file."}
      </p>
      {error && (
        <p role="alert" className="text-destructive">
          {error}
        </p>
      )}
      <div className="flex w-full flex-col gap-3">
        {needsSignature && (
          <LoadingButton
            className="h-16 text-xl"
            loading={busy}
            onClick={() => {
              setBusy(true)
              setError(null)
              void onHandOver().then((message) => {
                if (message) {
                  setError(message)
                  setBusy(false)
                }
              })
            }}
          >
            {staffReview ? "Hand to parent or guardian" : "Hand to attendee"}
          </LoadingButton>
        )}
        <Button
          variant={needsSignature ? "outline" : "default"}
          className="h-16 text-xl"
          disabled={busy}
          onClick={onBack}
        >
          {needsSignature ? "Back" : "Next attendee"}
        </Button>
      </div>
    </div>
  )
}

function SignStage({
  popupId,
  onPending,
  onSigned,
  onCancel,
  onLost,
}: {
  popupId: string
  onPending: (pending: boolean) => void
  onSigned: () => void
  onCancel: () => void
  onLost: (reason: LockReason, detail?: string) => void
}) {
  const [handoff, setHandoff] = useState<KioskHandoff | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const lost = useRef(onLost)
  lost.current = onLost

  // The handoff grant is the only way in: the form loads from it, never from
  // anything the search screen held.
  useEffect(() => {
    let cancelled = false
    const gen = kioskCredentials.generation()
    WaiversService.getWaiverKioskHandoff({ popupId })
      .then((data) => {
        if (!cancelled && kioskCredentials.isCurrent(gen)) setHandoff(data)
      })
      .catch((err) => {
        if (cancelled || !kioskCredentials.isCurrent(gen)) return
        const status = statusOf(err)
        if (status === 401) lost.current("expired")
        else if (status === 423) lost.current("required")
        else if (status === 409) {
          lost.current("changed", serverMessage(err, "The waiver changed."))
        } else if (status === 429) setLoadError(WAIT_MESSAGE)
        else setLoadError(serverMessage(err, "We couldn't load the waiver."))
      })
    return () => {
      cancelled = true
    }
  }, [popupId])

  const sign = async (body: WaiverSign) => {
    if (!handoff) return
    const gen = kioskCredentials.generation()
    setSubmitting(true)
    setError(null)
    onPending(true)
    try {
      await WaiversService.signWaiverKioskHandoff({
        popupId,
        attendeeId: handoff.attendee.attendee_id,
        requestBody: body,
      })
      // Blanked or locked while the request ran: this reply is stale.
      if (!kioskCredentials.isCurrent(gen)) return
      onPending(false)
      onSigned()
    } catch (err) {
      if (!kioskCredentials.isCurrent(gen)) return
      onPending(false)
      const status = statusOf(err)
      if (status === 401) {
        onLost(
          conflictCode(err) === "dob_attempts_exhausted"
            ? "dob_locked"
            : "expired",
        )
      } else if (status === 423) onLost("required")
      else if (status === 409) {
        onLost("changed", serverMessage(err, "The waiver changed."))
      } else if (status === 429) {
        setError(WAIT_MESSAGE)
        setSubmitting(false)
      } else if (status !== null && status < 500 && status !== 408) {
        setError(serverMessage(err, "We couldn't save the signature."))
        setSubmitting(false)
      } else {
        // Network failure, timeout or server error: the server may or may
        // not have saved it.
        onLost("unconfirmed")
      }
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between gap-4">
        <p className="text-lg text-muted-foreground">Please review and sign.</p>
        <Button variant="outline" className="h-12 px-6" onClick={onCancel}>
          {submitting ? "Blank screen" : "Cancel"}
        </Button>
      </div>
      {!handoff && !loadError && <Skeleton className="h-64 w-full" />}
      {loadError && (
        <p role="alert" className="text-destructive">
          {loadError}
        </p>
      )}
      {handoff && (
        <SigningForm
          version={handoff.version}
          attendeeId={handoff.attendee.attendee_id}
          attendeeName={handoff.attendee.name}
          knownMinor={handoff.attendee.is_minor === true}
          submitting={submitting}
          error={error}
          onSubmit={(body) => void sign(body)}
        />
      )}
    </div>
  )
}

const LOCK_COPY: Record<
  LockReason,
  { title: string; message?: string; done?: boolean }
> = {
  done: {
    title: "Thank you",
    message: "Your waiver is signed. Please hand the iPad back to staff.",
    done: true,
  },
  cancel: { title: "Signing cancelled" },
  idle: { title: "Kiosk locked" },
  required: { title: "Kiosk locked" },
  expired: {
    title: "Signing time ran out",
    message: "Nothing was saved. Please hand the iPad back to staff.",
  },
  unconfirmed: {
    title: "Signature not confirmed",
    message:
      "We couldn't confirm the signature. Staff: check this person's status.",
  },
  dob_locked: {
    title: "Too many incorrect birth dates",
    message:
      "The birth date didn't match three times. Staff: help this person and check their status.",
  },
  changed: { title: "Signing stopped" },
}

function Locked({
  popupId,
  popupName,
  reason,
  detail,
  onUnlocked,
  onEnd,
}: {
  popupId: string
  popupName: string
  reason: LockReason
  detail?: string
  onUnlocked: (version: WaiverVersionPublic) => void
  onEnd: (message: string) => void
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const copy = LOCK_COPY[reason]

  const unlock = async (pin: string) => {
    const gen = kioskCredentials.generation()
    setBusy(true)
    setError(null)
    try {
      const result = await WaiversService.unlockWaiverKiosk({
        popupId,
        requestBody: { pin },
      })
      if (!kioskCredentials.isCurrent(gen)) return
      onUnlocked(result.version)
    } catch (err) {
      if (!kioskCredentials.isCurrent(gen)) return
      const status = statusOf(err)
      if (status === 401) {
        onEnd("This kiosk session ended. Staff: sign in again.")
        return
      }
      if (status === 429) {
        onEnd("Too many wrong PINs. Staff: sign in to start a new session.")
        return
      }
      setError(
        status === 403
          ? "That PIN is not right. Try again."
          : serverMessage(err, "We couldn't unlock the kiosk."),
      )
      setBusy(false)
    }
  }

  return (
    <Shell title={popupName}>
      <div className="flex flex-col items-center gap-2 pt-8 text-center">
        {copy.done ? (
          <CheckCircle2 className="h-20 w-20 text-success" />
        ) : (
          <ShieldQuestion className="h-16 w-16 text-muted-foreground" />
        )}
        <h2 className="text-4xl font-semibold">{copy.title}</h2>
        {(detail ?? copy.message) && (
          <p className="max-w-md text-xl text-muted-foreground">
            {detail ?? copy.message}
          </p>
        )}
      </div>
      <PinPad
        title="Staff: enter PIN to continue"
        submitLabel="Unlock"
        busy={busy}
        error={error}
        onSubmit={(pin) => void unlock(pin)}
      />
    </Shell>
  )
}
