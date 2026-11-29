// primitives.tsx — AI-Ready Workforce design contract (REFERENCE, not implementation).
//
// This file is the typed, executable spec for what every primitive in the app
// must look like and accept. Feature code does NOT import from here — it
// imports from `apps/app/components/ui/*` (shadcn, configured to match this
// contract). When shadcn's defaults disagree with the contract, extend the
// shadcn `cva` variant to match. Never fork around it.
//
// Precedence (DESIGN.md §0):
//   spec doc → DESIGN.md → tokens.ts → primitives.tsx (this file) → shadcn defaults.
//
// Each export below carries a JSDoc block describing the prop table, contract
// invariants, and a @see pointing at the production primitive. Cmd+click any
// import to land on the contract; cmd+click the @see to land on the shadcn impl.
//
// All visual values come from tokens.ts. If you need a value that's not in
// tokens.ts, add it there first (with spec approval), then use it here.

import * as React from 'react';
import {
  colors,
  type as t,
  space,
  density,
  radius,
  shadow,
  motion,
  layout,
  type ButtonVariant,
  type ButtonSize,
  type BadgeTone,
  type ShadowLevel,
} from './tokens';

// ═════════════════════════════════════════════════════════════════
// BUTTON
// ═════════════════════════════════════════════════════════════════

/**
 * Button — the only `<button>` you may use in feature code.
 *
 * Variants:
 *  - `primary` — accent bg, invert fg. **One per screen, max.** The principal action.
 *  - `ghost`   — transparent bg, accent text, accent-light border. Secondary actions; use for most actions.
 *  - `quiet`   — transparent bg, body text, no border. Borderless list rows and icon-only controls.
 *  - `neutral` — card bg, heading text, default border. Tertiary, dismissive, "Cancel".
 *  - `dark`    — heading bg, invert fg. **AI-action surfaces only** (Send, workspace Submit).
 *  - `info`    — blue text, blue-tinted border. **Only inside info banners.**
 *
 * Sizes (px height): `sm` 26 · `md` 32 (default) · `lg` 40.
 *
 * Production primitive: `apps/app/components/ui/button.tsx` (shadcn).
 * @see DESIGN.md §4 "Buttons" for invariants.
 *
 * @example
 * ```tsx
 * <Button variant="primary" size="md">Submit score</Button>
 * <Button variant="ghost" size="sm" icon={<RotateCcwIcon />}>Reset</Button>
 * ```
 */
interface ButtonProps extends Omit<React.ComponentProps<'button'>, 'size'> {
  /** Visual + semantic role. See variant table above. Default: `ghost`. */
  variant?: ButtonVariant;
  /** Density tier. `md` = 32px, the default. Use `sm` for top chrome / table actions. */
  size?: ButtonSize;
  /** Leading icon (Lucide preferred). Auto-sized to 16px. */
  icon?: React.ReactNode;
  /** Trailing icon. Same constraints as `icon`. */
  iconRight?: React.ReactNode;
}

const buttonVariantStyle = (variant: ButtonVariant): React.CSSProperties => {
  switch (variant) {
    case 'primary':
      return { background: colors.accent.base, color: colors.text.invert, border: '1px solid transparent' };
    case 'ghost':
      return { background: 'transparent', color: colors.accent.base, border: `1px solid ${colors.accent.light}` };
    case 'quiet':
      return { background: 'transparent', color: colors.text.body, border: '1px solid transparent' };
    case 'neutral':
      return { background: colors.surface.card, color: colors.text.heading, border: `1px solid ${colors.border.default}` };
    case 'dark':
      return { background: colors.text.heading, color: colors.text.invert, border: '1px solid transparent' };
    case 'info':
      return { background: 'transparent', color: colors.status.info, border: `1px solid ${colors.status.infoBd}` };
  }
};

const buttonSizeStyle = (size: ButtonSize): React.CSSProperties => {
  const map = {
    sm: { height: density.buttonSm, padding: `0 ${space[4]}px`, ...t.buttonSm },
    md: { height: density.buttonMd, padding: `0 ${space[5]}px`, ...t.button },
    lg: { height: density.buttonLg, padding: `0 ${space[6]}px`, ...t.button },
  };
  return map[size];
};

const buttonStyle = (
  variant: ButtonVariant,
  size: ButtonSize,
  style?: React.CSSProperties,
): React.CSSProperties => ({
  ...buttonVariantStyle(variant),
  ...buttonSizeStyle(size),
  fontFamily: 'inherit',
  borderRadius: radius.control,
  cursor: 'pointer',
  display: 'inline-flex',
  alignItems: 'center',
  gap: space[2],
  whiteSpace: 'nowrap',
  transition: `background ${motion.duration.micro}ms ${motion.easing.standard}`,
  ...style,
});

export function Button({
  variant = 'ghost',
  size = 'md',
  icon,
  iconRight,
  children,
  style,
  ref,
  ...rest
}: ButtonProps) {
  return (
    <button
      type="button"
      ref={ref}
      style={buttonStyle(variant, size, style)}
      {...rest}
    >
      {icon}
      {children}
      {iconRight}
    </button>
  );
}

// ═════════════════════════════════════════════════════════════════
// BADGE
// ═════════════════════════════════════════════════════════════════

/**
 * Badge — short status label. Tone follows status semantic; never decorative.
 *
 * Tones:
 *  - `neutral` — default; metadata that doesn't fit another tone.
 *  - `success` — passed gate, hire decision.
 *  - `accent`  — AI / live state (the composer's Queued badge).
 *  - `ruby`    — failed gate, regression, no-hire.
 *  - `warn`    — drift, stale data, attention-needed (`--color-warn`, **never** alarmist red).
 *  - `navy`    — neutral metadata, structural tag.
 *  - `magenta` — rare; use only where specced.
 *  - `info`    — inside info banners only. Only components/ui/badge.tsx has it;
 *    this file's `BadgeTone` does not.
 *
 * **No more than 3 per row.** If you need more, you're using badges where you
 * should use a column.
 *
 * Production primitive: `apps/app/components/ui/badge.tsx` (shadcn).
 * @see DESIGN.md §4 "Badges".
 *
 * @example
 * ```tsx
 * <Badge tone="accent">Live</Badge>
 * <Badge tone="warn">Drift</Badge>
 * ```
 */
interface BadgeProps extends React.HTMLAttributes<HTMLSpanElement> {
  /** Status tone. See tone table above. Default: `neutral`. */
  tone?: BadgeTone;
  /** Optional leading glyph (typically a Lucide 12px icon). */
  icon?: React.ReactNode;
}

const badgeToneStyle = (tone: BadgeTone): React.CSSProperties => {
  switch (tone) {
    case 'neutral':
      return { background: colors.surface.card, color: colors.text.heading, border: `1px solid ${colors.surface.subtle}` };
    case 'success':
      return { background: colors.status.successBg, color: colors.status.successFg, border: `1px solid ${colors.status.successBd}` };
    case 'accent':
      return { background: colors.accent.tint, color: colors.accent.base, border: `1px solid ${colors.accent.soft}` };
    case 'ruby':
      return { background: colors.status.errorBg, color: colors.status.error, border: `1px solid ${colors.status.errorBd}` };
    case 'navy':
      return { background: colors.surface.sunken, color: colors.text.heading, border: `1px solid ${colors.border.default}` };
    case 'magenta':
      return { background: colors.decorative.magentaLt, color: '#c2458f', border: '1px solid #fcc2e8' };
    case 'warn':
      return { background: colors.status.warnBg, color: colors.status.warn, border: `1px solid ${colors.status.warnBd}` };
  }
};

const badgeStyle = (tone: BadgeTone, style?: React.CSSProperties): React.CSSProperties => ({
  display: 'inline-flex',
  alignItems: 'center',
  gap: space[1],
  padding: `2px ${space[3]}px`,
  borderRadius: radius.control,
  fontSize: 12,
  fontWeight: 400,
  fontFamily: 'inherit',
  whiteSpace: 'nowrap',
  ...badgeToneStyle(tone),
  ...style,
});

export const Badge: React.FC<BadgeProps> = ({ tone = 'neutral', icon, children, style, ...rest }) => (
  <span
    style={badgeStyle(tone, style)}
    {...rest}
  >
    {icon}
    {children}
  </span>
);

// ═════════════════════════════════════════════════════════════════
// SCORE METER
// ═════════════════════════════════════════════════════════════════

/**
 * ScoreMeter — five-segment whole-number score display for read-through
 * document surfaces. Tier-neutral by design: segments use the single accent,
 * never success/warn/ruby status colors.
 *
 * Score range: whole numbers `0`–`5`. Segment geometry is fixed at `18 × 6px`,
 * `3px` gap, `3px` radius. Filled segments use `--color-accent` at 85%
 * opacity; empty segments use `--color-surface-sunken`. Caption is tabular
 * `{score} / 5` in muted text.
 *
 * @see DESIGN.md §1 "Documents vs. tools" and §1 "Registers".
 *
 * @example
 * ```tsx
 * <ScoreMeter score={4} />
 * ```
 */
interface ScoreMeterProps {
  /** Whole number from 0 to 5. */
  score: number;
  /** Optional external label for call sites that need to tag a meter. */
  label?: string;
}

export const ScoreMeter: React.FC<ScoreMeterProps> = ({ score, label }) => (
  <div
    role="img"
    aria-label={`${score} out of 5`}
    data-label={label || undefined}
    style={{ display: 'inline-flex', alignItems: 'center', gap: space[2] }}
  >
    <span aria-hidden="true" style={{ display: 'inline-flex', gap: 3 }}>
      {[0, 1, 2, 3, 4].map((segment) => {
        const filled = segment < score;
        return (
          <span
            key={segment}
            aria-hidden="true"
            data-filled={filled ? 'true' : 'false'}
            style={{
              width: 18,
              height: 6,
              borderRadius: 3,
              background: filled ? colors.accent.base : colors.surface.sunken,
              opacity: filled ? 0.85 : 1,
            }}
          />
        );
      })}
    </span>
    <span style={{ ...t.captionTab, color: colors.text.muted }}>{score} / 5</span>
  </div>
);

// ═════════════════════════════════════════════════════════════════
// CARD
// ═════════════════════════════════════════════════════════════════

/**
 * Card — bordered surface with shadow. Default radius `6px`, border
 * `var(--color-border-default)`, shadow `ambient`.
 *
 * **Cards don't nest.** A card inside a card means the layout is wrong. Use a
 * section divider or a tinted background instead.
 *
 * Production primitive: `apps/app/components/ui/card.tsx` (shadcn).
 * @see DESIGN.md §4 "Cards".
 *
 * @example
 * ```tsx
 * <Card level="ambient">…</Card>
 * <Card inset>…</Card>  // for cards-inside-frames (no border/shadow)
 * ```
 */
interface CardProps extends React.HTMLAttributes<HTMLDivElement> {
  /** Shadow level. Default: `ambient`. Use `soft` inside dense panels. */
  level?: ShadowLevel;
  /** Removes border + shadow — for cards-inside-frames. Default: false. */
  inset?: boolean;
}

export const Card: React.FC<CardProps> = ({ level = 'ambient', inset = false, style, children, ...rest }) => (
  <div
    style={{
      background: colors.surface.card,
      border: inset ? 'none' : `1px solid ${colors.border.default}`,
      borderRadius: radius.card,
      boxShadow: inset ? 'none' : shadow[level],
      color: colors.text.heading,
      ...style,
    }}
    {...rest}
  >
    {children}
  </div>
);

// ═════════════════════════════════════════════════════════════════
// INPUT
// ═════════════════════════════════════════════════════════════════

/**
 * Input — single-line text input. Height 32, radius 4, border default.
 *
 * Focus state: 2px `--color-accent` outline, offset 2px — **no border-color
 * change** — the outline sits outside.
 *
 * Production primitive: `apps/app/components/ui/input.tsx` (shadcn).
 * @see DESIGN.md §4 "Inputs".
 *
 * @example
 * ```tsx
 * <Input placeholder="example.com" />
 * <Input invalid iconLeft={<SearchIcon />} />
 * ```
 */
interface InputProps extends React.ComponentProps<'input'> {
  /** When true, switches the border to `--color-ruby`. Pair with `<Field error>`. */
  invalid?: boolean;
  /** Icon at the inline-start edge. Width 20px slot reserved. */
  iconLeft?: React.ReactNode;
  /** Icon at the inline-end edge. */
  iconRight?: React.ReactNode;
}

const inputWrapperStyle = (
  invalid?: boolean,
  style?: React.CSSProperties,
): React.CSSProperties => ({
  display: 'inline-flex',
  alignItems: 'center',
  height: density.inputMd,
  padding: `0 ${space[3]}px`,
  background: colors.surface.card,
  border: `1px solid ${invalid ? colors.status.error : colors.border.default}`,
  borderRadius: radius.control,
  gap: space[2],
  ...style,
});

const insetInputStyle: React.CSSProperties = {
  flex: 1,
  minWidth: 0,
  border: 'none',
  background: 'transparent',
  color: colors.text.heading,
  fontFamily: 'inherit',
  ...t.body,
};

const inputStyle = (
  invalid?: boolean,
  style?: React.CSSProperties,
): React.CSSProperties => ({
  height: density.inputMd,
  padding: `0 ${space[3]}px`,
  background: colors.surface.card,
  border: `1px solid ${invalid ? colors.status.error : colors.border.default}`,
  borderRadius: radius.control,
  color: colors.text.heading,
  fontFamily: 'inherit',
  ...t.body,
  ...style,
});

export function Input({
  invalid,
  iconLeft,
  iconRight,
  style,
  ref,
  ...rest
}: InputProps) {
  if (iconLeft || iconRight) {
    return (
      <div
        style={inputWrapperStyle(invalid, style)}
      >
        {iconLeft}
        <input
          ref={ref}
          style={insetInputStyle}
          {...rest}
        />
        {iconRight}
      </div>
    );
  }
  return (
    <input
      ref={ref}
      style={inputStyle(invalid, style)}
      {...rest}
    />
  );
}

// ═════════════════════════════════════════════════════════════════
// LABEL + FIELD
// ═════════════════════════════════════════════════════════════════

/**
 * Field — wraps a control with label + hint/error. The label sits above the
 * control (weight 400, 13px, `--color-label`); hint/error sits below (12px,
 * `--color-body` for hint or `--color-ruby` for error).
 *
 * Production primitive: `apps/app/components/ui/field.tsx` (shadcn).
 *
 * @example
 * ```tsx
 * <Field label="Comments" htmlFor="comments" hint="Optional">
 *   <Textarea id="comments" rows={3} />
 * </Field>
 * ```
 */
interface FieldProps {
  label?: React.ReactNode;
  /** Associates the rendered label with its form control. */
  htmlFor?: string;
  hint?: React.ReactNode;
  /** Mutually exclusive with `hint` — error wins when both supplied. */
  error?: React.ReactNode;
  /** When true, renders a `*` after the label in `--color-ruby`. */
  required?: boolean;
  children: React.ReactNode;
}

export const Field: React.FC<FieldProps> = ({ label, htmlFor, hint, error, required, children }) => (
  <div style={{ display: 'flex', flexDirection: 'column', gap: space[2] }}>
    {label && (
      <label htmlFor={htmlFor} style={{ ...t.caption, color: colors.text.label, fontWeight: 400 }}>
        {label}
        {required && <span style={{ color: colors.status.error, marginLeft: 2 }}>*</span>}
      </label>
    )}
    {children}
    {(hint || error) && (
      <div style={{ ...t.captionSm, color: error ? colors.status.error : colors.text.body }}>
        {error || hint}
      </div>
    )}
  </div>
);

// ═════════════════════════════════════════════════════════════════
// AVATAR
// ═════════════════════════════════════════════════════════════════

/**
 * Avatar — initials disc. Round (`--radius-pill`). Default size 24px; use 28
 * for sidebar nav, 40 for headers.
 *
 * Production primitive: `apps/app/components/ui/avatar.tsx` (shadcn).
 * Set a custom background on `<AvatarFallback>` through `style`.
 *
 * @example
 * ```tsx
 * <Avatar size={24}>
 *   <AvatarFallback style={{ background: '#155E56' }}>RK</AvatarFallback>
 * </Avatar>
 * ```
 */
interface AvatarProps {
  /** 1–2 character initials, uppercase. */
  initials: string;
  /** Background hex. Defaults to `--color-accent` (pine). */
  color?: string;
  /** Diameter px. Default 24. */
  size?: number;
}

const avatarStyle = (color: string, size: number): React.CSSProperties => ({
  width: size,
  height: size,
  borderRadius: radius.pill,
  background: color,
  color: colors.text.invert,
  fontSize: Math.round(size * 0.42),
  fontWeight: 400,
  display: 'inline-flex',
  alignItems: 'center',
  justifyContent: 'center',
  flexShrink: 0,
});

export const Avatar: React.FC<AvatarProps> = ({ initials, color = colors.accent.base, size = 24 }) => (
  <div
    style={avatarStyle(color, size)}
  >
    {initials}
  </div>
);

// ═════════════════════════════════════════════════════════════════
// SEGMENTED CONTROL
// ═════════════════════════════════════════════════════════════════

/**
 * Segmented — small mutually-exclusive tab group. Used in top chrome to
 * switch between sibling views.
 *
 * Active option uses `--color-accent-tint` background with `--color-accent`
 * text. Inactive options use `--color-body`. Height 26px (sm button density).
 *
 * No production implementation. A second use site triggers extraction
 * to `components/ui/`.
 *
 * @example
 * ```tsx
 * <Segmented
 *   items={[{ value: 'matrix', label: 'Matrix' }, { value: 'time', label: 'κ over time' }]}
 *   value="matrix"
 *   onChange={setView}
 * />
 * ```
 */
interface SegmentedProps<T extends string> {
  items: ReadonlyArray<{ value: T; label: React.ReactNode }>;
  value: T;
  onChange: (v: T) => void;
}

const segmentedButtonStyle = (active: boolean, hasDivider: boolean): React.CSSProperties => ({
  padding: `${space[1]}px ${space[4]}px`,
  fontSize: 14,
  fontWeight: 400,
  fontFamily: 'inherit',
  color: active ? colors.accent.base : colors.text.body,
  background: active ? colors.accent.tint : 'transparent',
  border: 'none',
  borderRight: hasDivider ? `1px solid ${colors.border.default}` : 'none',
  cursor: 'pointer',
  height: density.buttonSm,
});

export function Segmented<T extends string>({ items, value, onChange }: SegmentedProps<T>) {
  return (
    <div
      role="tablist"
      style={{
        display: 'inline-flex',
        border: `1px solid ${colors.border.default}`,
        borderRadius: radius.control,
        overflow: 'hidden',
        background: colors.surface.card,
      }}
    >
      {items.map((it, i) => {
        const active = it.value === value;
        return (
          <button
            type="button"
            key={it.value}
            role="tab"
            aria-selected={active}
            onClick={() => onChange(it.value)}
            style={segmentedButtonStyle(active, i < items.length - 1)}
          >
            {it.label}
          </button>
        );
      })}
    </div>
  );
}

// ═════════════════════════════════════════════════════════════════
// APP CHROME — Sidebar / NavGroup / NavItem
// ═════════════════════════════════════════════════════════════════

/**
 * Sidebar — the canonical app shell left rail. Width fixed at
 * `--layout-sidebar` (224px). Main fills the remaining space.
 *
 * Compose with `<NavGroup>` + `<NavItem>` for the nav itself. The brand slot
 * sits at the top, padded `space[6]` × `space[5]`.
 *
 * @example
 * ```tsx
 * <Sidebar brand={<Logo />}>
 *   <NavGroup title="Workspace">
 *     <NavItem icon={<HomeIcon />} active>Dashboard</NavItem>
 *     <NavItem icon={<InboxIcon />} count={14}>Review queue</NavItem>
 *   </NavGroup>
 * </Sidebar>
 * ```
 */
export const Sidebar: React.FC<{ children: React.ReactNode; brand?: React.ReactNode }> = ({ children, brand }) => (
  <aside
    style={{
      width: layout.sidebarWidth,
      background: colors.surface.card,
      borderRight: `1px solid ${colors.border.default}`,
      display: 'flex',
      flexDirection: 'column',
      flexShrink: 0,
      height: '100%',
    }}
  >
    {brand && <div style={{ padding: `${space[6]}px ${space[5]}px ${space[4]}px` }}>{brand}</div>}
    <nav style={{ display: 'flex', flexDirection: 'column', flex: 1, minHeight: 0, overflow: 'auto' }}>{children}</nav>
  </aside>
);

export const NavGroup: React.FC<{ title?: string; children: React.ReactNode }> = ({ title, children }) => (
  <div style={{ marginTop: space[4] }}>
    {title && (
      <div
        style={{
          padding: `${space[2]}px ${space[5]}px`,
          fontSize: 14,
          color: colors.text.body,
          textTransform: 'uppercase',
          letterSpacing: 0.68,
          fontWeight: 500,
        }}
      >
        {title}
      </div>
    )}
    <div style={{ display: 'flex', flexDirection: 'column' }}>{children}</div>
  </div>
);

interface NavItemProps {
  icon?: React.ReactNode;
  active?: boolean;
  count?: number | string;
  children: React.ReactNode;
  onClick?: () => void;
  href?: string;
}

const navItemStyle = (active?: boolean): React.CSSProperties => ({
  display: 'flex',
  alignItems: 'center',
  gap: space[3],
  padding: `${space[2]}px ${space[5]}px`,
  height: density.rowSidebar,
  cursor: 'pointer',
  color: active ? colors.accent.base : colors.text.heading,
  fontSize: 16,
  fontWeight: active ? 400 : 300,
  background: active ? colors.accent.tint : 'transparent',
  borderLeft: active ? `2px solid ${colors.accent.base}` : '2px solid transparent',
  marginLeft: -2,
  textDecoration: 'none',
  border: 'none',
  textAlign: 'left',
  width: '100%',
  fontFamily: 'inherit',
});

export const NavItem: React.FC<NavItemProps> = ({ icon, active, count, children, onClick, href }) => {
  const Tag = (href ? 'a' : 'button') as React.ElementType;
  return (
    <Tag
      href={href}
      onClick={onClick}
      style={navItemStyle(active)}
    >
      <span style={{ width: 14, color: active ? colors.accent.base : colors.text.body, fontSize: 15, display: 'inline-flex' }}>
        {icon}
      </span>
      <span style={{ flex: 1 }}>{children}</span>
      {count !== undefined && <span style={{ fontSize: 14, color: colors.text.body }}>{count}</span>}
    </Tag>
  );
};

// ═════════════════════════════════════════════════════════════════
// PAGE HEADER
// ═════════════════════════════════════════════════════════════════

/**
 * PageHeader — top-of-page chrome. Breadcrumb, h1 (subLg type), optional
 * subtitle row, and actions slot on the right.
 *
 * The legacy employer page header was retired.
 *
 * @example
 * ```tsx
 * <PageHeader
 *   breadcrumb={[{ label: 'Workspace', href: '/' }, { label: 'Review queue' }]}
 *   title="Review queue"
 *   subtitle={<>14 submissions need action <Badge tone="ruby">2 flagged</Badge></>}
 *   actions={<Button variant="primary" size="sm">New batch</Button>}
 * />
 * ```
 */
interface PageHeaderProps {
  breadcrumb?: React.ReactNode;
  title: React.ReactNode;
  subtitle?: React.ReactNode;
  actions?: React.ReactNode;
}

export const PageHeader: React.FC<PageHeaderProps> = ({ breadcrumb, title, subtitle, actions }) => (
  <header
    style={{
      padding: `${space[6]}px ${space[7]}px ${space[5]}px`,
      borderBottom: `1px solid ${colors.border.default}`,
      background: colors.surface.canvas,
      display: 'flex',
      alignItems: 'flex-end',
      justifyContent: 'space-between',
      gap: space[5],
    }}
  >
    <div style={{ minWidth: 0 }}>
      {breadcrumb && (
        <div style={{ fontSize: 14, color: colors.text.body, marginBottom: space[2], display: 'flex', gap: space[2] }}>
          {breadcrumb}
        </div>
      )}
      <h1 style={{ ...t.subLg, color: colors.text.heading, margin: 0 }}>{title}</h1>
      {subtitle && (
        <div
          style={{
            ...t.bodyLight,
            color: colors.text.body,
            marginTop: space[2],
            display: 'flex',
            alignItems: 'center',
            gap: space[3],
            flexWrap: 'wrap',
          }}
        >
          {subtitle}
        </div>
      )}
    </div>
    {actions && <div style={{ display: 'flex', gap: space[3], flexShrink: 0 }}>{actions}</div>}
  </header>
);

// ═════════════════════════════════════════════════════════════════
// AI SURFACE — wrapper for AI-generated content
// ═════════════════════════════════════════════════════════════════

/**
 * AISurface — wrapper for AI-generated content. `--color-accent-tint`
 * background to distinguish from human-authored text.
 *
 * Contract (DESIGN.md §8 — non-negotiable):
 *  - **No model confidence scores.** Grounding comes from `basis` + evidence, not a self-reported number.
 *  - **Inputs are surfaced** when supplied via `basis` (e.g. "based on the scenario brief").
 *  - **No sparkles emoji** — uses the `Sparkle` SVG / Lucide `SparklesIcon` at 12px in `--color-accent`.
 *  - **No "AI is thinking..." with animated dots** — show deterministic progress instead.
 *  - **AI never auto-applies** — provide accept/reject `actions`, never a one-button apply.
 *    Scope: AISurface only. The workspace AI change card does not use AISurface;
 *    the assistant writes workspace files in the turn (DESIGN.md "AI change card").
 *
 * Production primitive: `apps/app/components/ui/ai-surface.tsx`.
 *
 * @example
 * ```tsx
 * <AISurface
 *   basis="based on the scenario brief"
 *   actions={<>
 *     <Button variant="dark" size="sm">Accept</Button>
 *     <Button variant="ghost" size="sm">Dismiss</Button>
 *   </>}
 * >
 *   Draft a reply that confirms the new delivery date…
 * </AISurface>
 * ```
 */
interface AISurfaceProps {
  /** Optional input basis line, e.g. "based on the scenario brief". */
  basis?: React.ReactNode;
  /** AI-generated content. Body type. */
  children: React.ReactNode;
  /** Action slot. **Always include accept + dismiss** (or equivalent), never one-button apply. */
  actions?: React.ReactNode;
}

export const AISurface: React.FC<AISurfaceProps> = ({ basis, children, actions }) => (
  <div
    style={{
      background: colors.accent.tint,
      border: `1px solid ${colors.accent.soft}`,
      borderRadius: radius.card,
      padding: space[5],
      display: 'flex',
      flexDirection: 'column',
      gap: space[3],
    }}
  >
    <div style={{ display: 'flex', alignItems: 'center', gap: space[3], color: colors.accent.base, ...t.captionSm }}>
      <Sparkle />
      <span style={{ fontWeight: 500 }}>Suggestion</span>
      {basis && (
        <>
          <span>·</span>
          <span>{basis}</span>
        </>
      )}
    </div>
    <div style={{ ...t.body, color: colors.text.heading }}>{children}</div>
    {actions && <div style={{ display: 'flex', gap: space[2], marginTop: space[1] }}>{actions}</div>}
  </div>
);

// ═════════════════════════════════════════════════════════════════
// ICONS — minimal hand-built set; for everything else, use Lucide.
// ═════════════════════════════════════════════════════════════════

export const Sparkle: React.FC<{ size?: number; color?: string }> = ({ size = 12, color = colors.accent.base }) => (
  <svg width={size} height={size} viewBox="0 0 12 12" fill="none">
    <path d="M6 0.5 L7 4.5 L11 5.5 L7 6.5 L6 10.5 L5 6.5 L1 5.5 L5 4.5 Z" fill={color} />
  </svg>
);

export const ChevronRight: React.FC<{ size?: number; color?: string }> = ({ size = 12, color = 'currentColor' }) => (
  <svg width={size} height={size} viewBox="0 0 12 12" fill="none">
    <path d="M4 2 L8 6 L4 10" stroke={color} strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
);

export const Check: React.FC<{ size?: number; color?: string }> = ({ size = 12, color = 'currentColor' }) => (
  <svg width={size} height={size} viewBox="0 0 12 12" fill="none">
    <path d="M2.5 6.5 L5 9 L9.5 3.5" stroke={color} strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
);

// ═════════════════════════════════════════════════════════════════
// UTILITIES
// ═════════════════════════════════════════════════════════════════

/**
 * Numeric — format a number with tabular figures (`tnum`) and fixed precision.
 * Use for κ, scores, percentages, timestamps — **anywhere column alignment
 * matters** (DESIGN.md §3 "Numerals are tabular. Always.").
 *
 * Tailwind equivalent: any element with class `tabular` (defined in globals.css).
 *
 * @example
 * ```tsx
 * <Numeric value={0.74} decimals={2} />        // → 0.74
 * <Numeric value={87} decimals={0} suffix="%" /> // → 87%
 * ```
 */
export const Numeric: React.FC<{ value: number; decimals?: number; suffix?: string }> = ({
  value,
  decimals = 2,
  suffix,
}) => (
  <span style={{ fontFeatureSettings: '"tnum"', fontVariantNumeric: 'tabular-nums' }}>
    {value.toFixed(decimals)}
    {suffix}
  </span>
);

/**
 * Visually-hidden label for screen readers.
 */
const srOnlyStyle: React.CSSProperties = {
  position: 'absolute',
  width: 1,
  height: 1,
  padding: 0,
  margin: -1,
  overflow: 'hidden',
  clip: 'rect(0, 0, 0, 0)',
  whiteSpace: 'nowrap',
  border: 0,
};

export const SrOnly: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <span
    style={srOnlyStyle}
  >
    {children}
  </span>
);
