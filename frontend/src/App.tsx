import { AuthProvider } from './auth/AuthProvider.tsx';
import { useAuth } from './auth/authContext.ts';
import { getDefaultAuthGateway, type AuthGateway } from './auth/gateway.ts';
import { lazy, Suspense, useState } from 'react';

import { AuthPanel } from './components/AuthPanel.tsx';
import { HealthStatus } from './components/HealthStatus.tsx';


// Every tab is its own chunk, so the entry bundle holds only the shell (Milestone 12).
const AccountPanel = lazy(() =>
  import('./components/AccountPanel.tsx').then((m) => ({ default: m.AccountPanel })),
);
const AccountsPanel = lazy(() =>
  import('./components/AccountsPanel.tsx').then((m) => ({ default: m.AccountsPanel })),
);
const ActivityPanel = lazy(() =>
  import('./components/ActivityPanel.tsx').then((m) => ({ default: m.ActivityPanel })),
);
const AlertsPanel = lazy(() =>
  import('./components/AlertsPanel.tsx').then((m) => ({ default: m.AlertsPanel })),
);
const BudgetsPanel = lazy(() =>
  import('./components/BudgetsPanel.tsx').then((m) => ({ default: m.BudgetsPanel })),
);
const CategoriesPanel = lazy(() =>
  import('./components/CategoriesPanel.tsx').then((m) => ({ default: m.CategoriesPanel })),
);
const ImportCsvPanel = lazy(() =>
  import('./components/ImportCsvPanel.tsx').then((m) => ({ default: m.ImportCsvPanel })),
);
const OverviewPanel = lazy(() =>
  import('./components/OverviewPanel.tsx').then((m) => ({ default: m.OverviewPanel })),
);
const ProfilePanel = lazy(() =>
  import('./components/ProfilePanel.tsx').then((m) => ({ default: m.ProfilePanel })),
);
const RecurringPanel = lazy(() =>
  import('./components/RecurringPanel.tsx').then((m) => ({ default: m.RecurringPanel })),
);
const SavingsPanel = lazy(() =>
  import('./components/SavingsPanel.tsx').then((m) => ({ default: m.SavingsPanel })),
);
const SimulatorPanel = lazy(() =>
  import('./components/SimulatorPanel.tsx').then((m) => ({ default: m.SimulatorPanel })),
);
const TransactionsPanel = lazy(() =>
  import('./components/TransactionsPanel.tsx').then((m) => ({ default: m.TransactionsPanel })),
);

export const APP_NAME = 'Financial Decision Engine';
export const APP_TAGLINE = 'Know before you spend';

const TABS = [
  { id: 'overview', label: 'Overview' },
  { id: 'simulator', label: 'Simulator' },
  { id: 'alerts', label: 'Alerts' },
  { id: 'activity', label: 'Activity' },
  { id: 'account', label: 'Account & Privacy' },
  { id: 'accounts', label: 'Accounts & Balances' },
  { id: 'transactions', label: 'Transactions' },
  { id: 'budgets', label: 'Budgets' },
  { id: 'recurring', label: 'Recurring' },
  { id: 'savings', label: 'Savings' },
  { id: 'import', label: 'Import CSV' },
  { id: 'categories', label: 'Categories' },
  { id: 'profile', label: 'Profile' },
] as const;
type TabId = (typeof TABS)[number]['id'];

function SignedInWorkspace({ accessToken }: { accessToken: string }) {
  const [tab, setTab] = useState<TabId>('overview');
  return (
    <div>
      <div
        role="tablist"
        aria-label="Sections"
        className="mb-5 flex gap-1 overflow-x-auto border-b border-slate-200"
      >
        {TABS.map((item) => (
          <button
            key={item.id}
            type="button"
            role="tab"
            id={`tab-${item.id}`}
            aria-selected={tab === item.id}
            aria-controls={`panel-${item.id}`}
            className={`shrink-0 whitespace-nowrap border-b-2 px-3 py-2 text-sm font-medium ${
              tab === item.id
                ? 'border-emerald-700 text-emerald-800'
                : 'border-transparent text-slate-600 hover:text-slate-900'
            }`}
            onClick={() => {
              setTab(item.id);
            }}
          >
            {item.label}
          </button>
        ))}
      </div>
      <div role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`}>
        <Suspense
          fallback={
            <p role="status" className="text-sm text-slate-600">
              Loading…
            </p>
          }
        >
          {tab === 'overview' ? <OverviewPanel accessToken={accessToken} /> : null}
          {tab === 'simulator' ? <SimulatorPanel accessToken={accessToken} /> : null}
          {tab === 'alerts' ? <AlertsPanel accessToken={accessToken} /> : null}
          {tab === 'activity' ? <ActivityPanel accessToken={accessToken} /> : null}
          {tab === 'account' ? <AccountPanel accessToken={accessToken} /> : null}
          {tab === 'accounts' ? <AccountsPanel accessToken={accessToken} /> : null}
          {tab === 'transactions' ? <TransactionsPanel accessToken={accessToken} /> : null}
          {tab === 'budgets' ? <BudgetsPanel accessToken={accessToken} /> : null}
          {tab === 'recurring' ? <RecurringPanel accessToken={accessToken} /> : null}
          {tab === 'savings' ? <SavingsPanel accessToken={accessToken} /> : null}
          {tab === 'import' ? <ImportCsvPanel accessToken={accessToken} /> : null}
          {tab === 'categories' ? <CategoriesPanel accessToken={accessToken} /> : null}
          {tab === 'profile' ? <ProfilePanel accessToken={accessToken} /> : null}
        </Suspense>
      </div>
    </div>
  );
}

function AccountSection() {
  const { status, session } = useAuth();

  if (status === 'unconfigured') {
    return (
      <p className="text-sm text-slate-600">
        Sign-in is not configured. Set <code>VITE_SUPABASE_URL</code> and{' '}
        <code>VITE_SUPABASE_ANON_KEY</code> to enable accounts.
      </p>
    );
  }
  if (status === 'loading') {
    return <p className="text-sm text-slate-600">Checking your session…</p>;
  }
  if (status === 'signedIn' && session) {
    // Keyed by user: switching accounts always starts from a fresh workspace.
    return <SignedInWorkspace key={session.userId} accessToken={session.accessToken} />;
  }
  return <AuthPanel />;
}

function UserMenu() {
  const { status, session, signOut } = useAuth();
  if (status !== 'signedIn' || !session) {
    return null;
  }
  return (
    <div className="flex items-center gap-3 text-sm">
      <span className="text-slate-600">{session.email ?? 'Signed in'}</span>
      <button
        type="button"
        className="rounded-md border border-slate-300 px-3 py-1 hover:bg-slate-100"
        onClick={() => {
          void signOut();
        }}
      >
        Sign out
      </button>
    </div>
  );
}

function Shell() {
  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-4xl items-start justify-between gap-4 px-6 py-6">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight">{APP_NAME}</h1>
            <p className="mt-1 text-slate-600">{APP_TAGLINE}</p>
          </div>
          <UserMenu />
        </div>
      </header>
      <main className="mx-auto max-w-4xl space-y-6 px-6 py-8">
        <section
          aria-labelledby="system-status-heading"
          className="rounded-lg border border-slate-200 bg-white p-5 shadow-sm"
        >
          <h2 id="system-status-heading" className="mb-3 text-sm font-medium text-slate-500">
            System status
          </h2>
          <HealthStatus />
        </section>
        <section
          aria-label="Account"
          className="rounded-lg border border-slate-200 bg-white p-5 shadow-sm"
        >
          <AccountSection />
        </section>
      </main>
    </div>
  );
}

interface AppProps {
  /** Injected in tests; defaults to the Supabase gateway (null when unconfigured). */
  authGateway?: AuthGateway | null;
}

export default function App({ authGateway }: AppProps) {
  const gateway = authGateway === undefined ? getDefaultAuthGateway() : authGateway;
  return (
    <AuthProvider gateway={gateway}>
      <Shell />
    </AuthProvider>
  );
}
