import { cleanup, render, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const mocks = vi.hoisted(() => ({
  isAdmin: false,
  exportUpdatesOptIn: vi.fn(),
  downloadCsv: vi.fn(),
}))

vi.mock("@/client", () => ({
  HumansService: { exportUpdatesOptIn: mocks.exportUpdatesOptIn },
}))
vi.mock("@/hooks/useAuth", () => ({
  default: () => ({ isAdmin: mocks.isAdmin }),
}))
vi.mock("@/hooks/useCustomToast", () => ({
  default: () => ({ showErrorToast: vi.fn() }),
}))
vi.mock("@/lib/export", () => ({ downloadCsv: mocks.downloadCsv }))

import userEvent from "@testing-library/user-event"
import { UpdatesOptInExportButton } from "./UpdatesOptInExportButton"

afterEach(cleanup)
beforeEach(() => vi.clearAllMocks())

describe("UpdatesOptInExportButton", () => {
  it("is hidden for non-admins", () => {
    mocks.isAdmin = false
    render(<UpdatesOptInExportButton />)
    expect(screen.queryByRole("button")).toBeNull()
  })

  it("downloads the server CSV for admins", async () => {
    mocks.isAdmin = true
    mocks.exportUpdatesOptIn.mockResolvedValue("email\nada@example.com\n")
    render(<UpdatesOptInExportButton />)
    await userEvent.click(
      screen.getByRole("button", { name: "Export updates opt-ins (CSV)" }),
    )
    await waitFor(() =>
      expect(mocks.downloadCsv).toHaveBeenCalledWith(
        "updates-opt-ins",
        "email\nada@example.com\n",
      ),
    )
  })
})
