import type { LucideIcon } from "lucide-react"
import type { ComponentType, SVGProps } from "react"

type ResourceStatus = "soon" | "active" | "inactive" | "disabled" | "hidden"
export type ResourceGroup =
  | "general"
  | "participation"
  | "commerce"
  | "checkouts"
  | "community"

export interface Resource {
  name: string
  icon?: LucideIcon | ComponentType<SVGProps<SVGSVGElement>>
  status: ResourceStatus
  path?: string
  children?: Resource[]
  value?: string | number | React.ReactNode
  /** Picks the chip colour when `value` is a translated application status. */
  applicationStatus?: string
  group?: ResourceGroup
  /** Set on checkout entries: the sales flow this entry sells through. */
  salesFlowId?: string
}
