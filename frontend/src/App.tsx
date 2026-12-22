import { AuthProvider } from './auth/AuthProvider.tsx';
import { useAuth } from './auth/authContext.ts';
import { getDefaultAuthGateway, type AuthGateway } from './auth/gateway.ts';
import { lazy, Suspense, useCallback, useMemo, useState, type ReactNode } from 'react';

import { AuthPanel } from './components/AuthPanel.tsx';
import { ThemeToggle } from './components/ThemeToggle.tsx';
import { HealthStatus } from './components/HealthStatus.tsx';
import {
  AccountsIcon,
  ActivityIcon,
  AlertsIcon,
  BudgetsIcon,
  CategoriesIcon,
  CloseIcon,
  ImportIcon,
  MenuIcon,
  OverviewIcon,
  PlusIcon,
  PrivacyIcon,
  ProfileIcon,
  RecurringIcon,
  SavingsIcon,
  SimulatorIcon,
  TransactionsIcon,
} from './components/icons.tsx';
import { QuickAddExpense } from './components/QuickAddExpense.tsx';
import { SkeletonCard } from './components/ui.tsx';
import { NavContext, type NavActions, type TabId } from './nav/navContext.ts';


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

interface NavItem {
  id: TabId;
  label: string;
  icon: (props: { className?: string }) => ReactNode;
}

const NAV_GROUPS: { label: string; items: NavItem[] }[] = [
  {
    label: 'Decision',
    items: [
      { id: 'overview', label: 'Overview', icon: OverviewIcon },
      { id: 'simulator', label: 'Simulator', icon: SimulatorIcon },
      { id: 'alerts', label: 'Alerts', icon: AlertsIcon },
    ],
  },
  {
    label: 'Money',
    items: [
      { id: 'accounts', label: 'Accounts & Balances', icon: AccountsIcon },
      { id: 'transactions', label: 'Transactions', icon: TransactionsIcon },
      { id: 'budgets', label: 'Budgets', icon: BudgetsIcon },
      { id: 'recurring', label: 'Recurring', icon: RecurringIcon },
      { id: 'savings', label: 'Savings', icon: SavingsIcon },
    ],
  },
  {
    label: 'Workspace',
    items: [
      { id: 'import', label: 'Import CSV', icon: ImportIcon },
      { id: 'categories', label: 'Categories', icon: CategoriesIcon },
      { id: 'activity', label: 'Activity', icon: ActivityIcon },
      { id: 'profile', label: 'Profile', icon: ProfileIcon },
      { id: 'account', label: 'Account & Privacy', icon: PrivacyIcon },
    ],
  },
];
const TAB_LABELS = new Map(NAV_GROUPS.flatMap((g) => g.items).map((i) => [i.id, i.label]));

function Wordmark() {
  return (
    <div className="flex items-center gap-3">
      <span
        aria-hidden="true"
        className="flex h-9 w-9 items-center justify-center rounded-xl bg-emerald-500 text-sm font-black tracking-tight text-on-accent"
      >
        FDE
      </span>
      <div>
        <h1 className="text-sm font-semibold leading-tight tracking-tight">{APP_NAME}</h1>
        <p className="text-xs text-slate-500">{APP_TAGLINE}</p>
      </div>
    </div>
  );
}

function PanelView({ tab, accessToken }: { tab: TabId; accessToken: string }) {
  switch (tab) {
    case 'overview':
      return <OverviewPanel accessToken={accessToken} />;
    case 'simulator':
      return <SimulatorPanel accessToken={accessToken} />;
    case 'alerts':
      return <AlertsPanel accessToken={accessToken} />;
    case 'activity':
      return <ActivityPanel accessToken={accessToken} />;
    case 'account':
      return <AccountPanel accessToken={accessToken} />;
    case 'accounts':
      return <AccountsPanel accessToken={accessToken} />;
    case 'transactions':
      return <TransactionsPanel accessToken={accessToken} />;
    case 'budgets':
      return <BudgetsPanel accessToken={accessToken} />;
    case 'recurring':
      return <RecurringPanel accessToken={accessToken} />;
    case 'savings':
      return <SavingsPanel accessToken={accessToken} />;
    case 'import':
      return <ImportCsvPanel accessToken={accessToken} />;
    case 'categories':
      return <CategoriesPanel accessToken={accessToken} />;
    case 'profile':
      return <ProfilePanel accessToken={accessToken} />;
  }
}

function SignedInApp({
  accessToken,
  email,
  onSignOut,
}: {
  accessToken: string;
  email: string | null;
  onSignOut: () => void;
}) {
  const [tab, setTab] = useState<TabId>('overview');
  const [menuOpen, setMenuOpen] = useState(false);
  const [quickAddOpen, setQuickAddOpen] = useState(false);
  // Bumped after a quick-add so the open tab remounts and reloads its data.
  const [refreshKey, setRefreshKey] = useState(0);

  const goTo = useCallback((next: TabId) => {
    setTab(next);
    setMenuOpen(false);
    window.scrollTo({ top: 0 });
  }, []);
  const nav = useMemo<NavActions>(
    () => ({
      goTo,
      openQuickAdd: () => {
        setQuickAddOpen(true);
      },
    }),
    [goTo],
  );

  return (
    <NavContext.Provider value={nav}>
      <div className="min-h-screen bg-canvas text-slate-900 lg:pl-60">
        <aside
          aria-label="Sidebar"
          className={`fixed inset-y-0 left-0 z-40 flex w-60 flex-col border-r border-line bg-sidebar transition-transform duration-200 lg:translate-x-0 ${
            menuOpen ? 'translate-x-0' : '-translate-x-full'
          }`}
        >
          <div className="flex items-center justify-between px-4 py-4">
            <Wordmark />
            <button
              type="button"
              aria-label="Close menu"
              className="rounded-lg p-1.5 text-slate-500 hover:bg-hover lg:hidden"
              onClick={() => {
                setMenuOpen(false);
              }}
            >
              <CloseIcon className="h-5 w-5" />
            </button>
          </div>
          <nav
            aria-label="Primary"
            className="flex-1 space-y-3 overflow-y-auto px-3 pb-3 [scrollbar-color:var(--color-line)_transparent] [scrollbar-width:thin]"
          >
            {NAV_GROUPS.map((group) => (
              <div key={group.label}>
                <p className="px-3 pb-0.5 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                  {group.label}
                </p>
                <div role="tablist" aria-orientation="vertical" aria-label={group.label} className="space-y-0.5">
                  {group.items.map((item) => {
                    const selected = tab === item.id;
                    return (
                      <button
                        key={item.id}
                        type="button"
                        role="tab"
                        id={`tab-${item.id}`}
                        aria-selected={selected}
                        aria-controls={`panel-${item.id}`}
                        className={`flex w-full items-center gap-3 rounded-lg px-3 py-1.5 text-left text-sm font-medium transition-colors duration-150 ${
                          selected
                            ? 'bg-emerald-500/10 text-emerald-400'
                            : 'text-slate-600 hover:bg-hover hover:text-slate-900'
                        }`}
                        onClick={() => {
                          goTo(item.id);
                        }}
                      >
                        {item.icon({ className: 'h-4 w-4 shrink-0' })}
                        {item.label}
                      </button>
                    );
                  })}
                </div>
              </div>
            ))}
          </nav>
          <div className="space-y-2 border-t border-line p-3">
            <HealthStatus compact />
            <div className="flex items-center justify-between gap-2 text-sm">
              <span className="min-w-0 truncate text-slate-600" title={email ?? undefined}>
                {email ?? 'Signed in'}
              </span>
              <button
                type="button"
                className="shrink-0 rounded-lg border border-line px-3 py-1 text-slate-700 transition-colors duration-150 hover:bg-hover"
                onClick={onSignOut}
              >
                Sign out
              </button>
            </div>
          </div>
        </aside>
        {menuOpen ? (
          <button
            type="button"
            aria-label="Close menu overlay"
            tabIndex={-1}
            className="fixed inset-0 z-30 cursor-default bg-black/60 lg:hidden"
            onClick={() => {
              setMenuOpen(false);
            }}
          />
        ) : null}

        <div className="flex min-h-screen flex-col">
          <header className="sticky top-0 z-20 flex items-center justify-between gap-3 border-b border-line bg-canvas/90 px-4 py-3 backdrop-blur sm:px-6">
            <div className="flex items-center gap-3">
              <button
                type="button"
                aria-label="Open menu"
                className="rounded-lg p-1.5 text-slate-600 hover:bg-hover lg:hidden"
                onClick={() => {
                  setMenuOpen(true);
                }}
              >
                <MenuIcon className="h-5 w-5" />
              </button>
              <p className="text-base font-semibold tracking-tight">{TAB_LABELS.get(tab)}</p>
            </div>
            <div className="flex items-center gap-2">
              <ThemeToggle />
              <button
                type="button"
                className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-500 px-3.5 py-2 text-sm font-semibold text-on-accent shadow-xs transition-colors duration-150 hover:bg-accent-hover"
                onClick={() => {
                  setQuickAddOpen(true);
                }}
              >
                <PlusIcon className="h-4 w-4" />
                Log Expense
              </button>
            </div>
          </header>
          <main
            role="tabpanel"
            id={`panel-${tab}`}
            aria-labelledby={`tab-${tab}`}
            className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 sm:px-6"
          >
            <Suspense fallback={<SkeletonCard label="Loading…" lines={4} />}>
              <PanelView key={`${tab}-${String(refreshKey)}`} tab={tab} accessToken={accessToken} />
            </Suspense>
          </main>
        </div>

        {quickAddOpen ? (
          <QuickAddExpense
            accessToken={accessToken}
            onClose={() => {
              setQuickAddOpen(false);
            }}
            onLogged={() => {
              setRefreshKey((key) => key + 1);
            }}
            onAddAccount={() => {
              goTo('accounts');
            }}
          />
        ) : null}
      </div>
    </NavContext.Provider>
  );
}

function GuestScreen() {
  const { status } = useAuth();
  return (
    <div className="relative flex min-h-screen flex-col items-center justify-center bg-[radial-gradient(ellipse_at_top,var(--t-glow)_0%,var(--color-canvas)_60%)] px-4 py-10 text-slate-900">
      <ThemeToggle className="absolute right-4 top-4" />
      <div className="w-full max-w-md rounded-2xl border border-line bg-card p-8 shadow-xl shadow-black/10 dark:shadow-black/40">
        <div className="mb-6">
          <Wordmark />
        </div>
        {status === 'unconfigured' ? (
          <p className="text-sm text-slate-600">
            Sign-in is not configured. Set <code>VITE_SUPABASE_URL</code> and{' '}
            <code>VITE_SUPABASE_ANON_KEY</code> to enable accounts.
          </p>
        ) : status === 'loading' ? (
          <p className="text-sm text-slate-600">Checking your session…</p>
        ) : (
          <AuthPanel />
        )}
      </div>
      <div className="mt-5">
        <HealthStatus compact />
      </div>
    </div>
  );
}

function Shell() {
  const { status, session, signOut } = useAuth();
  if (status === 'signedIn' && session) {
    // Keyed by user: switching accounts always starts from a fresh workspace.
    return (
      <SignedInApp
        key={session.userId}
        accessToken={session.accessToken}
        email={session.email ?? null}
        onSignOut={() => {
          void signOut();
        }}
      />
    );
  }
  return <GuestScreen />;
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
