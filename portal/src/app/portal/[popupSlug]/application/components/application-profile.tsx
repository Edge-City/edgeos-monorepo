import Link from "next/link"
import { useTranslation } from "react-i18next"
import useAuth from "@/hooks/useAuth"
import type { ApplicationFormSchema } from "@/types/form-schema"

const identityFields = ["first_name", "last_name", "email"] as const

export function ApplicationProfile({
  schema,
}: {
  schema: ApplicationFormSchema
}) {
  const { user } = useAuth()
  const { t } = useTranslation()
  const fields = identityFields.filter(
    (key) => !schema.base_fields[key] && !schema.custom_fields[key],
  )
  if (!user || fields.length === 0) return null

  return (
    <section className="mb-8 space-y-4 sm:rounded-2xl sm:border sm:border-border sm:bg-card sm:p-6 sm:text-card-foreground sm:shadow-sm md:p-10">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-xl font-semibold">{t("profile.my_profile")}</h2>
        <Link className="underline underline-offset-4" href="/portal/profile">
          {t("profile.edit_profile")}
        </Link>
      </div>
      <dl className="flex flex-wrap gap-x-12 gap-y-4">
        {fields.map((key) => (
          <div key={key} className="min-w-0">
            <dt className="text-sm text-heading-secondary">
              {t(`form.${key}`)}
            </dt>
            <dd className="break-words">{user[key] || "—"}</dd>
          </div>
        ))}
      </dl>
    </section>
  )
}
