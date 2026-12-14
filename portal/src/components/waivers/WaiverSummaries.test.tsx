import { render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"
import type {
  WaiverPortalAttendee,
  WaiverPortalStatus,
  WaiverStatus,
} from "@/client"
import WaiverCheckInNotice from "./WaiverCheckInNotice"
import WaiverPassesEntry from "./WaiverPassesEntry"

const { useWaiverStatus } = vi.hoisted(() => ({ useWaiverStatus: vi.fn() }))
vi.mock("@/hooks/useWaiverStatus", () => ({ useWaiverStatus }))
vi.mock("@/providers/cityProvider", () => ({
  useCityProvider: () => ({ getCity: () => ({ slug: "synthetic-event" }) }),
}))
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}))

function attendee(id: string, status: WaiverPortalAttendee["status"]) {
  return {
    attendee_id: id,
    name: "Synthetic attendee",
    role: "self" as const,
    required: true,
    status,
  }
}

function showSummaries(
  attendees: WaiverPortalStatus["attendees"],
  checkInStatuses: WaiverStatus[],
  inPerson: WaiverPortalStatus["in_person_attendees"] = [],
) {
  useWaiverStatus.mockReturnValue({
    data: { version: { id: "v1" }, attendees, in_person_attendees: inPerson },
  })
  render(
    <>
      <WaiverPassesEntry />
      <WaiverCheckInNotice
        popupSlug="synthetic-event"
        statuses={checkInStatuses}
      />
    </>,
  )
}

function expectNotCovered() {
  expect(screen.queryByText("waivers.passes_ok")).toBeNull()
  expect(screen.queryByText("waivers.checkin_ok")).toBeNull()
}

describe("waiver summaries", () => {
  it("shows staff review for unverifiable evidence, not positive coverage", () => {
    showSummaries(
      [attendee("1", "signed"), attendee("2", "unverifiable")],
      ["signed", "unverifiable"],
    )
    expectNotCovered()
    expect(screen.getAllByText("waivers.status.unverifiable")).toHaveLength(2)
    expect(screen.getByText("waivers.unverifiable_row")).toBeTruthy()
    expect(screen.queryByText("waivers.banner_action")).toBeNull()
  })

  it("keeps the signing action when another attendee needs staff review", () => {
    showSummaries(
      [attendee("1", "missing"), attendee("2", "unverifiable")],
      ["missing", "unverifiable"],
    )
    expectNotCovered()
    expect(screen.getAllByText("waivers.status.unverifiable")).toHaveLength(2)
    expect(screen.getByText("waivers.banner_action")).toBeTruthy()
    expect(screen.getByText("waivers.checkin_prompt")).toBeTruthy()
  })

  it("shows in-person signing even when the online attendee signed", () => {
    showSummaries(
      [attendee("1", "signed")],
      ["signed", "missing"],
      [{ name: "Synthetic attendee", reason: "linked_minor" }],
    )
    expectNotCovered()
    expect(screen.getByText("waivers.in_person_title")).toBeTruthy()
    expect(screen.getByText("waivers.checkin_prompt")).toBeTruthy()
  })

  it("shows staff review for in-person attendees with unverifiable coverage", () => {
    showSummaries(
      [],
      ["unverifiable"],
      [{ name: "Synthetic attendee", reason: "staff_review" }],
    )
    expectNotCovered()
    expect(screen.getAllByText("waivers.status.unverifiable")).toHaveLength(2)
  })

  it("shows confirmation for a signed parent whose child has no active ticket", () => {
    showSummaries(
      [
        { ...attendee("parent", "signed"), name: "Parent" },
        {
          ...attendee("child", "missing"),
          name: "Managed Child",
          role: "minor",
          required: false,
        },
      ],
      ["signed"],
    )
    expect(screen.getByText("waivers.passes_ok")).toBeTruthy()
    expect(screen.getByText("waivers.checkin_ok")).toBeTruthy()
    expect(screen.queryByText("waivers.in_person_title")).toBeNull()
  })

  it("checks a selectable linked adult even outside the signing household", () => {
    showSummaries([attendee("1", "signed")], ["signed", "missing"])
    expect(screen.getByText("waivers.passes_ok")).toBeTruthy()
    expect(screen.getByText("waivers.checkin_prompt")).toBeTruthy()
    expect(screen.queryByText("waivers.checkin_ok")).toBeNull()
  })

  it("shows positive coverage for signed and approved legacy attendees only", () => {
    showSummaries(
      [
        attendee("1", "signed"),
        attendee("2", "legacy"),
        { ...attendee("3", "unverifiable"), required: false },
      ],
      ["signed", "legacy"],
    )
    expect(screen.getByText("waivers.passes_ok")).toBeTruthy()
    expect(screen.getByText("waivers.checkin_ok")).toBeTruthy()
  })
})
