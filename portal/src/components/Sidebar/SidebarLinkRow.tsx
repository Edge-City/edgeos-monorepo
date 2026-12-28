import { ArrowUpRight } from "lucide-react"
import type { ComponentType } from "react"
import { useTranslation } from "react-i18next"
import {
  SidebarMenuButton,
  SidebarMenuItem,
  useSidebar,
} from "./SidebarComponents"

/** A sidebar row for a destination that opens in a new tab. */
const SidebarLinkRow: React.FC<{
  href: string
  label: string
  icon: ComponentType<{ className?: string }>
}> = ({ href, label, icon: Icon }) => {
  const { t } = useTranslation()
  const { setOpenMobile } = useSidebar()

  return (
    <SidebarMenuItem>
      <SidebarMenuButton asChild tooltip={label} className="py-5">
        <a
          data-edgeos-part="nav-item"
          href={href}
          target="_blank"
          rel="noopener noreferrer"
          onClick={() => setOpenMobile(false)}
        >
          <Icon aria-hidden="true" className="mr-2 size-4" />
          {/* Hidden visually, not removed, when collapsed: it names the link. */}
          <span className="truncate group-data-[collapsible=icon]:sr-only">
            {label}
            <span className="sr-only"> ({t("sidebar.opens_in_new_tab")})</span>
          </span>
          <ArrowUpRight
            aria-hidden="true"
            className="ml-auto !size-3.5 text-muted-foreground group-data-[collapsible=icon]:hidden"
          />
        </a>
      </SidebarMenuButton>
    </SidebarMenuItem>
  )
}

export default SidebarLinkRow
