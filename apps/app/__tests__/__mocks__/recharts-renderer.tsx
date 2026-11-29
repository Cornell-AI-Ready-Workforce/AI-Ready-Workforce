import type { ReactNode } from "react"

type ChartProps = {
  children?: ReactNode
  data?: unknown[]
}

function Chart({ children, data, testId }: ChartProps & { testId: string }) {
  return (
    <div data-testid={testId} data-chart-data={JSON.stringify(data ?? [])}>
      {children}
    </div>
  )
}

export function ResponsiveContainer({ children }: { children?: ReactNode }) {
  return <div data-testid="responsive-container">{children}</div>
}

export function BarChart({ children, data }: ChartProps) {
  return <Chart testId="bar-chart" data={data}>{children}</Chart>
}

export function RadarChart({ children, data }: ChartProps) {
  return <Chart testId="radar-chart" data={data}>{children}</Chart>
}

export function RadialBarChart({ children, data }: ChartProps) {
  return <Chart testId="radial-bar-chart" data={data}>{children}</Chart>
}

export function AreaChart({ children, data }: ChartProps) {
  return <Chart testId="area-chart" data={data}>{children}</Chart>
}

export function Bar({
  children,
  dataKey,
}: {
  children?: ReactNode
  dataKey?: string | number
}) {
  return <div data-testid="bar" data-key={dataKey}>{children}</div>
}

export function Radar({ name }: { name?: string }) {
  return <div data-testid={`radar-${name}`} />
}

export function RadialBar({ dataKey }: { dataKey?: string | number }) {
  return <div data-testid="radial-bar" data-key={dataKey} />
}

export function Area({ dataKey }: { dataKey?: string | number }) {
  return <div data-testid="area" data-key={dataKey} />
}

export function Cell({ fill, stroke }: { fill?: string; stroke?: string }) {
  return <div data-testid="cell" data-fill={fill} data-stroke={stroke} />
}

export function XAxis() {
  return null
}

export function YAxis({ tick }: { tick?: { className?: string } }) {
  const className =
    tick !== null && typeof tick === "object" ? tick.className : undefined
  return className ? <div data-testid="y-axis-tick" className={className} /> : null
}

export function CartesianGrid() {
  return null
}

export function PolarGrid() {
  return null
}

export function PolarAngleAxis() {
  return null
}

export function PolarRadiusAxis() {
  return null
}

export function Tooltip() {
  return null
}

export function Legend() {
  return null
}
