import { toggleTheme, useTheme } from '../theme.ts';
import { MoonIcon, SunIcon } from './icons.tsx';

/** Sun/Moon button: light is the default; the choice persists in localStorage (`fde-theme`). */
export function ThemeToggle({ className = '' }: { className?: string }) {
  const theme = useTheme();
  const next = theme === 'dark' ? 'light' : 'dark';
  return (
    <button
      type="button"
      aria-label={`Switch to ${next} mode`}
      title={`Switch to ${next} mode`}
      className={`rounded-lg border border-line bg-card p-2 text-slate-600 shadow-xs transition-colors duration-150 hover:bg-hover hover:text-slate-900 ${className}`}
      onClick={toggleTheme}
    >
      {theme === 'dark' ? <SunIcon className="h-4 w-4" /> : <MoonIcon className="h-4 w-4" />}
    </button>
  );
}
