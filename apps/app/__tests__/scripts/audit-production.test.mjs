import { describe, expect, it } from "vitest"

import {
  assertPostcssOverride,
  compareSemver,
  REQUIRED_NEXT_POSTCSS_VERSION,
} from "../../scripts/audit-production.mjs"

const validPackageJson = {
  overrides: {
    next: {
      postcss: REQUIRED_NEXT_POSTCSS_VERSION,
    },
  },
}

const validPackageLock = {
  packages: {
    "node_modules/next": {
      dependencies: {
        postcss: "8.4.31",
      },
    },
    "node_modules/postcss": {
      version: REQUIRED_NEXT_POSTCSS_VERSION,
    },
  },
}

describe("audit-production dependency gates", () => {
  it("accepts the current Next PostCSS override and effective lockfile install", () => {
    expect(
      assertPostcssOverride({
        packageJson: validPackageJson,
        packageLock: validPackageLock,
      }),
    ).toEqual({
      overrideVersion: REQUIRED_NEXT_POSTCSS_VERSION,
      rootPostcssVersion: REQUIRED_NEXT_POSTCSS_VERSION,
      scopedNextPostcssVersion: null,
    })
  })

  it("rejects a missing Next PostCSS override", () => {
    expect(() =>
      assertPostcssOverride({
        packageJson: { overrides: {} },
        packageLock: validPackageLock,
      }),
    ).toThrow(/overrides\.next\.postcss/)
  })

  it("rejects an older effective lockfile PostCSS install", () => {
    expect(() =>
      assertPostcssOverride({
        packageJson: validPackageJson,
        packageLock: {
          packages: {
            "node_modules/postcss": {
              version: "8.4.31",
            },
          },
        },
      }),
    ).toThrow(/node_modules\/postcss/)
  })

  it("rejects an older nested Next PostCSS install if npm creates one", () => {
    expect(() =>
      assertPostcssOverride({
        packageJson: validPackageJson,
        packageLock: {
          packages: {
            "node_modules/postcss": {
              version: REQUIRED_NEXT_POSTCSS_VERSION,
            },
            "node_modules/next/node_modules/postcss": {
              version: "8.4.31",
            },
          },
        },
      }),
    ).toThrow(/next\/node_modules\/postcss/)
  })

  it("compares semantic versions numerically", () => {
    expect(compareSemver("8.5.15", "8.5.6")).toBe(1)
    expect(compareSemver("8.5.15", "8.5.15")).toBe(0)
    expect(compareSemver("8.4.31", "8.5.15")).toBe(-1)
  })

})
