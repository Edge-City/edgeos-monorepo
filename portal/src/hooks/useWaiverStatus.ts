import { useQuery } from "@tanstack/react-query"
import { WaiversService } from "@/client"
import useAuth from "@/hooks/useAuth"
import { useCityProvider } from "@/providers/cityProvider"

export const waiverStatusKey = (popupSlug: string) =>
  ["waivers", "status", popupSlug] as const

/**
 * Waiver status for the signed-in human in the selected popup. Disabled (and
 * never fetched) unless the popup has waivers enabled.
 */
export function useWaiverStatus(popupSlug?: string | null) {
  const { user } = useAuth()
  const city = useCityProvider().getCity()
  const slug = popupSlug ?? city?.slug ?? null
  const enabled = !!user && !!slug && city?.waivers_enabled === true
  return useQuery({
    queryKey: waiverStatusKey(slug ?? ""),
    queryFn: () => WaiversService.getMyWaiverStatus({ popupSlug: slug! }),
    enabled,
    retry: false,
    staleTime: 30_000,
  })
}
