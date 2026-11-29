import { useState, type ReactNode } from "react"

type MockPanelSize = { asPercentage: number; inPixels: number }

export function ResizablePanelGroup({
  children,
  className,
  orientation,
}: {
  children: ReactNode
  className?: string
  orientation?: string
}) {
  return (
    <div className={className} data-orientation={orientation} data-testid="resizable-panel-group">
      {children}
    </div>
  )
}

export function ResizablePanel({
  children,
  collapsedSize,
  collapsible,
  defaultSize,
  id,
  maxSize,
  minSize,
  onResize,
}: {
  children: ReactNode
  collapsedSize?: number | string
  collapsible?: boolean
  defaultSize?: number | string
  id?: string
  maxSize?: number | string
  minSize?: number | string
  onResize?: (size: MockPanelSize, id?: string, prev?: unknown) => void
}) {
  const [collapsed, setCollapsed] = useState(false)
  return (
    <div
      data-collapsed-size={collapsedSize}
      data-collapsible={collapsible ? "true" : undefined}
      data-default-size={defaultSize}
      data-max-size={maxSize}
      data-min-size={minSize}
      data-panel-id={id}
      data-testid={`resizable-panel-${id}`}
    >
      {collapsible && onResize ? (
        // Stand-in for a separator drag / keyboard resize past minSize: flips the
        // panel between its collapsed (0%) and expanded size and fires onResize,
        // the same callback react-resizable-panels invokes for any size change.
        // aria-hidden keeps it out of role queries; tests reach it by test id.
        <button
          type="button"
          aria-hidden="true"
          tabIndex={-1}
          data-testid={`resizable-panel-${id}-resize`}
          data-collapsed={collapsed ? "true" : "false"}
          onClick={() => {
            const next = !collapsed
            setCollapsed(next)
            onResize(
              next ? { asPercentage: 0, inPixels: 0 } : { asPercentage: 35, inPixels: 350 },
              id,
              undefined,
            )
          }}
        />
      ) : null}
      {children}
    </div>
  )
}

export function ResizableHandle({
  "aria-label": ariaLabel,
  id,
  onDoubleClick,
  title,
}: {
  "aria-label"?: string
  id?: string
  onDoubleClick?: () => void
  title?: string
}) {
  return (
    <div
      aria-label={ariaLabel}
      data-testid="resizable-handle"
      id={id}
      onDoubleClick={onDoubleClick}
      title={title}
    />
  )
}
