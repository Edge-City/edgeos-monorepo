import { Link } from "@tanstack/react-router"

import useAuth from "@/hooks/useAuth"

type Tab = "roster" | "template" | "imported"

export function WaiversSubNav({ active }: { active: Tab }) {
  const { isAdmin } = useAuth()
  const tabs = [
    ["roster", "Roster", "/waivers"],
    ["template", "Template", "/waivers/template"],
    ...(isAdmin ? [["imported", "Imported", "/waivers/imported"]] : []),
  ] as [Tab, string, string][]
  return (
    <div className="flex gap-1 border-b">
      {tabs.map(([key, label, to]) => (
        <Link
          key={key}
          to={to}
          className={`-mb-px border-b-2 px-3 py-2 text-sm font-medium ${
            active === key
              ? "border-primary text-foreground"
              : "border-transparent text-muted-foreground hover:text-foreground"
          }`}
        >
          {label}
        </Link>
      ))}
    </div>
  )
}
