import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { simulationResponse } from '../test/fixtures.ts';
import { ImpactComparison } from './SimulatorResults.tsx';

describe('ImpactComparison', () => {
  it('shows Safe-to-Spend before and after with a negative delta badge', () => {
    render(<ImpactComparison simulation={simulationResponse()} />);
    const card = screen.getByTestId('impact-comparison');
    expect(within(card).getByText('₹65,000.00')).toBeInTheDocument(); // before
    expect(within(card).getByText('₹5,000.00')).toBeInTheDocument(); // after
    expect(screen.getByTestId('impact-delta')).toHaveTextContent('-₹60,000.00');
    expect(screen.getByTestId('impact-delta')).toHaveClass('text-rose-300');
    expect(screen.getByRole('img', { name: 'Safe-to-Spend after the purchase' }).firstElementChild)
      .toHaveStyle({ width: '7.69%' });
    expect(screen.getByTestId('impact-verdict')).toHaveTextContent('paying now');
  });

  it('shows an overdrawn after-state as an empty bar with the shortfall verdict', () => {
    const base = simulationResponse();
    render(
      <ImpactComparison
        simulation={{
          ...base,
          cash_now: { ...base.cash_now, post_purchase_sts_inr: '-2000.00', status: 'SHORTFALL' },
        }}
      />,
    );
    expect(screen.getByTestId('impact-delta')).toHaveTextContent('-₹67,000.00');
    expect(screen.getByRole('img', { name: 'Safe-to-Spend after the purchase' }).firstElementChild)
      .toHaveStyle({ width: '0%' });
    expect(screen.getByTestId('impact-verdict')).toHaveTextContent('overdraw');
  });

  it('marks a purchase that changes nothing with a neutral delta', () => {
    const base = simulationResponse();
    render(
      <ImpactComparison
        simulation={{
          ...base,
          cash_now: { ...base.cash_now, post_purchase_sts_inr: base.baseline.safe_to_spend_inr },
        }}
      />,
    );
    expect(screen.getByTestId('impact-delta')).toHaveTextContent('₹0.00');
    expect(screen.getByTestId('impact-delta')).not.toHaveClass('text-rose-300');
  });
});
