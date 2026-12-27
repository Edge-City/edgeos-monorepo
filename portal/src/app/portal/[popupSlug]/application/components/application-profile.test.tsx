import { cleanup, render, screen } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"
import type {
  ApplicationFormSchema,
  FormFieldSchema,
} from "@/types/form-schema"
import { ApplicationProfile } from "./application-profile"

vi.mock("@/hooks/useAuth", () => ({
  default: () => ({
    user: { first_name: "Ash", last_name: "Example", email: "ash@example.com" },
  }),
}))
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}))

afterEach(cleanup)

const schema: ApplicationFormSchema = {
  sections: [],
  base_fields: {},
  custom_fields: {},
}
const field: FormFieldSchema = { type: "text", label: "Name", required: false }

it("shows profile identity and an edit link when no base fields are configured", () => {
  render(<ApplicationProfile schema={schema} />)
  expect(screen.getByText("Ash")).toBeTruthy()
  expect(screen.getByText("Example")).toBeTruthy()
  expect(screen.getByText("ash@example.com")).toBeTruthy()
  expect(screen.getByRole("link").getAttribute("href")).toBe("/portal/profile")
})

it("leaves configured identity fields to the form", () => {
  render(
    <ApplicationProfile
      schema={{
        ...schema,
        base_fields: { first_name: field },
        custom_fields: { email: field },
      }}
    />,
  )
  expect(screen.queryByText("Ash")).toBeNull()
  expect(screen.queryByText("ash@example.com")).toBeNull()
  expect(screen.getByText("Example")).toBeTruthy()
})

it("omits the profile section if the form asks for all three fields", () => {
  const base_fields = { first_name: field, last_name: field, email: field }
  const { container } = render(
    <ApplicationProfile schema={{ ...schema, base_fields }} />,
  )
  expect(container.childElementCount).toBe(0)
})
