import { fireEvent, screen } from "@testing-library/react"
import { expect, it, vi } from "vitest"
import { WaiversService } from "@/client"
import { queryKeys } from "@/lib/query-keys"
import { createTestQueryClient, renderWithQueryClient } from "@/test/query"
import WaiversPage from "./page"

vi.mock("next/navigation", () => ({
  useParams: () => ({ popupSlug: "signed-event" }),
}))
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}))
vi.mock("@/providers/cityProvider", () => ({
  useCityProvider: () => ({
    getCity: () => ({
      id: "popup-1",
      name: "Signed Event",
      waivers_enabled: true,
    }),
  }),
}))
vi.mock("@/hooks/useWaiverStatus", () => ({
  useWaiverStatus: () => ({
    data: {
      version: { id: "version-1" },
      attendees: [
        {
          attendee_id: "attendee-1",
          name: "Synthetic Attendee",
          role: "self",
          status: "missing",
          required: true,
        },
      ],
    },
  }),
}))
vi.mock("@/components/waivers/WaiverDocument", () => ({
  WaiverDocument: () => null,
}))
vi.mock("@/components/waivers/WaiverSigningForm", () => ({
  WaiverSigningForm: ({
    onSigned,
  }: {
    onSigned: (receipt: { id: string }) => void
  }) => (
    <button type="button" onClick={() => onSigned({ id: "signature-1" })}>
      Finish signing
    </button>
  ),
}))

it("invalidates cached check-in options only for the popup just signed", () => {
  const history = vi.spyOn(WaiversService, "listMyWaiverSignatures")
  history.mockResolvedValue([])
  const queryClient = createTestQueryClient()
  const current = queryKeys.selfCheckIn.options("signed-event")
  const other = queryKeys.selfCheckIn.options("other-event")
  const pendingOptions = { waiver_statuses: ["missing"] }
  queryClient.setQueryData(current, pendingOptions)
  queryClient.setQueryData(other, pendingOptions)
  try {
    renderWithQueryClient(<WaiversPage />, { queryClient })
    fireEvent.click(screen.getByRole("button", { name: "Finish signing" }))
    expect(screen.getByText("waivers.done_title")).toBeTruthy()
    expect(queryClient.getQueryState(current)?.isInvalidated).toBe(true)
    expect(queryClient.getQueryState(other)?.isInvalidated).toBe(false)
  } finally {
    history.mockRestore()
  }
})
