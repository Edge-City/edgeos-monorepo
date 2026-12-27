"use client"

import Link from "next/link"
import { useParams, useSearchParams } from "next/navigation"
import { useEffect, useRef, useState } from "react"
import { useTranslation } from "react-i18next"
import { ApiError, OpenAPI, ThirdPartySsoService } from "@/client"
import { Button } from "@/components/ui/button"
import { sidebarApps } from "@/lib/sidebar-apps"
import { useCityProvider } from "@/providers/cityProvider"
import { useTenant } from "@/providers/tenantProvider"
import { AppLaunchLoader } from "./AppLaunchLoader"
import "@/lib/api-client"
import {
  clearAuthToken,
  isCurrentSessionUnauthorized,
  isDeparting,
  isSessionStillCurrent,
  readSessionToken,
} from "@/lib/auth-session"

function AppSignIn({ appId }: { appId: string }) {
  const { t } = useTranslation()
  const { tenantId } = useTenant()
  const [url, setUrl] = useState<string | null>()
  useEffect(() => {
    if (!tenantId) return
    const request = ThirdPartySsoService.getSsoSignIn({ tenantId, appId })
    request.then(setUrl).catch((error) => {
      if (request.isCancelled) return
      // Only retry via navigation if the registration might still be valid.
      setUrl(
        error instanceof ApiError && error.status === 404
          ? null
          : `${OpenAPI.BASE}/api/v1/auth/human/third-party/sso/sign-in/${encodeURIComponent(tenantId)}/${encodeURIComponent(appId)}?navigate=true`,
      )
    })
    return () => request.cancel()
  }, [tenantId, appId])
  if (!tenantId || url === undefined) return null
  if (url === null) {
    return (
      <p className="text-sm text-muted-foreground">
        {t("sso.emailUnavailable", {
          defaultValue: "Email sign-in is unavailable for this app.",
        })}
      </p>
    )
  }
  return (
    <Button asChild>
      <a href={url} rel="noreferrer">
        {t("sso.email", { defaultValue: "Sign in with email" })}
      </a>
    </Button>
  )
}

/** Trusted portal UI performs auth; untrusted custom-home HTML remains scriptless. */
export function ThirdPartyAppLaunch({
  authorize = false,
}: {
  authorize?: boolean
}) {
  const { popupSlug, appId } = useParams<{ popupSlug: string; appId: string }>()
  const search = useSearchParams()
  const query = search.toString()
  const sidebar = search.get("sidebar") === "1"
  const { t } = useTranslation()
  const { getCity } = useCityProvider()
  const appName = sidebarApps(getCity()?.sidebar_config).find(
    (app) => app.app_id === appId,
  )?.label
  const [error, setError] = useState(false)
  const action = useRef<{
    key: string
    promise: Promise<string>
    startedWith: string | null
  } | null>(null)

  useEffect(() => {
    let active = true
    const key = JSON.stringify([popupSlug, appId, authorize, query])
    // Reuse the in-flight operation across React StrictMode effects. A cleanup
    // cancels navigation, not the POST; remounting must not issue another code.
    if (action.current?.key !== key) {
      setError(false)
      const run = async () => {
        const targetApp = {
          slug: popupSlug,
          appId,
          ...(sidebar && { sidebar: true }),
        }
        if (authorize) {
          const params = new URLSearchParams(query)
          const response = await ThirdPartySsoService.createSsoCode({
            ...targetApp,
            requestBody: {
              state: params.get("state") ?? "",
              code_challenge: params.get("code_challenge") ?? "",
              code_challenge_method: params.get("code_challenge_method") ?? "",
            },
          })
          return response.redirect_url
        }
        const app = await ThirdPartySsoService.getSsoLaunch(targetApp)
        const target = new URL(app.start_url)
        const callback = new URL(
          `/portal/${encodeURIComponent(popupSlug)}/apps/${encodeURIComponent(appId)}/authorize`,
          window.location.origin,
        )
        if (sidebar) callback.searchParams.set("sidebar", "1")
        target.searchParams.set("authorize_url", callback.toString())
        return target.toString()
      }
      // The session the redirect is for: a result that arrives after another
      // person signed in (or this page started leaving) is not followed.
      action.current = { key, promise: run(), startedWith: readSessionToken() }
    }
    const { promise, startedWith } = action.current
    promise
      .then((url) => {
        if (active && isSessionStillCurrent(startedWith)) {
          window.location.replace(url)
        }
      })
      .catch((err: unknown) => {
        if (active) {
          // Don't log error bodies/URLs: they can include transaction values.
          if (
            err instanceof ApiError &&
            err.status === 401 &&
            readSessionToken()
          ) {
            // A late 401 from an older session must not sign out this one.
            if (isCurrentSessionUnauthorized(err)) clearAuthToken()
            // Existing Authentication handles returnTo.
            else if (!isDeparting()) window.location.reload()
          } else if (!isDeparting()) setError(true)
        }
      })
    return () => {
      active = false
    }
  }, [popupSlug, appId, authorize, query, sidebar])

  return (
    <div className="mx-auto flex max-w-lg flex-col items-center gap-4 px-6 py-16 text-center">
      {error ? (
        <>
          <h1 className="text-xl font-semibold">
            {t("sso.errorTitle", { defaultValue: "Could not open the app" })}
          </h1>
          <AppSignIn key={appId} appId={appId} />
          {!sidebar && (
            <p className="text-sm text-muted-foreground">
              {t("sso.errorDescription", {
                defaultValue:
                  "The app is unavailable or this connection attempt is invalid. Return to the home page and try again.",
              })}
            </p>
          )}
          <Button asChild>
            <Link href={`/portal/${encodeURIComponent(popupSlug)}`}>
              {t("sso.back", { defaultValue: "Back to home" })}
            </Link>
          </Button>
        </>
      ) : (
        <AppLaunchLoader>
          <output className="text-sm font-medium">
            {appName
              ? t("sso.opening_named", {
                  name: appName,
                  defaultValue: "Opening {{name}}…",
                })
              : t("sso.opening", { defaultValue: "Opening app…" })}
          </output>
        </AppLaunchLoader>
      )}
    </div>
  )
}
