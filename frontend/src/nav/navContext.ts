import { createContext, useContext } from 'react';

export type TabId =
  | 'overview'
  | 'simulator'
  | 'alerts'
  | 'accounts'
  | 'transactions'
  | 'budgets'
  | 'recurring'
  | 'savings'
  | 'import'
  | 'categories'
  | 'activity'
  | 'profile'
  | 'account';

export interface NavActions {
  goTo: (tab: TabId) => void;
  openQuickAdd: () => void;
}

/** null outside the signed-in shell (panels rendered on their own in tests). */
export const NavContext = createContext<NavActions | null>(null);

export function useNav(): NavActions | null {
  return useContext(NavContext);
}
