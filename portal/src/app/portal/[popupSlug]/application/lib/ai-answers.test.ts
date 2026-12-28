import { describe, expect, it } from "vitest"
import type {
  ApplicationFormSchema,
  FormFieldSchema,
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

const schema: ApplicationFormSchema = {
  sections: [
    {
      id: "money",
      label: "Scholarship",
      description: null,
      order: 1,
      kind: "scholarship",
    },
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
    newsletter: field("boolean", "Subscribe me to updates"),
    conduct: field("radio", "Do you agree to the code of conduct?", {
      options: ["Yes", "No"],
    }),
    group: field("textarea", "What would you bring to the group?"),
  },
}
const questions = aiQuestions(schema)
const reply = (answers: object) =>
  `\`\`\`json\n${JSON.stringify({ answers })}\n\`\`\``

describe("aiQuestions", () => {
  it("leaves uploads, signatures, consent and scholarship to the person", () => {
    expect(questions.map((q) => q.key)).toEqual([
      "first_name",
      "telegram",
      "gender",
      "building",
      "diet",
      "days",
      "arrival",
      "kids",
      "group",
    ])
  })
})

describe("parseAnswers", () => {
  it("reads answers out of a reply with chat around them", () => {
    const parsed = parseAnswers(
      `Sure! Here {is} a first pass:\n${reply({ first_name: "Old" })}\nFixed:\n${reply(
        {
          first_name: "Ada",
          telegram: "@ada",
          diet: ["vegan"],
          days: 5,
          kids: false,
          building: "A tool.\n\nFor <b>people</b>.",
          group: "",
        },
      )}\nGood luck {and} enjoy.`,
      questions,
    )
    expect(parsed).toEqual({
      ok: true,
      values: {
        first_name: "Ada",
        telegram: "ada",
        custom_diet: ["Vegan"],
        custom_days: "5",
        custom_kids: false,
        custom_building: "A tool.\n\nFor <b>people</b>.",
      },
    })
  })

  it("reads an unfenced reply", () => {
    expect(
      parseAnswers('Done: {"answers":{"first_name":"Ada"}} Bye', questions),
    ).toEqual({ ok: true, values: { first_name: "Ada" } })
  })

  it.each([
    "hello",
    '{"answers": {"first_name": "Ada",}}',
    '{"first_name": "Ada"}',
    reply({}),
  ])("finds nothing in %s", (text) => {
    expect(parseAnswers(text, questions)).toBeNull()
  })

  it("fills nothing when the prompt itself is pasted back", () => {
    expect(
      parseAnswers(buildPrompt("Help me", questions), questions),
    ).toBeNull()
  })

  it("rejects the whole reply for any bad answer", () => {
    expect(
      parseAnswers(
        reply({
          first_name: "Ada",
          diet: ["Keto"],
          arrival: "2026-02-30",
          rules: true,
          __proto__x: "y",
        }),
        questions,
      ),
    ).toEqual({
      ok: false,
      problems: [
        { name: "Diet", reason: "choice" },
        { name: "Arrival", reason: "invalid" },
        { name: "rules", reason: "unknown" },
        { name: "__proto__x", reason: "unknown" },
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
      custom_kids: false,
      telegram: "",
      gender: "Specify",
      gender_specify: "Agender",
    }
    expect(
      planMerge(current, {
        first_name: "Ada",
        custom_building: "Other words",
        custom_diet: ["Vegan"],
        custom_kids: true,
        telegram: "ada",
        gender: "Female",
      }),
    ).toEqual({
      fill: ["custom_diet", "custom_kids", "telegram"],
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
