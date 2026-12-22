interface IconProps {
  size?: number
  className?: string
}

interface StrokeProps extends IconProps {
  width: number
  children: React.ReactNode
}

function Stroke({ size = 20, className = '', width, children }: StrokeProps) {
  return (
    <svg
      aria-hidden="true"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={width}
      strokeLinecap="round"
      strokeLinejoin="round"
      className={`shrink-0 ${className}`}
    >
      {children}
    </svg>
  )
}

export function SearchIcon(props: IconProps) {
  return <Stroke width={2.2} {...props}><circle cx="11" cy="11" r="6.5" /><path d="M16 16l5 5" /></Stroke>
}

export function CloseIcon(props: IconProps) {
  return <Stroke width={2} {...props}><path d="M6 6l12 12M18 6L6 18" /></Stroke>
}

export function PlaceIcon(props: IconProps) {
  return (
    <Stroke width={2} {...props}>
      <path d="M12 21s7-6.5 7-11.5a7 7 0 0 0-14 0C5 14.5 12 21 12 21z" />
      <circle cx="12" cy="9.5" r="2.5" />
    </Stroke>
  )
}

const CHEVRONS = {
  up: 'M5 15l7-7 7 7',
  down: 'M5 9l7 7 7-7',
  left: 'M15 5l-7 7 7 7',
  right: 'M9 5l7 7-7 7',
}

export function ChevronIcon({ to, ...props }: IconProps & { to: keyof typeof CHEVRONS }) {
  return <Stroke width={2.2} {...props}><path d={CHEVRONS[to]} /></Stroke>
}

export function ArrowRightIcon(props: IconProps) {
  return <Stroke width={2} {...props}><path d="M4 12h15M13 6l6 6-6 6" /></Stroke>
}

export function SendIcon(props: IconProps) {
  return <Stroke width={2.4} {...props}><path d="M12 20V5M5.5 11.5L12 5l6.5 6.5" /></Stroke>
}

export function SpinnerIcon({ className = '', ...props }: IconProps) {
  return (
    <Stroke width={3} className={`animate-spin motion-reduce:animate-none ${className}`} {...props}>
      <path d="M12 3a9 9 0 1 1-9 9" />
    </Stroke>
  )
}

export function ContrastIcon(props: IconProps) {
  return (
    <Stroke width={2} {...props}>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 3.5v17a8.5 8.5 0 0 0 0-17z" fill="currentColor" stroke="none" />
    </Stroke>
  )
}
