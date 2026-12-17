import { Download } from "lucide-react"
import { useState } from "react"
import { HumansService } from "@/client"
import { Button } from "@/components/ui/button"
import useAuth from "@/hooks/useAuth"
import useCustomToast from "@/hooks/useCustomToast"
import { downloadCsv } from "@/lib/export"

/** Tenant-admin-only, tenant-wide download of the people who opted in to updates. */
export function UpdatesOptInExportButton() {
  const { user } = useAuth()
  const { showErrorToast } = useCustomToast()
  const [isExporting, setIsExporting] = useState(false)

  // The server allows tenant admins only (superadmins are rejected).
  if (user?.role !== "admin") return null

  const handleExport = async () => {
    setIsExporting(true)
    try {
      const csv = await HumansService.exportUpdatesOptIn()
      downloadCsv("updates-opt-ins", csv)
    } catch {
      showErrorToast("Could not export the updates opt-ins.")
    } finally {
      setIsExporting(false)
    }
  }

  return (
    <Button
      variant="outline"
      onClick={handleExport}
      disabled={isExporting}
      title="Exports everyone who opted in to updates"
    >
      <Download className="mr-2 h-4 w-4" />
      {isExporting ? "Exporting..." : "Export updates opt-ins (CSV)"}
    </Button>
  )
}
