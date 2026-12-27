import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { fireEvent, render, screen } from "@testing-library/react"
import type { ReactNode } from "react"
import { expect, it, vi } from "vitest"
import { Route } from "@/routes/_layout/waivers/imported"

vi.mock("@/hooks/useAuth", () => ({ default: () => ({ isAdmin: true }) }))
vi.mock("@/contexts/WorkspaceContext", () => ({
  useWorkspace: () => ({ isContextReady: true, selectedPopupId: "event" }),
}))
vi.mock("@/components/waivers/SubNav", () => ({ WaiversSubNav: () => null }))
vi.mock("@/client", async (original) => ({
  ...(await original<object>()),
  PopupsService: { getPopup: async () => ({ name: "Test gathering" }) },
  WaiversService: {
    getLegacyWaivers: async () => ({ results: [], total: 0 }),
    importLegacyWaivers: async ({ dryRun }: { dryRun: boolean }) => ({
      dry_run: dryRun,
      total: 1,
      imported: 1,
      duplicates: 0,
      invalid: 0,
      pending_verification: 1,
      pdfs_linked: 0,
      pdfs_missing: 1,
      pdfs_not_in_csv: 0,
      rows: [{ row: 2, outcome: "imported" }],
      pdf_issues: [],
      photo_consent_warning:
        "Answers to this unrecognized column were not read: May we photograph attendees?",
    }),
  },
}))

it("warns about unread photo answers before import and discards the preview on file changes", async () => {
  const Page = Route.options.component as () => ReactNode
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Page />
    </QueryClientProvider>,
  )
  const csv = screen.getByLabelText("Participant CSV")
  fireEvent.change(csv, { target: { files: [new File(["a"], "event.csv")] } })
  fireEvent.click(screen.getByRole("button", { name: "Check files" }))
  expect(await screen.findByText(/May we photograph attendees/)).toBeVisible()
  expect(
    await screen.findByRole("button", { name: "Import into Test gathering" }),
  ).toBeEnabled()
  fireEvent.change(csv, { target: { files: [new File(["b"], "event.csv")] } })
  expect(screen.queryByRole("button", { name: /Import into/ })).toBeNull()
  expect(screen.queryByText(/May we photograph attendees/)).toBeNull()
})
