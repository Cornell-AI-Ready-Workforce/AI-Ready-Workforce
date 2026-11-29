import { readFileSync } from "node:fs";
import { defineConfig, type OxlintOverride } from "oxlint";

// Scope import rules. Shared kernel modules import no scope; a scope imports
// shared modules and its own modules only. Route groups app/(candidate),
// app/tryout, app/dev and root app files compose scopes and have
// no rule. A later override replaces a rule's options per file, so each file
// matches one scope. Scopes are gitignore-style import groups: Oxlint ignores
// regex patterns that use lookahead, and a later "!" entry re-allows a path.
const tree = (...paths: string[]) => paths.flatMap((path) => [`@/${path}`, `@/${path}/**`]);
const RUNTIME = [...tree("components/candidate/cowork", "app/api/candidate"), "@/actions/session"];
const EVALUATION = ["@/components/candidate/**", ...tree("components/candidate/cowork").map((path) => `!${path}`),
  "@/actions/assessment-runs"];
const PLATFORM = tree("components/operator", "components/portal", "components/employer", "app/api/operator",
  "app/api/org-portal", "app/api/staff-auth");
const SCOPES: { name: string; files: string[]; denied: string[][]; exceptions?: Record<string, string[]> }[] = [
  {
    name: "Shared kernel",
    files: ["components/ui/**", "components/*.tsx", "design/**", "hooks/**", "lib/**"],
    denied: [RUNTIME, EVALUATION, PLATFORM],
    // Exceptions: file -> imports it may keep. Shrink-only: remove an entry in
    // the change that removes its import. A stale entry fails lint below.
    exceptions: {
      // Portal staff hook kept in shared hooks; moving it to components/portal removes this entry.
      "hooks/use-staff-management.ts": ["@/components/portal/portal-format", "@/components/portal/staff-table"],
    },
  },
  {
    name: "Candidate runtime scope",
    files: ["components/candidate/cowork/**", "app/api/candidate/**", "actions/session.ts"],
    denied: [EVALUATION, PLATFORM],
  },
  {
    name: "Evaluation scope",
    files: ["components/candidate/*.{ts,tsx}", "actions/assessment-runs.ts"],
    denied: [RUNTIME, PLATFORM],
  },
  {
    name: "Platform scope",
    files: ["components/operator/**", "components/portal/**", "components/employer/**", "app/(operator)/**",
      "app/(org-auth)/**", "app/(employer)/**", "app/l/**", "app/api/operator/**", "app/api/org-portal/**",
      "app/api/staff-auth/**"],
    denied: [RUNTIME, EVALUATION],
  },
];
// Oxlint's no-restricted-imports also checks import() with a literal source.
// One group per denied scope, so one scope's "!" entries cannot re-allow another scope.
const scopeImportRules = ({ name, denied }: (typeof SCOPES)[number], allowed: string[] = []): OxlintOverride["rules"] => {
  const patterns = [
    { regex: String.raw`(^|/)\.\.(/|$)`, message: "Use the @/ alias, not a parent-directory path, so scope import rules apply." },
    ...denied.map((scope) => ({ group: [...scope, ...allowed.map((spec) => `!${spec}`)],
      message: `${name}: import shared modules or this scope's own modules.` })),
  ];
  return { "no-restricted-imports": ["error", { patterns }] };
};
const staleExceptions = SCOPES.flatMap(({ exceptions = {} }) => Object.entries(exceptions).flatMap(([file, allowed]) =>
  allowed.filter((spec) => !readFileSync(new URL(file, import.meta.url), "utf8").includes(`"${spec}"`)).map((spec) => `${file}: ${spec}`)));
if (staleExceptions.length) throw new Error(`Remove stale scope import exceptions:\n${staleExceptions.join("\n")}`);
// The scope import test lints fixtures under a temporary root with these overrides.
export const scopeOverrides = SCOPES.flatMap((scope) => [
  { files: scope.files, rules: scopeImportRules(scope) },
  ...Object.entries(scope.exceptions ?? {}).map(([file, allowed]) => ({ files: [file], rules: scopeImportRules(scope, allowed) })),
]);

// Rules match eslint-config-next core-web-vitals and typescript, migrated with
// @oxlint/migrate. Oxlint runs react-hooks rules under the react plugin.
export default defineConfig({
  plugins: ["react", "nextjs", "typescript", "import", "jsx-a11y"],
  // Oxlint has no native rule for this Next.js check; run the ESLint plugin's rule.
  jsPlugins: [{ name: "next-js", specifier: "@next/eslint-plugin-next" }],
  categories: { correctness: "off" },
  env: { builtin: true, browser: true, node: true },
  ignorePatterns: [
    ".next/**",
    ".next-qa/**",
    ".next-live-*/**",
    ".next-verify/**",
    "next-prod-demo/**",
    "out/**",
    "build/**",
    "next-env.d.ts",
    "private-tests/**",
  ],
  rules: {
    "no-array-constructor": "error",
    "no-unused-expressions": "warn",
    "no-unused-vars": "warn",
    "next-js/no-location-assign-relative-destination": "warn",
    "nextjs/google-font-display": "warn",
    "nextjs/google-font-preconnect": "warn",
    "nextjs/next-script-for-ga": "warn",
    "nextjs/no-async-client-component": "warn",
    "nextjs/no-before-interactive-script-outside-document": "warn",
    "nextjs/no-css-tags": "warn",
    "nextjs/no-head-element": "warn",
    "nextjs/no-html-link-for-pages": "error",
    "nextjs/no-img-element": "warn",
    "nextjs/no-page-custom-font": "warn",
    "nextjs/no-styled-jsx-in-document": "warn",
    "nextjs/no-sync-scripts": "error",
    "nextjs/no-title-in-document-head": "warn",
    "nextjs/no-typos": "warn",
    "nextjs/no-unwanted-polyfillio": "warn",
    "nextjs/inline-script-id": "error",
    "nextjs/no-assign-module-variable": "error",
    "nextjs/no-document-import-in-page": "error",
    "nextjs/no-duplicate-head": "error",
    "nextjs/no-head-import-in-document": "error",
    "nextjs/no-script-component-in-head": "error",
    "typescript/ban-ts-comment": "error",
    "typescript/no-duplicate-enum-values": "error",
    "typescript/no-empty-object-type": "error",
    "typescript/no-explicit-any": "error",
    "typescript/no-extra-non-null-assertion": "error",
    "typescript/no-misused-new": "error",
    "typescript/no-namespace": "error",
    "typescript/no-non-null-asserted-optional-chain": "error",
    "typescript/no-require-imports": "error",
    "typescript/no-this-alias": "error",
    "typescript/no-unnecessary-type-constraint": "error",
    "typescript/no-unsafe-declaration-merging": "error",
    "typescript/no-unsafe-function-type": "error",
    "typescript/no-wrapper-object-types": "error",
    "typescript/prefer-as-const": "error",
    "typescript/prefer-namespace-keyword": "error",
    "typescript/triple-slash-reference": "error",
    "react/display-name": "error",
    "react/jsx-key": "error",
    "react/jsx-no-comment-textnodes": "error",
    "react/jsx-no-duplicate-props": "error",
    "react/jsx-no-undef": "error",
    "react/no-children-prop": "error",
    "react/no-danger-with-children": "error",
    "react/no-direct-mutation-state": "error",
    "react/no-find-dom-node": "error",
    "react/no-is-mounted": "error",
    "react/no-render-return-value": "error",
    "react/no-string-refs": "error",
    "react/no-unescaped-entities": "error",
    "react/require-render-return": "error",
    "import/no-anonymous-default-export": "warn",
    "jsx-a11y/alt-text": ["warn", { elements: ["img"], img: ["Image"] }],
    "jsx-a11y/aria-props": "warn",
    "jsx-a11y/aria-proptypes": "warn",
    "jsx-a11y/aria-unsupported-elements": "warn",
    "jsx-a11y/role-has-required-aria-props": "warn",
    "jsx-a11y/role-supports-aria-props": "warn",
    "react/rules-of-hooks": "error",
    "react/exhaustive-deps": "warn",
    "react/static-components": "error",
    "react/use-memo": "error",
    "react/preserve-manual-memoization": "error",
    "react/incompatible-library": "warn",
    "react/immutability": "error",
    "react/globals": "error",
    "react/refs": "error",
    "react/set-state-in-effect": "error",
    "react/error-boundaries": "error",
    "react/purity": "error",
    "react/set-state-in-render": "error",
    "react/unsupported-syntax": "warn",
  },
  overrides: [
    { files: ["**/*.ts", "**/*.tsx", "**/*.mts", "**/*.cts"],
      rules: { "no-var": "error", "prefer-const": "error", "prefer-rest-params": "error", "prefer-spread": "error" } },
    ...scopeOverrides,
  ],
});
