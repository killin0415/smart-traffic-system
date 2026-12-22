import { useAppStore } from '../store'
import { ContrastIcon } from './icons'

export default function ThemeToggle({ className = '' }: { className?: string }) {
  const theme = useAppStore((s) => s.theme)
  const toggleTheme = useAppStore((s) => s.toggleTheme)

  return (
    <button
      type="button"
      onClick={toggleTheme}
      aria-label={theme === 'dark' ? '切換到淺色主題' : '切換到深色主題'}
      className={`grid h-12 w-12 shrink-0 place-items-center rounded-[10px] text-muted hover:bg-surface-2 ${className}`}
    >
      <ContrastIcon />
    </button>
  )
}
