import { describe, expect, it } from "vitest"

import { humanizeKey } from "@/lib/dimension-labels"

describe("humanizeKey", () => {
  it("uppercases known acronyms instead of title-casing them blindly", () => {
    expect(humanizeKey("data_qa")).toBe("Data QA")
    expect(humanizeKey("human_ai_collaboration")).toBe("Human AI Collaboration")
    expect(humanizeKey("sql_query_run")).toBe("SQL Query Run")
  })

  it("handles empty and edge inputs without leaking separators", () => {
    expect(humanizeKey("")).toBe("")
    expect(humanizeKey("__")).toBe("")
    expect(humanizeKey("data__qa")).toBe("Data QA")
  })
})
