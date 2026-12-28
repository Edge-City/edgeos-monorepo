import { afterEach, expect, it, vi } from "vitest"
import { lookupPopupTheme } from "./popup-theme"

afterEach(() => vi.unstubAllGlobals())

it("shares the public list across slugs, never across tenants", async () => {
  const theme = { preset: "warm_organic", custom_css_enabled: false }
  const request = vi
    .fn()
    .mockResolvedValueOnce(
      Response.json([
        { slug: "winter", theme_config: theme },
        { slug: "summer", theme_config: null },
      ]),
    )
    .mockResolvedValueOnce(Response.json([]))
  vi.stubGlobal("fetch", request)

  expect(await lookupPopupTheme("a", "winter")).toEqual(theme)
  expect(await lookupPopupTheme("a", "summer")).toBeNull()
  expect(await lookupPopupTheme("a", "unknown")).toBeNull()
  expect(await lookupPopupTheme("b", "winter")).toBeNull()
  expect(request.mock.calls.map(([, options]) => options.headers)).toEqual([
    { "X-Tenant-Id": "a" },
    { "X-Tenant-Id": "b" },
  ])
})
