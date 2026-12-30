'use client';

/**
 * ThemeToggle — animated sun/moon button to switch between dark and light themes.
 */

import { Sun, Moon } from 'lucide-react';
import { useThemeStore } from '@/stores/themeStore';
import { useSyncExternalStore } from 'react';

const emptySubscribe = () => () => {};

interface ThemeToggleProps {
  size?: 'sm' | 'md';
  id?: string;
}

export default function ThemeToggle({ size = 'md', id }: ThemeToggleProps) {
  const { theme, toggleTheme } = useThemeStore();
  // Hydration-safe client detection without synchronous setState in effect
  const mounted = useSyncExternalStore(emptySubscribe, () => true, () => false);

  if (!mounted) return null;

  const iconSize = size === 'sm' ? 14 : 16;
  const btnClass = size === 'sm' ? 'icon-btn icon-btn-sm' : 'icon-btn icon-btn-md';

  return (
    <button
      id={id}
      className={`${btnClass} theme-toggle-btn`}
      onClick={toggleTheme}
      title={theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'}
      aria-label={theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'}
    >
      <span className="theme-toggle-icon" style={{ display: 'flex', alignItems: 'center' }}>
        {theme === 'dark' ? <Sun size={iconSize} /> : <Moon size={iconSize} />}
      </span>
    </button>
  );
}
