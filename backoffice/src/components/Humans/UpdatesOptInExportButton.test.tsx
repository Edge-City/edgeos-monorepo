import { cleanup, render, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const mocks = vi.hoisted(() => ({
  role: "viewer",
  exportUpdatesOptIn: vi.fn(),
  downloadCsv: vi.fn(),
}))

vi.mock("@/client", () => ({
  HumansService: { exportUpdatesOptIn: mocks.exportUpdatesOptIn },
}))
vi.mock("@/hooks/useAuth", () => ({
  default: () => ({ user: { role: mocks.role } }),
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
  it.each(["superadmin", "operator", "viewer"])("is hidden for %s", (role) => {
    mocks.role = role
    render(<UpdatesOptInExportButton />)
    expect(screen.queryByRole("button")).toBeNull()
  })

  it("downloads the server CSV for admins", async () => {
    mocks.role = "admin"
    mocks.exportUpdatesOptIn.mockResolvedValue("email\nmember@example.com\n")
    render(<UpdatesOptInExportButton />)
    await userEvent.click(
      screen.getByRole("button", { name: "Export updates opt-ins (CSV)" }),
    )
    await waitFor(() =>
      expect(mocks.downloadCsv).toHaveBeenCalledWith(
        "updates-opt-ins",
        "email\nmember@example.com\n",
      ),
    )
  })
})
