import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AuthProvider } from '../auth/AuthProvider.tsx';
import type { Category } from '../lib/apiClient.ts';
import { fakeAuthGateway, TEST_SESSION } from '../test/fakeAuthGateway.ts';
import { category, envelope, jsonResponse, sentJson, type FetchFn } from '../test/fixtures.ts';
import { CategoriesPanel } from './CategoriesPanel.tsx';

const CATEGORIES: Category[] = [
  category({ id: 'c1', name: 'Groceries' }),
  category({ id: 'c2', name: 'Rent & Housing' }),
  category({ id: 'c3', name: 'Pets', is_system: false, is_archived: true }),
  category({ id: 'c4', name: 'Salary', kind: 'INCOME' }),
];

function renderPanel() {
  render(
    <AuthProvider gateway={fakeAuthGateway(TEST_SESSION).gateway}>
      <CategoriesPanel accessToken={TEST_SESSION.accessToken} />
    </AuthProvider>,
  );
}

function routes(handler: (url: string, init: RequestInit) => Response | undefined) {
  const fetchMock = vi.fn<FetchFn>((url, init) =>
    Promise.resolve(handler(url, init) ?? jsonResponse(200, CATEGORIES)),
  );
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

describe('CategoriesPanel', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('groups categories by Expense and Income, with archived ones apart', async () => {
    const fetchMock = routes(() => undefined);
    renderPanel();

    const expense = await screen.findByRole('region', { name: 'Expense' });
    const income = screen.getByRole('region', { name: 'Income' });
    expect(within(expense).getByText('Groceries')).toBeInTheDocument();
    expect(within(expense).getByText('Rent & Housing')).toBeInTheDocument();
    expect(within(income).getByText('Salary')).toBeInTheDocument();
    expect(within(income).queryByText('Groceries')).toBeNull();

    const archived = within(expense).getByRole('list', { name: 'Archived expense categories' });
    expect(within(archived).getByText('Pets')).toBeInTheDocument();
    expect(within(expense).getAllByText('starter')).toHaveLength(2);
    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      'http://localhost:8000/api/v1/categories?include_archived=true',
    );
  });

  it('adds a custom category', async () => {
    const fetchMock = routes((_url, init) =>
      init.method === 'POST' ? jsonResponse(201, category({ id: 'new', name: 'Freelance', kind: 'INCOME' })) : undefined,
    );
    renderPanel();
    await screen.findByRole('region', { name: 'Expense' });

    fireEvent.change(screen.getByLabelText('Category name'), { target: { value: ' Freelance ' } });
    fireEvent.change(screen.getByLabelText('Kind'), { target: { value: 'INCOME' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add category' }));

    await waitFor(() => {
      expect(fetchMock.mock.calls.filter(([, i]) => i.method === 'GET')).toHaveLength(2);
    });
    const post = fetchMock.mock.calls.find(([, i]) => i.method === 'POST');
    expect(sentJson(post?.[1])).toEqual({ name: 'Freelance', kind: 'INCOME' });
    expect(screen.getByLabelText('Category name')).toHaveValue('');
  });

  it('archives and unarchives with PATCH', async () => {
    const fetchMock = routes((_url, init) =>
      init.method === 'PATCH' ? jsonResponse(200, category()) : undefined,
    );
    renderPanel();
    fireEvent.click(await screen.findByRole('button', { name: 'Archive Groceries' }));
    fireEvent.click(screen.getByRole('button', { name: 'Unarchive Pets' }));

    await waitFor(() => {
      expect(fetchMock.mock.calls.filter(([, i]) => i.method === 'PATCH')).toHaveLength(2);
    });
    const patches = fetchMock.mock.calls
      .filter(([, i]) => i.method === 'PATCH')
      .map(([url, i]) => [url, sentJson(i)] as const);
    expect(patches).toEqual([
      ['http://localhost:8000/api/v1/categories/c1', { is_archived: true }],
      ['http://localhost:8000/api/v1/categories/c3', { is_archived: false }],
    ]);
  });

  it('explains a name conflict', async () => {
    routes((_url, init) =>
      init.method === 'POST'
        ? jsonResponse(409, envelope('CATEGORY_NAME_CONFLICT', 'conflict'))
        : undefined,
    );
    renderPanel();
    await screen.findByRole('region', { name: 'Expense' });
    fireEvent.change(screen.getByLabelText('Category name'), { target: { value: 'groceries' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add category' }));
    expect(
      await screen.findByText(/already have an active category of this kind with this name/),
    ).toBeInTheDocument();
  });

  it('asks to sign in again on 401', async () => {
    routes(() => jsonResponse(401, envelope('UNAUTHORIZED', 'Authentication required.')));
    renderPanel();
    expect(await screen.findByRole('button', { name: 'Sign in again' })).toBeInTheDocument();
  });
});
