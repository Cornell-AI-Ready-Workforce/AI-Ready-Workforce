// tokens.ts — AI-Ready Workforce design tokens
// Source of truth for color, type, spacing, shadow, motion.
// Do not edit values without spec approval.
//
// TypeScript imports these values directly:
//   import { colors, type, space, shadow, motion, radius } from '@/design/tokens';
//   <div style={{ background: colors.surface.card, padding: space[4] }} />
// CSS does not read this file. app/globals.css mirrors the color, radius,
// shadow, overlay and motion values as --aiw-* variables, and the portal
// register. app/(candidate)/candidate-surface.css mirrors the candidate
// register's fonts and radii. app/motion.css mirrors motion.easing.standard
// as --ease-standard. Change them together.

// ─────────────────────────────────────────────────────────────────
// COLORS
// ─────────────────────────────────────────────────────────────────
// Heading text, body text, borders, and warm paper surface do 90% of the work.
// Pine teal is the ONLY accent. Status colors are never alarmist.
// Palette: Pine (WS17, round2-consolidated) — warm paper ground, teal accent.

export const colors = {
  // text
  text: {
    heading: '#33312c', // h1–h6, primary content
    label:   '#4a443b', // form labels, table headers, emphasized inline
    body:    '#6b655b', // paragraph copy, secondary metadata
    muted:   '#a49f92', // tertiary, timestamps, hints
    invert:  '#ffffff', // text on dark / accent backgrounds
  },

  // surfaces
  surface: {
    canvas:    '#f7f4ec', // app background — warm paper ground
    card:      '#fffdf8', // card / panel background — warm surface
    subtle:    '#f2ede2', // tinted background — sidebar collapsed sections, code blocks
    sunken:    '#efeadf', // disabled fields, table zebra (rare)
    overlay:   'rgba(51, 49, 44, 0.4)', // modal backdrop
    dark:      '#1e1c17', // dark mode reserved
    brandDark: '#0f3d37', // marketing-only, not in app
  },

  // borders
  border: {
    default: '#e5dfd2', // every border, every divider
    strong:  '#cfc7b4', // emphasized inputs (rare)
    control: '#999385', // interactive boundaries; 3:1 on both light card registers
    focus:   '#155E56', // focus ring color
  },

  // accent — pine teal. THE accent. Use sparingly.
  accent: {
    base:   '#155E56', // primary buttons, active state, focus, selection
    hover:  '#124f49',
    deep:   '#0e3f3a', // pressed
    mid:    '#2b7d72', // accent-on-accent (rare)
    light:  '#a7ccc6', // borders on ghost buttons
    soft:   '#d4e7e3', // tinted backgrounds on hover/selected rows
    tint:   'rgba(21, 94, 86, 0.06)', // ~6% opacity — selected row, AI text bg
    tintHi: 'rgba(21, 94, 86, 0.12)', // ~12% — focused selected row
  },

  // status — never alarmist. Calibration drift is ochre, not red.
  status: {
    success:    '#1a7f37',
    successFg:  '#1a7a37',
    successBg:  'rgba(26, 127, 55, 0.12)',
    successBd:  'rgba(26, 127, 55, 0.30)',

    error:      '#b3261e', // gate failures, regressions
    errorFg:    '#b3261e',
    errorBg:    'rgba(179, 38, 30, 0.08)',
    errorBd:    'rgba(179, 38, 30, 0.25)',

    warn:       '#9a6700', // drift, stale, attention-needed — dark ochre
    warnFg:     '#976100',
    warnBg:     'rgba(154, 103, 0, 0.10)',
    warnBd:     'rgba(154, 103, 0, 0.28)',

    info:       '#2f6a7a',
    infoBd:     'rgba(47, 106, 122, 0.30)',
  },

  // decorative — the magenta badge tone. Use only where specced.
  decorative: {
    magenta:   '#f96bee',
    magentaLt: '#ffd7ef',
  },
} as const;

// ─────────────────────────────────────────────────────────────────
// TYPOGRAPHY
// ─────────────────────────────────────────────────────────────────
// Headings are weight 300 with negative letter-spacing.
// Numerals are tabular ('tnum') everywhere a value can change.
// 'ss01' is the default Inter/Söhne stylistic set.
//
// Type scale is the +12.5% (×1.125) enlarged set (owner-approved 2026-08-24;
// candidate surfaces read too small). Canonical whole-px mapping, applied
// across this file, the globals.css token classes / arbitrary Tailwind sizes,
// and primitives.tsx. Strictly monotonic (no two old sizes merge or invert):
//   7→8  9→10  10→11  11→12  12→14  13→15  14→16  15→17  16→18  17→19  18→20
//   20→22  22→25  24→27  26→29  28→32  30→34  32→36  34→38  48→54  56→63  72→81
// Line-height multipliers are unchanged. Fractional px letter-spacing scales
// ×1.125 (2 dp); em-based tracking is left (it already tracks font size).

export const fontFamily = {
  sans: '"sohne-var", Inter, -apple-system, BlinkMacSystemFont, "SF Pro Display", system-ui, sans-serif',
  mono: '"SourceCodePro", "JetBrains Mono", ui-monospace, "SF Mono", Menlo, monospace',
} as const;

const SS01 = '"ss01"';
const TNUM = '"tnum"';

export const type = {
  // display — section openers, hero
  hero:      { fontSize: 63, fontWeight: 300, lineHeight: 1.03, letterSpacing: '-1.58px',  fontFeatureSettings: SS01 },
  displayLg: { fontSize: 54, fontWeight: 300, lineHeight: 1.15, letterSpacing: '-1.08px', fontFeatureSettings: SS01 },

  // section / subsection — page titles, drawer titles
  section:   { fontSize: 36, fontWeight: 300, lineHeight: 1.10, letterSpacing: '-0.72px', fontFeatureSettings: SS01 },
  subLg:     { fontSize: 29, fontWeight: 300, lineHeight: 1.12, letterSpacing: '-0.29px', fontFeatureSettings: SS01 },
  sub:       { fontSize: 25, fontWeight: 300, lineHeight: 1.10, letterSpacing: '-0.25px', fontFeatureSettings: SS01 },

  // body
  bodyLg:    { fontSize: 20, fontWeight: 300, lineHeight: 1.40, fontFeatureSettings: SS01 },
  body:      { fontSize: 18, fontWeight: 400, lineHeight: 1.40, fontFeatureSettings: SS01 },
  bodyLight: { fontSize: 18, fontWeight: 300, lineHeight: 1.40, fontFeatureSettings: SS01 },

  // controls
  button:    { fontSize: 18, fontWeight: 400, lineHeight: 1.00, fontFeatureSettings: SS01 },
  buttonSm:  { fontSize: 16, fontWeight: 400, lineHeight: 1.00, fontFeatureSettings: SS01 },
  link:      { fontSize: 16, fontWeight: 400, lineHeight: 1.00, fontFeatureSettings: SS01 },

  // small / metadata
  caption:   { fontSize: 15, fontWeight: 400, fontFeatureSettings: SS01 },
  captionSm: { fontSize: 14, fontWeight: 400, lineHeight: 1.33, fontFeatureSettings: SS01 },
  // tabular caption — for table headers and numeric column labels
  captionTab:{ fontSize: 14, fontWeight: 400, lineHeight: 1.33, letterSpacing: '-0.41px', fontFeatureSettings: TNUM },

  // micro — chip text, badge text
  micro:     { fontSize: 11, fontWeight: 300, lineHeight: 1.15, letterSpacing: '0.11px', fontFeatureSettings: SS01 },
  microTab:  { fontSize: 11, fontWeight: 300, lineHeight: 1.15, letterSpacing: '-0.34px', fontFeatureSettings: TNUM },

  // code
  code:      { fontFamily: fontFamily.mono, fontSize: 14, fontWeight: 500, lineHeight: 1.5 },
  codeLbl:   { fontFamily: fontFamily.mono, fontSize: 12, fontWeight: 500, textTransform: 'uppercase', letterSpacing: '0.45px' },
} as const;

// ─────────────────────────────────────────────────────────────────
// SPACING
// ─────────────────────────────────────────────────────────────────
// Scale: 4, 6, 8, 12, 16, 22, 32, 48. Don't invent intermediates.

export const space = {
  0:  0,
  1:  4,
  2:  6,
  3:  8,
  4:  12,
  5:  16,
  6:  22,
  7:  32,
  8:  48,
  9:  64,
  10: 96,
} as const;

// Density targets — the "row height" of common UI.
export const density = {
  rowDashboard:  32, // table / list rows
  rowMatrix:     36, // matrix rows (DESIGN.md §3 density)
  rowSidebar:    28, // nav items
  buttonMd:      32,
  buttonSm:      26,
  buttonLg:      40,
  inputMd:       32,
  badge:         20,
} as const;

// ─────────────────────────────────────────────────────────────────
// RADIUS
// ─────────────────────────────────────────────────────────────────
// 4 (controls), 6 (cards/panels), 99 (avatars/dots only).
// No 16 / 2xl / 3xl. Dense UI uses small radii.

export const radius = {
  control: 4,
  card:    6,
  pill:    99,
} as const;

// ─────────────────────────────────────────────────────────────────
// SHADOWS
// ─────────────────────────────────────────────────────────────────
// Four levels. All blue-tinted, never black.

export const shadow = {
  none:    'none',
  soft:    'rgba(23, 23, 23, 0.06) 0px 3px 6px 0px',
  ambient: 'rgba(23, 23, 23, 0.08) 0px 15px 35px 0px',
  card:    'rgba(50, 50, 93, 0.25) 0px 30px 45px -30px, rgba(0, 0, 0, 0.1) 0px 18px 36px -18px',
  deep:    'rgba(3, 3, 39, 0.25) 0px 14px 21px -14px, rgba(0, 0, 0, 0.1) 0px 8px 17px -8px',
  // focus ring — apply as boxShadow on focused inputs/buttons
  focus:   `0 0 0 2px ${colors.surface.canvas}, 0 0 0 4px ${colors.accent.base}`,
} as const;

// ─────────────────────────────────────────────────────────────────
// MOTION
// ─────────────────────────────────────────────────────────────────
// Numbers tween. Layout doesn't snap. Nothing bounces.

export const motion = {
  duration: {
    micro:   120, // hover, focus
    quick:   180, // state change, ghost button press
    drawer:  240, // drawer / modal in
    tween:   400, // numeric tween (κ, scores)
    long:    600, // section reveal (rare)
  },
  easing: {
    standard: 'cubic-bezier(0.4, 0, 0.2, 1)',  // most things
    numeric:  'cubic-bezier(0.16, 1, 0.3, 1)', // overshoot-free spring for digits
    enter:    'cubic-bezier(0, 0, 0.2, 1)',    // entry, slide-in
    exit:     'cubic-bezier(0.4, 0, 1, 1)',    // exit, dismiss
  },
} as const;

// ─────────────────────────────────────────────────────────────────
// LAYOUT
// ─────────────────────────────────────────────────────────────────

export const layout = {
  sidebarWidth:    224,
  drawerWidthMd:   420,
  drawerWidthLg:   560,
  modalWidthSm:    420,
  modalWidthMd:    640,
  modalWidthLg:    920,
  contentMaxWidth: 1280,
} as const;

// ─────────────────────────────────────────────────────────────────
// REGISTERS
// ─────────────────────────────────────────────────────────────────
// Candidate routes use data-register="candidate" for the warm document
// register. Status colors are register-invariant; accent is invariant except in
// the portal register. globals.css mirrors these scoped overrides; the
// candidate fonts and the box, panel, sheet and composer radii live in
// app/(candidate)/candidate-surface.css (L609).
//
// Portal (WS23, owner-approved mock variant "D · Warm", type one step larger):
// operator and employer route groups. Stone neutrals, terracotta accent,
// Hanken Grotesk + JetBrains Mono (next/font/local, app/portal-fonts.ts).
// Deviations from the mock, for WCAG AA: accent.base #b4532a → #ac4f28 (accent
// text on its tint over canvas), border.control #a8a29e → #8c857f (3:1). Derived
// (no mock value): accent.deep, accent.light (35% over card), accent.soft (17%
// over card, dark 25%). Sizes are px.

export const registers = {
  candidate: {
    text: { heading: '#2e2a23', label: '#47423a', body: '#6b655b', muted: '#a49f92' },
    surface: { canvas: '#faf7f0', card: '#fffefb', subtle: '#f2ede2', sunken: '#ece5d8' },
    border: { default: '#e8e0d2', strong: '#d3c9b6', control: '#999385' },
    // box: document boxes, Begin; panel: workspace cards, change receipts;
    // sheet: launch sheet, user bubble; composer: the chat composer (L609).
    radius: { control: 8, card: 10, box: 12, panel: 16, sheet: 20, composer: 22 },
    headingWeight: 450,
    shadow: {
      soft: 'rgba(46, 42, 35, 0.06) 0px 3px 6px 0px',
      ambient: 'rgba(46, 42, 35, 0.08) 0px 15px 35px 0px',
    },
    // The portal fonts (L609); file-pane profile bodies keep fontFamily.sans/mono.
    fontFamily: {
      sans: '"Hanken Grotesk", system-ui, -apple-system, "Segoe UI", Roboto, Arial, sans-serif',
      mono: '"JetBrains Mono", ui-monospace, "SF Mono", Menlo, Consolas, monospace',
    },
  },
  portal: {
    text: { heading: '#1c1917', label: '#292524', body: '#57534e', muted: '#78716c', invert: '#ffffff' },
    surface: { canvas: '#fafaf9', card: '#ffffff', subtle: '#f5f5f4', sunken: '#f0efed' },
    border: { default: '#e7e5e4', strong: '#d6d3d1', control: '#8c857f' },
    accent: {
      base: '#ac4f28', hover: '#9a4523', deep: '#7e3a1d', mid: '#c96a47',
      light: '#e2c1b4', soft: '#f1e1da',
      tint: 'rgba(172, 79, 40, 0.06)', tintHi: 'rgba(172, 79, 40, 0.12)',
    },
    sidebar: { bg: '#f5f4f2', fg: '#57534e', activeBg: '#e9e7e4', activeFg: '#1c1917', border: '#e7e5e4' },
    // Area fill under the accent stroke; `bar` is the leading split bar,
    // other bars use border.strong. `categorical` is the fixed series order
    // (assistant, scoring, feedback, transcription, generation); `other` is the
    // neutral for any further series; `grid` is the dotted gridline. Adjacent
    // pairs pass the dataviz validator (CVD ΔE ≥ 8) on canvas in both themes.
    chart: {
      area: 'rgba(217, 130, 107, 0.42)', bar: '#c96a47',
      categorical: ['#c96a47', '#2a78d6', '#15966a', '#6a5bc9', '#c08400'],
      other: '#78716c', grid: '#b5aea8',
    },
    overlay: 'rgba(28, 25, 23, 0.4)',
    radius: { control: 8, card: 10 },
    layout: { sidebarWidth: 256 },
    headingWeight: 600,
    shadow: {
      soft: 'none',
      ambient: 'rgba(28, 25, 23, 0.08) 0px 15px 35px 0px',
    },
    fontFamily: {
      sans: '"Hanken Grotesk", system-ui, -apple-system, "Segoe UI", Roboto, Arial, sans-serif',
      mono: '"JetBrains Mono", ui-monospace, "SF Mono", Menlo, Consolas, monospace',
    },
    // Tailwind `text-portal-*` utilities (globals.css @theme inline).
    type: {
      hero:  { fontSize: 64, fontWeight: 600, lineHeight: 1.00, letterSpacing: '-1.83px' },
      h1:    { fontSize: 36, fontWeight: 600, lineHeight: 1.10, letterSpacing: '-0.68px' },
      stat:  { fontSize: 30, fontWeight: 500, lineHeight: 1.10, letterSpacing: '-0.46px' },
      h2:    { fontSize: 20, fontWeight: 600, lineHeight: 1.20, letterSpacing: '-0.11px' },
      body:  { fontSize: 16, fontWeight: 400, lineHeight: 1.45 }, // body, table cells, buttons (500)
      small: { fontSize: 15, fontWeight: 400, lineHeight: 1.45 }, // secondary, table headers, form labels (500)
      label: { fontSize: 14, fontWeight: 500, letterSpacing: '0.08em', textTransform: 'uppercase' },
      micro: { fontSize: 13, fontWeight: 400 }, // badges (500), mono IDs, chart axes
    },
    dark: {
      text: { heading: '#f5f2ed', label: '#e2ddd5', body: '#aaa298', muted: '#7d766d', invert: '#1c1109' },
      surface: { canvas: '#161412', card: '#1c1a17', subtle: '#24211d', sunken: '#24211d' },
      border: { default: '#2e2a26', strong: '#3f3a34', control: '#8f877e' },
      accent: {
        base: '#eb9470', hover: '#f2a888', deep: '#cf8263', mid: '#f2a888',
        light: '#644536', soft: '#50392d',
        tint: 'rgba(235, 148, 112, 0.10)', tintHi: 'rgba(235, 148, 112, 0.18)',
      },
      sidebar: { bg: '#1a1816', fg: '#aaa298', activeBg: '#2a2622', activeFg: '#f5f2ed', border: '#2e2a26' },
      chart: {
        area: 'rgba(235, 148, 112, 0.30)', bar: '#eb9470',
        categorical: ['#d95926', '#3987e5', '#199e70', '#9085e9', '#c98500'],
        other: '#7d766d', grid: '#5e574f',
      },
      overlay: 'rgba(0, 0, 0, 0.60)',
      shadow: { soft: 'none', ambient: 'rgba(0, 0, 0, 0.50) 0px 15px 35px 0px' },
    },
  },
} as const;

export type RegisterName = keyof typeof registers;

// ─────────────────────────────────────────────────────────────────
// Type-safe export — for component prop unions
// ─────────────────────────────────────────────────────────────────

export type AccentTone = keyof typeof colors.accent;
export type BadgeTone = 'neutral' | 'success' | 'accent' | 'ruby' | 'navy' | 'magenta' | 'warn';
export type ButtonVariant = 'primary' | 'ghost' | 'quiet' | 'neutral' | 'info' | 'dark';
export type ButtonSize = 'sm' | 'md' | 'lg';
export type ShadowLevel = keyof typeof shadow;
export type SpaceStep = keyof typeof space;
