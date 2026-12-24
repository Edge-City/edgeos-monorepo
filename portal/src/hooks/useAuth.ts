"use client"

import { useQuery, useQueryClient } from "@tanstack/react-query"
import { useRouter } from "next/navigation"
import { useCallback } from "react"
import { HumansService } from "@/client"
import {
  dispatchAuthChange,
  useIsAuthenticated,
} from "@/hooks/useIsAuthenticated"
import { queryKeys } from "@/lib/query-keys"
import { getAuthRedirectPath, getSafeReturnTo } from "@/lib/safe-return-to"

const useAuth = () => {
  const router = useRouter()
  const queryClient = useQueryClient()
  const isAuthenticated = useIsAuthenticated()

  const {
    data: user = null,
    isLoading: isUserLoading,
    isError,
  } = useQuery({
    queryKey: queryKeys.profile.current,
    queryFn: async () => HumansService.getCurrentHumanInfo(),
    enabled: isAuthenticated,
  })

  const logout = useCallback(
    (returnTo?: unknown) => {
      const path =
        typeof returnTo === "string" ? getSafeReturnTo(returnTo) : null
      localStorage.removeItem("token")
      dispatchAuthChange()
      queryClient.clear()

      router.push(
        getAuthRedirectPath(path?.startsWith("/portal/") ? path : null),
      )
    },
    [queryClient, router],
  )

  return {
    user,
    isUserLoading,
    isLoggedIn: !!user || isUserLoading,
    isError,
    logout,
  }
}

export default useAuth
