// Desktop-only viewport gate (ADR 0014 D39). Do not add the native `hidden`
// attribute: Tailwind v4 preflight makes `[hidden]` display:none !important, so
// no responsive utility can reveal the workspace. The `hidden md:block` class
// pair is the load-bearing contract: below `md` it removes the workspace from
// layout, the accessibility tree, and the tab order; at `md+` it reveals it.
// CSS-only — no viewport-measuring Effect, so the no-direct-useEffect allowlist
// is untouched.
//
export function ViewportGate({ children }: { children: React.ReactNode }) {
  return (
    <>
      <div className="hidden md:block" data-testid="viewport-gated-content">
        {children}
      </div>
      <div className="fixed inset-0 z-50 flex flex-col items-center justify-center bg-[var(--color-canvas)] px-4 py-8 text-center text-[var(--color-heading)] md:hidden">
        <h1 className="text-[22px] font-medium leading-[1.25] tracking-[-0.012em] text-[var(--color-heading)]">
          This window is too narrow. Make it wider, or open this page on a laptop or desktop.
        </h1>
      </div>
    </>
  )
}
