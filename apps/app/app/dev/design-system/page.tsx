import { connection } from "next/server"
import { RotateCcwIcon, SparklesIcon } from "lucide-react"

import { AISurface } from "@/components/ui/ai-surface"
import { Avatar, AvatarFallback } from "@/components/ui/avatar"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Kbd } from "@/components/ui/kbd"
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip"

export const instant = false

/**
 * Dev-only design system index. One page where you can see every primitive
 * in every variant. Use as the
 * canonical answer to "do we already have a primitive for this?" before
 * rolling a one-off.
 *
 * Pairs with:
 *   - DESIGN.md (rules of engagement)
 *   - apps/app/design/tokens.ts (canonical values)
 *   - apps/app/design/primitives.tsx (typed contract)
 */
export default async function DesignSystemPage() {
  await connection()

  return (
    <TooltipProvider delay={150}>
      <main className="min-h-screen bg-[var(--color-canvas)] text-[var(--color-heading)]">
        <Header />
        <div className="mx-auto max-w-[1200px] px-8 pb-24">
          <Section title="Color tokens" eyebrow="01">
            <ColorTokens />
          </Section>
          <Section title="Radius / shadow / motion" eyebrow="02">
            <SystemTokens />
          </Section>
          <Section title="Type scale" eyebrow="03">
            <TypeScale />
          </Section>
          <Section title="Buttons" eyebrow="04">
            <ButtonsCatalog />
          </Section>
          <Section title="Badges" eyebrow="05">
            <BadgesCatalog />
          </Section>
          <Section title="Avatar" eyebrow="06">
            <AvatarCatalog />
          </Section>
          <Section title="Tooltip + Kbd" eyebrow="07">
            <TooltipCatalog />
          </Section>
          <Section title="AI surface" eyebrow="08">
            <AISurfaceCatalog />
          </Section>
          <Footer />
        </div>
      </main>
    </TooltipProvider>
  )
}

// ─────────────────────────────────────────────────────────────────
// Layout
// ─────────────────────────────────────────────────────────────────

function Header() {
  return (
    <header className="border-b border-[var(--color-border-default)] bg-[var(--color-surface-subtle)]">
      <div className="mx-auto flex max-w-[1200px] items-baseline justify-between gap-6 px-8 py-7">
        <div>
          <div className="mb-1 text-[12px] font-medium tracking-[0.06em] text-[var(--color-body)] uppercase">
            AI-Ready Workforce · design system
          </div>
          <h1 className="text-[32px] leading-none font-light tracking-[-0.68px] text-[var(--color-heading)]">
            What we have, configured to the contract.
          </h1>
          <p className="mt-2 max-w-[680px] text-[16px] leading-[1.5] text-[var(--color-body)]">
            Every primitive in every variant. If something isn&apos;t here, ask before you build
            it — extend the existing primitive instead.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Badge variant="accent">
            <span className="font-mono">v1</span>
          </Badge>
          <Badge variant="navy">dev only</Badge>
        </div>
      </div>
    </header>
  )
}

function Section({
  title,
  eyebrow,
  children,
}: {
  title: string
  eyebrow: string
  children: React.ReactNode
}) {
  return (
    <section className="border-b border-[var(--color-border-default)] py-10">
      <div className="mb-5 flex items-baseline gap-3">
        <span className="font-mono text-[12px] font-medium tracking-[0.06em] text-[var(--color-body)] uppercase">
          {eyebrow}
        </span>
        <h2 className="text-[22px] leading-none font-light tracking-[-0.34px] text-[var(--color-heading)]">
          {title}
        </h2>
      </div>
      {children}
    </section>
  )
}

function Footer() {
  return (
    <div className="pt-10 text-[12px] text-[var(--color-body)]">
      Sources: <code className="font-mono">DESIGN.md</code>,{" "}
      <code className="font-mono">apps/app/design/tokens.ts</code>,{" "}
      <code className="font-mono">apps/app/design/primitives.tsx</code>.
    </div>
  )
}

// ─────────────────────────────────────────────────────────────────
// Token swatches
// ─────────────────────────────────────────────────────────────────

const COLOR_GROUPS: Array<{
  label: string
  swatches: Array<{ name: string; cssVar: string; value: string; on?: "light" | "dark" }>
}> = [
  {
    label: "Text",
    swatches: [
      { name: "heading", cssVar: "--color-heading", value: "#33312c" },
      { name: "label",   cssVar: "--color-label",   value: "#4a443b" },
      { name: "body",    cssVar: "--color-body",    value: "#6b655b" },
      { name: "muted",   cssVar: "--color-muted",   value: "#a49f92" },
      { name: "invert",  cssVar: "--color-invert",  value: "#ffffff", on: "dark" },
    ],
  },
  {
    label: "Accent",
    swatches: [
      { name: "accent",     cssVar: "--color-accent",     value: "#155E56", on: "dark" },
      { name: "hover",      cssVar: "--color-accent-hover", value: "#124f49", on: "dark" },
      { name: "deep",       cssVar: "--color-accent-deep", value: "#0e3f3a", on: "dark" },
      { name: "soft",       cssVar: "--color-accent-soft", value: "#d4e7e3" },
      { name: "tint",       cssVar: "--color-accent-tint", value: "rgba(21,94,86,0.06)" },
      { name: "tint-hi",    cssVar: "--color-accent-tint-hi", value: "rgba(21,94,86,0.12)" },
    ],
  },
  {
    label: "Status",
    swatches: [
      { name: "success-fg", cssVar: "--color-success-fg", value: "#1a7a37" },
      { name: "success-bg", cssVar: "--color-success-bg", value: "rgba(26,127,55,0.12)" },
      { name: "ruby",       cssVar: "--color-ruby",       value: "#b3261e" },
      { name: "ruby-bg",    cssVar: "--color-ruby-bg",    value: "rgba(179,38,30,0.08)" },
      { name: "warn",       cssVar: "--color-warn",       value: "#9a6700" },
      { name: "warn-fg",    cssVar: "--color-warn-fg",    value: "#976100" },
      { name: "warn-bg",    cssVar: "--color-warn-bg",    value: "rgba(154,103,0,0.10)" },
      { name: "info",       cssVar: "--color-info",       value: "#2f6a7a" },
    ],
  },
  {
    label: "Surfaces / borders",
    swatches: [
      { name: "canvas",         cssVar: "--color-canvas",         value: "#f7f4ec" },
      { name: "surface-subtle", cssVar: "--color-surface-subtle", value: "#f2ede2" },
      { name: "surface-sunken", cssVar: "--color-surface-sunken", value: "#efeadf" },
      { name: "border-default", cssVar: "--color-border-default", value: "#e5dfd2" },
      { name: "border-control", cssVar: "--color-border-control", value: "#999385" },
      { name: "border-strong",  cssVar: "--color-border-strong",  value: "#cfc7b4" },
    ],
  },
]

function ColorTokens() {
  return (
    <div className="grid gap-6 lg:grid-cols-2">
      {COLOR_GROUPS.map((g) => (
        <div key={g.label}>
          <div className="mb-2 text-[12px] font-medium tracking-[0.06em] text-[var(--color-body)] uppercase">
            {g.label}
          </div>
          <div className="grid grid-cols-1 gap-2">
            {g.swatches.map((s) => (
              <div
                key={s.name}
                className="grid grid-cols-[40px_1fr_auto] items-center gap-3 rounded-[var(--radius-control)] border border-[var(--color-border-default)] bg-[var(--color-canvas)] px-3 py-2"
              >
                <span
                  aria-hidden="true"
                  className="h-7 w-10 rounded-[3px] border border-[var(--color-border-default)]"
                  style={{ background: `var(${s.cssVar})` }}
                />
                <div className="font-mono text-[12px] leading-tight">
                  <div className="text-[var(--color-heading)]">{s.name}</div>
                  <div className="text-[var(--color-body)]">var({s.cssVar})</div>
                </div>
                <div className="font-mono text-[11px] text-[var(--color-body)]">
                  {s.value}
                </div>
              </div>
            ))}
          </div>
        </div>
      ))}
    </div>
  )
}

// ─────────────────────────────────────────────────────────────────
// Radius / shadow / motion
// ─────────────────────────────────────────────────────────────────

function SystemTokens() {
  return (
    <div className="grid gap-6 lg:grid-cols-3">
      <Spec
        title="Radius"
        rows={[
          ["control", "4px", "buttons, inputs, score cells"],
          ["card",    "6px", "panels, surfaces, callouts"],
          ["pill",    "99px", "avatars, status dots only"],
        ]}
      />
      <Spec
        title="Shadow"
        rows={[
          ["soft",    "ambient surface lift", "cards on white"],
          ["ambient", "slightly heavier",     "default cards"],
          ["card",    "popovers",             "tooltips"],
          ["deep",    "modals / sheets",      "overlays"],
        ]}
      />
      <Spec
        title="Motion"
        rows={[
          ["120ms", "ease-standard",  "hover, focus, score cell fill"],
          ["180ms", "ease-out",       "heat shift, color tweens"],
          ["240ms", "ease-standard",  "drawer/modal entry"],
          ["280ms", "ease-numeric",   "κ recompute"],
          ["400ms", "ease-numeric",   "score composite tween"],
        ]}
      />
    </div>
  )
}

function Spec({
  title,
  rows,
}: {
  title: string
  rows: Array<[string, string, string]>
}) {
  return (
    <div>
      <div className="mb-2 text-[12px] font-medium tracking-[0.06em] text-[var(--color-body)] uppercase">
        {title}
      </div>
      <div className="rounded-[var(--radius-card)] border border-[var(--color-border-default)] bg-[var(--color-canvas)]">
        {rows.map(([k, v, note], i) => (
          <div
            key={k}
            className={[
              "grid grid-cols-[80px_120px_1fr] gap-3 px-3 py-2 text-[14px]",
              i === 0 ? "" : "border-t border-[var(--color-border-default)]",
            ].join(" ")}
          >
            <span className="font-mono text-[var(--color-heading)]">{k}</span>
            <span className="font-mono text-[var(--color-body)]">{v}</span>
            <span className="text-[var(--color-body)]">{note}</span>
          </div>
        ))}
      </div>
    </div>
  )
}

// ─────────────────────────────────────────────────────────────────
// Type scale
// ─────────────────────────────────────────────────────────────────

const TYPE_SAMPLES: Array<{
  name: string
  className: string
  size: string
  weight: string
  use: string
}> = [
  { name: "hero",      className: "text-[63px] leading-none font-light tracking-[-1.58px]", size: "56px", weight: "300", use: "section opener (rare)" },
  { name: "displayLg", className: "text-[54px] leading-tight font-light tracking-[-1.08px]", size: "48px", weight: "300", use: "composite numeral" },
  { name: "section",   className: "text-[36px] leading-tight font-light tracking-[-0.72px]", size: "32px", weight: "300", use: "page title, cohort κ" },
  { name: "subLg",     className: "text-[29px] leading-tight font-light tracking-[-0.29px]", size: "26px", weight: "300", use: "page header" },
  { name: "sub",       className: "text-[25px] leading-tight font-light tracking-[-0.25px]", size: "22px", weight: "300", use: "summary stat" },
  { name: "bodyLg",    className: "text-[20px] leading-[1.4] font-light", size: "18px", weight: "300", use: "subhead body" },
  { name: "body",      className: "text-[18px] leading-[1.4]", size: "16px", weight: "400", use: "default body" },
  { name: "caption",   className: "text-[15px]", size: "13px", weight: "400", use: "labels, table cells" },
  { name: "captionSm", className: "text-[14px] leading-[1.33]", size: "12px", weight: "400", use: "metadata" },
  { name: "micro",     className: "text-[11px] tracking-[0.11px] font-light uppercase", size: "10px", weight: "300", use: "section eyebrows" },
]

function TypeScale() {
  return (
    <div className="grid gap-4">
      {TYPE_SAMPLES.map((s) => (
        <div
          key={s.name}
          className="grid grid-cols-[160px_1fr_auto] items-baseline gap-6 border-b border-[var(--color-border-default)] pb-3 last:border-b-0"
        >
          <span className="font-mono text-[12px] text-[var(--color-body)]">
            {s.name}
          </span>
          <span className={`tabular ${s.className} text-[var(--color-heading)]`}>
            The quick brown fox jumps
          </span>
          <span className="font-mono text-[11px] text-[var(--color-body)]">
            {s.size} / {s.weight} · {s.use}
          </span>
        </div>
      ))}
    </div>
  )
}

// ─────────────────────────────────────────────────────────────────
// Buttons catalog
// ─────────────────────────────────────────────────────────────────

const BUTTON_VARIANTS = ["primary", "ghost", "neutral", "dark", "info"] as const
const BUTTON_SIZES = ["sm", "md", "lg"] as const

function ButtonsCatalog() {
  return (
    <div className="grid gap-4">
      <div className="text-[14px] text-[var(--color-body)]">
        Contract: one <code className="font-mono">primary</code> per screen, max.{" "}
        <code className="font-mono">ghost</code> for most actions.{" "}
        <code className="font-mono">dark</code> reserved for AI-action surfaces.
        Legacy variants (default/outline/secondary/etc.) remain for unmigrated
        screens.
      </div>
      <div className="overflow-hidden rounded-[var(--radius-card)] border border-[var(--color-border-default)] bg-[var(--color-canvas)]">
        <div className="grid grid-cols-[80px_repeat(5,1fr)] border-b border-[var(--color-border-default)] bg-[var(--color-surface-subtle)] px-4 py-2 text-[11px] font-medium tracking-[0.06em] text-[var(--color-body)] uppercase">
          <div>size ↓ / variant →</div>
          {BUTTON_VARIANTS.map((v) => (
            <div key={v} className="font-mono">
              {v}
            </div>
          ))}
        </div>
        {BUTTON_SIZES.map((size) => (
          <div
            key={size}
            className="grid grid-cols-[80px_repeat(5,1fr)] items-center border-b border-[var(--color-border-default)] px-4 py-3 last:border-b-0"
          >
            <div className="font-mono text-[12px] text-[var(--color-body)]">
              {size}
            </div>
            {BUTTON_VARIANTS.map((variant) => (
              <div key={variant}>
                <Button variant={variant} size={size}>
                  {variant === "primary" ? "Submit score" : variant === "dark" ? "Apply" : "Cancel"}
                </Button>
              </div>
            ))}
          </div>
        ))}
      </div>
    </div>
  )
}

// ─────────────────────────────────────────────────────────────────
// Badges catalog
// ─────────────────────────────────────────────────────────────────

const BADGE_TONES = [
  { tone: "neutral", label: "Neutral" },
  { tone: "success", label: "Hire" },
  { tone: "accent",  label: "Live" },
  { tone: "ruby",    label: "Failed" },
  { tone: "warn",    label: "Drift" },
  { tone: "navy",    label: "anchor" },
  { tone: "magenta", label: "Special" },
  { tone: "info",    label: "Note" },
] as const

function BadgesCatalog() {
  return (
    <div className="grid gap-4">
      <div className="text-[14px] text-[var(--color-body)]">
        Tone follows status semantic — never decorative. Max 3 per row;
        otherwise the badge is doing column work.
      </div>
      <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
        {BADGE_TONES.map((b) => (
          <div
            key={b.tone}
            className="flex items-center justify-between rounded-[var(--radius-control)] border border-[var(--color-border-default)] bg-[var(--color-canvas)] px-3 py-2"
          >
            <Badge variant={b.tone}>{b.label}</Badge>
            <span className="font-mono text-[11px] text-[var(--color-body)]">
              {b.tone}
            </span>
          </div>
        ))}
      </div>
    </div>
  )
}

// ─────────────────────────────────────────────────────────────────
// Avatar
// ─────────────────────────────────────────────────────────────────

function AvatarCatalog() {
  return (
    <div className="flex items-end gap-6">
      {[
        { size: "size-6",  label: "24px · matrix" },
        { size: "size-7",  label: "28px · sidebar" },
        { size: "size-8",  label: "32px · default" },
        { size: "size-10", label: "40px · header" },
      ].map((s) => (
        <div key={s.size} className="flex flex-col items-center gap-2">
          <Avatar className={s.size}>
            <AvatarFallback
              className="text-[11px] font-medium text-[var(--color-invert)]"
              style={{ background: "var(--color-accent)" }}
            >
              MK
            </AvatarFallback>
          </Avatar>
          <span className="font-mono text-[11px] text-[var(--color-body)]">
            {s.label}
          </span>
        </div>
      ))}
    </div>
  )
}

// ─────────────────────────────────────────────────────────────────
// Tooltip + Kbd
// ─────────────────────────────────────────────────────────────────

function TooltipCatalog() {
  return (
    <div className="flex items-center gap-4">
      <Tooltip>
        <TooltipTrigger
          render={
            <Button variant="neutral" size="sm">
              Hover me
            </Button>
          }
        />
        <TooltipContent>Calibration tooltip · contract radius + shadow</TooltipContent>
      </Tooltip>
      <Tooltip>
        <TooltipTrigger
          render={
            <Button variant="ghost" size="sm">
              Submit
            </Button>
          }
        />
        <TooltipContent>
          Submit score <Kbd>⌘</Kbd>
          <Kbd>↵</Kbd>
        </TooltipContent>
      </Tooltip>
      <div className="flex items-center gap-1.5">
        <Kbd>⌘</Kbd>
        <Kbd>K</Kbd>
        <span className="text-[12px] text-[var(--color-body)]">standalone Kbd</span>
      </div>
    </div>
  )
}

// ─────────────────────────────────────────────────────────────────
// AI surface
// ─────────────────────────────────────────────────────────────────

function AISurfaceCatalog() {
  return (
    <div className="grid max-w-[680px] gap-4">
      <AISurface
        basis="based on 12 anchor cases"
        actions={
          <>
            <Button variant="dark" size="sm">
              <SparklesIcon aria-hidden="true" />
              Accept
            </Button>
            <Button variant="ghost" size="sm">
              <RotateCcwIcon aria-hidden="true" />
              Dismiss
            </Button>
          </>
        }
      >
        Re-anchor <em>Data interpretation</em>. Generate two new anchor
        responses at the 3.0 and 4.0 levels, then re-score the existing batch.
      </AISurface>
      <AISurface label="Model rationale">
        Memo proposes 12% list-price lift on Growth/Scale, supported by churn
        elasticity from the case data; weak treatment of competitor response.
        Independent rubric estimate 3.7 vs cohort median 4.0.
      </AISurface>
    </div>
  )
}
