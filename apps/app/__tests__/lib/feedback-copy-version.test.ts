import { createHash } from "node:crypto"
import { readFileSync } from "node:fs"
import path from "node:path"
import ts from "typescript"
import { expect, it } from "vitest"

const ROOT = path.resolve(__dirname, "../../../..")
const version = readFileSync(path.join(ROOT, "apps/api/app/services/feedback_assistant.py"), "utf8")
  .match(/^FEEDBACK_COPY_VERSION\s*=\s*["']([^"']+)["']/m)?.[1]
if (!version) throw new Error("Missing FEEDBACK_COPY_VERSION in feedback_assistant.py")

// Append new pairs when fixed copy changes. Never replace a published version's hash.
const FEEDBACK_COPY_SOURCE_SHA256: Record<string, string> = {
  "v0.1.13": "e7adef99cea6d6a7ead6829d5b5bf920dd20c811a234c0f2284d6d0ab69aa5fd",
  "v0.1.15": "c6f2cd4a9559e20ed7f3d67093e675df361b1a8869ff5b8fba48c6089f41bde7",
  // v0.1.16 retired the moves and legacy scorers: their writer copy and their report copy
  // (band, summary strip, generating and Output text), and added the retired-score message (L541-2).
  "v0.1.16": "008deadb084969f19b07d7c3b31f3bcdb99102d0d1e4e2d1c1d9155384df5947",
  // v0.1.17: the one-task report header and first chat chip, and no chat footer (L568, L575, L576).
  "v0.1.17": "f14cf1ea3e36813f4a8dcb15223486fc16398e38c839cc5fdd52cd5a77baa978",
  // v0.1.18: the wait film's pause button names, "Pause animation" and "Play animation" (L711).
  "v0.1.18": "f7c79e084dd98258b8aa7dcc9ba8b02e4b6c585e5b18b39710903533fbb6c3a4",
  // v0.1.19: the minimized chat's screen-reader names, "Minimize chat" and "New reply" (L787).
  "v0.1.19": "bb997a2cc780daa2624d48cbd099d64c00ea71a79ffad0f5a5cc1c4b17871de3",
}

const strings = (...names: string[]) => Object.fromEntries(names.map((name) => [name, null]))

// JSX text, JSX child literals, copy props, and exported scalar strings are
// automatic. Named tables/local strings also reach the UI through props, state,
// or callbacks; structured tables select only their displayed fields.
// Known limit: copy passed as a call argument or held in an unnamed local constant is not read.
const FRONTEND_COPY_SOURCES: Record<string, Record<string, string[] | null>> = {
  "apps/app/components/candidate/steps-report.tsx": strings(
    "REPORT_HEADING", "REFLECT_HEADING", "TOP_TIP_LABEL", "DID_WELL_LABEL", "DID_WELL_EMPTY",
    "WAYS_TO_IMPROVE_LABEL", "ADAPTIVE_FLEXIBILITY_LABEL", "CARDS_FAILED_ERROR", "links",
  ),
  "apps/app/components/candidate/session-feedback-view.tsx": strings(
    "TERMINAL_HEADING", "TERMINAL_BODY", "SURVEY_EXIT_HEADING", "SURVEY_EXIT_BODY", "LAUNCH_FAILED_ERROR",
    "OVERVIEW_LABEL", "PROCESS_GROUP_LABEL",
  ),
  "apps/app/components/candidate/completion-action.tsx": {},
  "apps/app/components/candidate/terminal-reaction-step.tsx": {}, // REACTION_FAILED_ERROR is an exported string.
  "apps/app/components/candidate/feedback-wait-copy.ts": strings(
    "SCORING_STEPPER_FOOTER", "WAIT_HEADLINES", "WAIT_LINES", "WAIT_COPY",
  ),
  "apps/app/components/candidate/session-reflection-view.tsx": strings(
    "LAUNCH_FAILED_ERROR", "REACTION_FAILED_ERROR", "DIMENSION_CARD_LEAD", "WAIT_HEADLINES", "WAIT_LINES", "WAIT_COPY",
  ),
  "apps/app/components/candidate/attempt-comparison-chart.tsx": {
    CHART_CONFIG: ["label"], MOVEMENT_HEADING: null, HIGHLIGHT_OPTIONS: ["label"],
  },
  "apps/app/components/candidate/feedback-usefulness-question.tsx": { FEEDBACK_USEFULNESS_OPTIONS: ["label"] },
  "apps/app/components/candidate/feedback-unavailable.tsx": {},
  "apps/app/components/candidate/self-reflection-form.tsx": {
    BONUS_PHRASE: null, FIELDS: ["label"], BLANK_FIELD_ERROR: null, SHORT_FIELD_ERROR: null, RECORD_FAILED_ERROR: null,
  },
  "apps/app/components/candidate/feedback-chat.tsx": strings(
    "HEADING", "COMPOSER_LABEL", "LOADING", "LOAD_FAILED", "TOO_LONG", "CLOSED", "MINIMIZE_LABEL", "TALK_LABEL", "talkMessage",
  ),
  "apps/app/components/candidate/feedback-chat-transcript.tsx": strings(
    "ASSISTANT_NAME", "RESPONDING", "STILL_WORKING", "SEND_FAILED", "REPLY_FAILED",
  ),
  "apps/app/components/candidate/feedback-chat-minimized.tsx": {},
  "apps/app/components/candidate/feedback-chat-chip-list.ts": strings("feedbackChatChips"),
  "apps/app/components/candidate/scoring-stepper.tsx": { SCORING_STEPS: ["label", "detail"] },
  "apps/app/components/candidate/wait-film.tsx": {}, // The pause button's name; the film file holds no text.
  "apps/app/components/candidate/wait-phase.ts": {}, // State transitions only; no current copy.
  "apps/app/components/candidate/begin-task-2.ts": { nextTaskSentence: null },
  "apps/app/components/candidate/begin-task-2-gaps.tsx": { SCORE_GAP: null },
  "apps/app/components/candidate/self-assessment-form.tsx": strings(
    "QUESTION", "LOW_END", "HIGH_END", "COMMENT_LABEL", "SAVE_LABEL", "SEE_FEEDBACK_LABEL", "NO_RATING_ERROR", "SAVE_FAILED_ERROR",
  ),
  "apps/app/lib/dimension-labels.ts": { DIMENSION_LABEL_OVERRIDES: null, DIMENSION_DEFINITIONS: null },
  "apps/app/components/ui/definition-gloss.tsx": {},
  "apps/app/components/ui/spinner.tsx": {},
  "apps/app/components/ui/chart.tsx": {},
  "apps/app/components/ui/prose.tsx": {},
  "apps/app/actions/assessment-runs.ts": {},
  "apps/app/lib/aiw/score-wait-read.ts": { candidateSafeDebriefError: null },
  "apps/app/lib/aiw/action-error.ts": {},
  "apps/app/lib/aiw/retired-score.ts": {},
}

function copySourceFingerprint(): string {
  const texts: string[] = []
  const seen = new Set<ts.Node>()
  const copyProps = new Set(["aria-label", "placeholder", "title", "alt", "label", "heading", "lead", "detail", "text", "error", "errorDetail"])

  function add(node: ts.Node, value: string) {
    if (!seen.has(node)) texts.push(value)
    seen.add(node)
  }

  function text(node: ts.Node | undefined) {
    if (!node) return
    if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) add(node, node.text)
    else if (ts.isTemplateExpression(node)) {
      add(node.head, node.head.text)
      for (const span of node.templateSpans) add(span.literal, span.literal.text)
    } else if (ts.isConditionalExpression(node)) {
      text(node.whenTrue)
      text(node.whenFalse)
    } else if (ts.isBinaryExpression(node)) {
      // Conditions/state names are not displayed by a short-circuit expression.
      if ([ts.SyntaxKind.BarBarToken, ts.SyntaxKind.QuestionQuestionToken, ts.SyntaxKind.PlusToken].includes(node.operatorToken.kind)) text(node.left)
      if ([ts.SyntaxKind.AmpersandAmpersandToken, ts.SyntaxKind.BarBarToken,
        ts.SyntaxKind.QuestionQuestionToken, ts.SyntaxKind.PlusToken].includes(node.operatorToken.kind)) text(node.right)
    } else if (ts.isAsExpression(node) || ts.isSatisfiesExpression(node) || ts.isParenthesizedExpression(node) || ts.isSpreadElement(node)) text(node.expression)
    else if (ts.isArrayLiteralExpression(node)) node.elements.forEach(text)
    else if (ts.isObjectLiteralExpression(node)) {
      for (const property of node.properties) if (ts.isPropertyAssignment(property)) text(property.initializer)
    }
  }

  for (const [relative, names] of Object.entries(FRONTEND_COPY_SOURCES)) {
    const source = readFileSync(path.join(ROOT, relative), "utf8")
    const file = ts.createSourceFile(relative, source, ts.ScriptTarget.Latest, true)
    if ((file as ts.SourceFile & { parseDiagnostics: readonly ts.Diagnostic[] }).parseDiagnostics.length) {
      throw new Error(`Cannot parse feedback copy in ${relative}`)
    }
    const found = new Set<string>()
    function selected(node: ts.Node | undefined, fields: string[] | null) {
      if (!node) return
      if (fields === null) text(node)
      else {
        function fieldsOnly(item: ts.Node) {
          if (ts.isPropertyAssignment(item) && fields?.includes(item.name.getText(file))) text(item.initializer)
          else ts.forEachChild(item, fieldsOnly)
        }
        fieldsOnly(node)
      }
    }
    function visit(node: ts.Node) {
      if (ts.isJsxText(node)) {
        // JSX indentation/newlines are layout, not participant text.
        const value = node.text.replace(/\s+/g, " ").trim()
        if (value) add(node, value)
      } else if (ts.isJsxExpression(node) && !ts.isJsxAttribute(node.parent)) text(node.expression)
      else if (ts.isJsxAttribute(node) && copyProps.has(node.name.getText(file))) {
        text(node.initializer && ts.isJsxExpression(node.initializer) ? node.initializer.expression : node.initializer)
      } else if (ts.isPropertyAssignment(node) && copyProps.has(node.name.getText(file))) text(node.initializer)
      else if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name)) {
        const name = node.name.text
        if (Object.hasOwn(names, name)) {
          selected(node.initializer, names[name])
          found.add(name)
        } else if (ts.isVariableStatement(node.parent.parent) &&
          node.parent.parent.modifiers?.some((item) => item.kind === ts.SyntaxKind.ExportKeyword) &&
          node.initializer && ts.isStringLiteralLike(node.initializer)) text(node.initializer)
      } else if (ts.isFunctionDeclaration(node) && node.name && Object.hasOwn(names, node.name.text)) {
        function returns(item: ts.Node) {
          if (ts.isReturnStatement(item)) text(item.expression)
          else ts.forEachChild(item, returns)
        }
        returns(node)
        found.add(node.name.text)
      }
      ts.forEachChild(node, visit)
    }
    visit(file)
    for (const name of Object.keys(names)) if (!found.has(name)) throw new Error(`Missing guarded copy source ${relative}:${name}`)
  }
  return createHash("sha256").update(JSON.stringify(texts.filter((value) => value.trim()).sort())).digest("hex")
}

it("matches the fixed feedback copy version", () => {
  expect(copySourceFingerprint(),
    "Fixed feedback copy changed. Change FEEDBACK_COPY_VERSION and add a new version/hash pair " +
    "to feedback-copy-version.test.ts in the same commit. Never change an existing version's hash.",
  ).toBe(FEEDBACK_COPY_SOURCE_SHA256[version])
})
