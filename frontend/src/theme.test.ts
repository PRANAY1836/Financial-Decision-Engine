import { act, renderHook } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { chartPalette } from './lib/chartTheme.ts';
import { getTheme, initTheme, setTheme, THEME_STORAGE_KEY, toggleTheme, useTheme } from './theme.ts';

const root = document.documentElement;

describe('theme', () => {
  it('is light by default when nothing is stored', () => {
    initTheme();
    expect(getTheme()).toBe('light');
    expect(root).not.toHaveClass('dark');
  });

  it('restores a stored dark choice, and treats anything else as light', () => {
    localStorage.setItem(THEME_STORAGE_KEY, 'dark');
    initTheme();
    expect(root).toHaveClass('dark');
    localStorage.setItem(THEME_STORAGE_KEY, 'solarized');
    initTheme();
    expect(root).not.toHaveClass('dark');
  });

  it('persists the choice under fde-theme and toggles the html class', () => {
    setTheme('dark');
    expect(root).toHaveClass('dark');
    expect(localStorage.getItem('fde-theme')).toBe('dark');
    toggleTheme();
    expect(root).not.toHaveClass('dark');
    expect(localStorage.getItem('fde-theme')).toBe('light');
  });

  it('re-renders subscribers when the theme changes', () => {
    const { result } = renderHook(() => useTheme());
    expect(result.current).toBe('light');
    act(() => {
      setTheme('dark');
    });
    expect(result.current).toBe('dark');
    act(() => {
      toggleTheme();
    });
    expect(result.current).toBe('light');
  });

  it('gives each theme its own chart colours with a visible grid and axis', () => {
    const light = chartPalette('light');
    const dark = chartPalette('dark');
    expect(light).not.toEqual(dark);
    expect(light.grid).toBe('#e5e7eb');
    expect(dark.grid).toBe('#1e2633');
    expect(new Set([light.liquid, light.unencumbered, light.buffer]).size).toBe(3);
    expect(new Set([dark.liquid, dark.unencumbered, dark.buffer]).size).toBe(3);
  });
});
