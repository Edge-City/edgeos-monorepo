"use client"

import { useRouter } from "next/navigation"
import { type ReactNode, useEffect } from "react"
import { Loader } from "@/components/ui/Loader"
import useAuth from "@/hooks/useAuth"
import { getAuthRedirectPath } from "@/lib/safe-return-to"
import { pendingTerms } from "./pendingTerms"

/**
 * Keeps the portal from anyone who still has to accept the terms: they go to
 * the login page's terms step, which brings them back here. Without a loaded
 * profile there is nothing to decide on, so the page renders.
 */
export default function ConsentGate({ children }: { children: ReactNode }) {
  const { user } = useAuth()
  const router = useRouter()
  const blocked = pendingTerms(user) !== null

  useEffect(() => {
    if (!blocked) return
    const { pathname, search, hash } = window.location
    router.replace(getAuthRedirectPath(`${pathname}${search}${hash}`))
  }, [blocked, router])

  if (blocked) return <Loader fullScreen />

  return children
}
