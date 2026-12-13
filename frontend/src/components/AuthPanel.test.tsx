import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { AuthProvider } from '../auth/AuthProvider.tsx';
import { AuthFailure } from '../auth/gateway.ts';
import { fakeAuthGateway } from '../test/fakeAuthGateway.ts';
import { AuthPanel } from './AuthPanel.tsx';

function renderPanel(fake = fakeAuthGateway()) {
  render(
    <AuthProvider gateway={fake.gateway}>
      <AuthPanel />
    </AuthProvider>,
  );
  return fake;
}

function fillCredentials(email: string, password: string) {
  fireEvent.change(screen.getByLabelText('Email'), { target: { value: email } });
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: password } });
}

describe('AuthPanel', () => {
  it('renders the sign-in form and submits email and password', async () => {
    const fake = renderPanel();
    expect(screen.getByRole('heading', { name: 'Sign in' })).toBeInTheDocument();

    fillCredentials(' asha@example.test ', 'correct horse battery');
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));

    await waitFor(() => {
      expect(fake.gateway.signIn).toHaveBeenCalledWith(
        'asha@example.test',
        'correct horse battery',
      );
    });
  });

  it('shows the error when sign-in fails', async () => {
    const fake = fakeAuthGateway();
    fake.gateway.signIn.mockRejectedValueOnce(new AuthFailure('Invalid login credentials'));
    renderPanel(fake);

    fillCredentials('asha@example.test', 'wrong-password');
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Invalid login credentials');
  });

  it('switches to sign-up, creates the account and asks for e-mail confirmation', async () => {
    const fake = renderPanel();
    fireEvent.click(screen.getByRole('button', { name: 'Create an account' }));
    expect(screen.getByRole('heading', { name: 'Create your account' })).toBeInTheDocument();
    expect(screen.getByLabelText('Password')).toHaveAttribute('autocomplete', 'new-password');

    fillCredentials('new@example.test', 'a-long-password');
    fireEvent.click(screen.getByRole('button', { name: 'Create account' }));

    expect(await screen.findByText(/confirm your email address/)).toBeInTheDocument();
    expect(fake.gateway.signUp).toHaveBeenCalledWith('new@example.test', 'a-long-password');
    expect(screen.getByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
  });
});
