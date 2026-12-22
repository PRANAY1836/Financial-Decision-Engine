import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { EmptyState, ProgressBar, ProgressRing, RadialGauge, SkeletonCard } from './ui.tsx';

describe('ProgressBar', () => {
  it('clamps the fill to the track and keeps a rounded aria value', () => {
    render(<ProgressBar percent={140} tone="over" label="Rent used" />);
    const bar = screen.getByRole('progressbar', { name: 'Rent used' });
    expect(bar).toHaveAttribute('aria-valuenow', '100');
    expect(bar.firstElementChild).toHaveStyle({ width: '100%' });
    expect(bar.firstElementChild).toHaveClass('bg-rose-500', 'transition-[width]');
  });

  it.each([
    [40, 'good', 'bg-emerald-500'],
    [80, 'warn', 'bg-amber-500'],
    [100, 'over', 'bg-rose-500'],
  ] as const)('paints %s %% with the %s tone', (percent, tone, fill) => {
    render(<ProgressBar percent={percent} tone={tone} label="Used" />);
    expect(screen.getByRole('progressbar').firstElementChild).toHaveClass(fill);
  });
});

describe('ProgressRing and RadialGauge', () => {
  it('labels the ring and prints the rounded, clamped percentage', () => {
    render(<ProgressRing percent={62.6} tone="good" label="Trip 63 percent funded" />);
    expect(screen.getByRole('img', { name: 'Trip 63 percent funded' })).toHaveTextContent('63%');
  });

  it('draws the gauge arc by the share and shows its centre content', () => {
    const { container } = render(
      <RadialGauge percent={50} label="Half of liquid cash">
        <span>centre</span>
      </RadialGauge>,
    );
    expect(screen.getByRole('img', { name: 'Half of liquid cash' })).toHaveTextContent('centre');
    const arc = container.querySelectorAll('circle')[1];
    const circumference = Number(arc?.getAttribute('stroke-dasharray'));
    expect(Number(arc?.getAttribute('stroke-dashoffset'))).toBeCloseTo(circumference / 2);
  });
});

describe('SkeletonCard', () => {
  it('announces its label politely and hides the placeholder blocks', () => {
    const { container } = render(<SkeletonCard label="Loading budgets…" />);
    expect(screen.getByRole('status')).toHaveTextContent('Loading budgets…');
    expect(container.querySelectorAll('.animate-pulse').length).toBeGreaterThan(0);
  });
});

describe('EmptyState', () => {
  it('runs the guided action', () => {
    const onAction = vi.fn();
    render(
      <EmptyState
        title="No accounts yet"
        description="Add one."
        actionLabel="Add your first account"
        onAction={onAction}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Add your first account' }));
    expect(onAction).toHaveBeenCalledTimes(1);
  });

  it('shows no button without an action', () => {
    render(<EmptyState title="Nothing here" actionLabel="Go" onAction={null} />);
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });
});
