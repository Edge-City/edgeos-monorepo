import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { fireEvent, render, screen, within } from "@testing-library/react"
import { expect, it, vi } from "vitest"
import type { WaiverSignatureSummary } from "@/client"
import { SignatureDrawer } from "./SignatureDrawer"

vi.mock("@/client", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  WaiversService: {
    listAttendeeWaiverSignatures: async () => signatures,
    listWaiverVersions: async () => [],
    getWaiverSignature: async ({ signatureId }: { signatureId: string }) => ({
      ...signatures.find((row) => row.id === signatureId),
      pdf_ready: signatureId !== "valid",
      source: "portal",
      esign_consent_at: "2026-01-01T12:00:00Z",
      participants: [],
      acknowledgments: {},
    }),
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

function renderDrawer() {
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
}

it("explains why an unverifiable signature has no PDF and keeps Void available", async () => {
  renderDrawer()
  fireEvent.click(
    await screen.findByRole("button", { name: /Needs staff review/ }),
  )
  expect(
    await screen.findByText(/signature record couldn’t be verified/),
  ).toBeVisible()
  expect(
    screen.queryByRole("button", { name: /View PDF|Download PDF/ }),
  ).toBeNull()
  expect(screen.queryByText(/still being prepared/)).toBeNull()
  expect(screen.getByRole("button", { name: "Void" })).toBeEnabled()
})

it("keeps PDF actions disabled while a verified PDF is being prepared", async () => {
  renderDrawer()
  fireEvent.click(await screen.findByRole("button", { name: /\bValid\b/ }))
  expect(await screen.findByText(/still being prepared/)).toBeVisible()
  expect(screen.getByRole("button", { name: "View PDF" })).toBeDisabled()
  expect(screen.getByRole("button", { name: "Download PDF" })).toBeDisabled()
})

it("labels each history row using its evidence state, not PDF readiness or void date", async () => {
  renderDrawer()
  const history = within(await screen.findByRole("list"))
  expect(
    history.getByRole("button", { name: /Needs staff review/ }),
  ).toBeVisible()
  expect(history.getByRole("button", { name: /\bValid\b/ })).toBeVisible()
  expect(history.getByRole("button", { name: /Voided/ })).toBeVisible()
  expect(history.getByRole("button", { name: /Superseded/ })).toBeVisible()
})
