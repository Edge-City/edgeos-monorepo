import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { render, screen, within } from "@testing-library/react"
import { expect, it, vi } from "vitest"
import type { WaiverSignatureSummary } from "@/client"
import { SignatureDrawer } from "./SignatureDrawer"

vi.mock("@/client", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  WaiversService: {
    listAttendeeWaiverSignatures: async () => signatures,
    listWaiverVersions: async () => [],
  },
}))

const states = ["unverifiable", "valid", "voided", "superseded"] as const
const signatures: WaiverSignatureSummary[] = states.map((state) => ({
  id: state,
  popup_id: "popup",
  version_id: "version",
  created_at: "2026-01-01T12:00:00Z",
  evidence_state: state,
  voided_at: state === "voided" ? "2026-01-02T12:00:00Z" : null,
  pdf_ready: true,
}))

it("labels each history row using its evidence state, not PDF readiness or void date", async () => {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SignatureDrawer
        popupId="popup"
        attendee={{ id: "robin", name: "Robin Example" }}
        canVoid
        onClose={() => {}}
      />
    </QueryClientProvider>,
  )

  const history = within(await screen.findByRole("list"))
  expect(
    history.getByRole("button", { name: /Needs staff review/ }),
  ).toBeVisible()
  expect(history.getByRole("button", { name: /\bValid\b/ })).toBeVisible()
  expect(history.getByRole("button", { name: /Voided/ })).toBeVisible()
  expect(history.getByRole("button", { name: /Superseded/ })).toBeVisible()
})
