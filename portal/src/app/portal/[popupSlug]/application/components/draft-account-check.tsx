import { usePathname, useRouter, useSearchParams } from "next/navigation"
import type { ReactNode } from "react"
import { useTranslation } from "react-i18next"
import { Button } from "@/components/ui/button"
import { Loader } from "@/components/ui/Loader"
import useAuth from "@/hooks/useAuth"

// Authentication preserves the link across sign-in. The hint only gates the
// form; it never selects an application or looks up another person's account.
export function DraftAccountCheck({ children }: { children: ReactNode }) {
  const { user, logout } = useAuth()
  const { t } = useTranslation()
  const params = useSearchParams()
  const pathname = usePathname()
  const router = useRouter()
  const owner = params.get("draft_owner")
  if (!user) return <Loader />
  if (!owner || owner === user.id) return children

  const flow = params.get("flow")
  const query = new URLSearchParams()
  if (flow && /^[a-z0-9]+(-[a-z0-9]+)*$/.test(flow)) query.set("flow", flow)
  const stay = query.size ? `${pathname}?${query}` : pathname
  if (/^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(owner)) {
    query.set("draft_owner", owner)
  }
  const resume = query.size ? `${pathname}?${query}` : pathname

  return (
    <main className="mx-auto max-w-lg space-y-6 px-6 py-12">
      <h1 className="text-xl font-semibold break-words">
        {t("application.draft_account", { email: user.email })}
      </h1>
      <div className="flex flex-wrap gap-3">
        <Button variant="outline" onClick={() => router.replace(stay)}>
          {t("application.stay")}
        </Button>
        <Button onClick={() => logout(resume)}>{t("common.continue")}</Button>
      </div>
    </main>
  )
}
