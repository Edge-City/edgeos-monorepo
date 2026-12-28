import { describe, expect, it } from "vitest"
import type {
  ApplicationFormSchema,
  FormFieldSchema,
  FormSectionKind,
} from "@/types/form-schema"
import {
  aiQuestions,
  buildPrompt,
  formChanges,
  parseAnswers,
  planMerge,
} from "./ai-answers"

const field = (
  type: FormFieldSchema["type"],
  label: string,
  extra: Partial<FormFieldSchema> = {},
): FormFieldSchema => ({ type, label, required: false, ...extra })

const section = (id: string, label: string, kind = "standard") => ({
  id,
  label,
  description: null,
  order: 1,
  kind: kind as FormSectionKind,
})

const schema: ApplicationFormSchema = {
  sections: [
    section("money", "Scholarship", "scholarship"),
    section("legal", "Terms and consent"),
  ],
  base_fields: {
    first_name: field("text", "First name", { required: true }),
    telegram: field("text", "Telegram"),
    gender: field("select", "Gender", { options: ["Female", "Specify"] }),
    scholarship_details: field("textarea", "Why", { section_id: "money" }),
  },
  custom_fields: {
    building: field("textarea", "What are you building?"),
    diet: field("multiselect", "Diet", { options: ["Vegan", "Halal"] }),
    days: field("number", "Days"),
    arrival: field("date", "Arrival", { min_date: "2027-01-01" }),
    kids: field("boolean", "Bringing kids?"),
    photo: field("image_upload", "Photo"),
    sig: field("signature", "Sign here"),
    rules: field("boolean", "I have read the house rules", { required: true }),
    waiver: field("radio", "Choose one", {
      options: ["Yes", "No"],
      section_id: "legal",
    }),
    typed: field("text", "Type your signature"),
    group: field("textarea", "What would you bring to the group?"),
  },
}
const questions = aiQuestions(schema)
const parse = (text: string) => parseAnswers(text, questions, schema)
const reply = (answers: object) =>
  `\`\`\`json\n${JSON.stringify({ answers })}\n\`\`\``

describe("aiQuestions", () => {
  it("leaves checkboxes, uploads, signatures, consent and scholarship to the person", () => {
    expect(questions.map((q) => q.key)).toEqual([
      "first_name",
      "telegram",
      "gender",
      "building",
      "diet",
      "days",
      "arrival",
      "group",
    ])
  })
})

describe("parseAnswers", () => {
  it("reads answers out of a reply with chat around them", () => {
    const parsed = parse(
      `Sure! Here {is} a first pass:\n${reply({ first_name: "Old" })}\nFixed:\n${reply(
        {
          first_name: "Ada",
          telegram: "@ada",
          diet: ["vegan"],
          days: 5,
          building: "A tool.\n\nFor <b>people</b>.",
          group: "",
        },
      )}\nGood luck {and} enjoy.`,
    )
    expect(parsed).toEqual({
      skipped: [],
      values: {
        first_name: "Ada",
        telegram: "ada",
        custom_diet: ["Vegan"],
        custom_days: "5",
        custom_building: "A tool.\n\nFor <b>people</b>.",
      },
    })
  })

  it("reads an unfenced reply", () => {
    expect(parse('Done: {"answers":{"first_name":"Ada"}} Bye')?.values).toEqual(
      { first_name: "Ada" },
    )
  })

  it.each([
    "hello",
    '{"answers": {"first_name": "Ada",}}',
    '{"first_name": "Ada"}',
    reply({}),
  ])("finds nothing in %s", (text) => {
    expect(parse(text)).toBeNull()
  })

  it("fills nothing when the prompt itself is pasted back", () => {
    expect(parse(buildPrompt("Help me", questions))).toBeNull()
  })

  it("keeps the good answers and names the rest", () => {
    expect(
      parse(
        reply({
          first_name: "Ada",
          diet: ["Vegan", "Keto"],
          arrival: "2026-02-30",
          rules: true,
          kids: false,
          made_up: "y",
        }),
      ),
    ).toEqual({
      values: { first_name: "Ada" },
      skipped: [
        { name: "Diet", target: "custom_diet" },
        { name: "Arrival", target: "custom_arrival" },
        { name: "I have read the house rules", target: "custom_rules" },
        { name: "Bringing kids?", target: "custom_kids" },
        { name: "made_up" },
      ],
    })
  })
})

describe("merging", () => {
  it("fills empty fields and asks before replacing typed ones", () => {
    const current = {
      first_name: "Ada",
      custom_building: "My own words",
      custom_diet: [],
      telegram: "",
      gender: "Specify",
      gender_specify: "Agender",
    }
    expect(
      planMerge(current, {
        first_name: "Ada",
        custom_building: "Other words",
        custom_diet: ["Vegan"],
        telegram: "ada",
        gender: "Female",
      }),
    ).toEqual({
      fill: ["custom_diet", "telegram"],
      conflicts: [
        {
          target: "custom_building",
          current: "My own words",
          incoming: "Other words",
        },
        { target: "gender", current: "Agender", incoming: "Female" },
      ],
    })
  })

  it("stores an unlisted gender the way the form does", () => {
    const gender = questions.find((q) => q.key === "gender")
    if (!gender) throw new Error("missing")
    expect(formChanges(gender, "Agender")).toEqual([
      ["gender", "Specify"],
      ["gender_specify", "Agender"],
    ])
  })
})
