import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';
import { toast } from 'sonner';
import {
  ApiError,
  addToCartApi,
  api,
  clearCartApi,
  NO_FEATURES,
  updateCartApi,
  type Account,
  type Cart,
  type Features,
  type Runtime,
} from './api';

interface AppState {
  runtime: Runtime | null;
  features: Features;
  cart: Cart;
  account: Account | null;
  refreshCart: () => Promise<void>;
  refreshAccount: () => Promise<void>;
  addToCart: (productId: number, name: string) => Promise<boolean>;
  updateQuantity: (productId: number, quantity: number) => Promise<boolean>;
  clearCart: () => Promise<void>;
}

const EMPTY_CART: Cart = { items: [], subtotal: 0, item_count: 0 };
const AppContext = createContext<AppState | null>(null);

export function AppProvider({ children }: { children: ReactNode }) {
  const [runtime, setRuntime] = useState<Runtime | null>(null);
  const [features, setFeatures] = useState<Features>(NO_FEATURES);
  const [cart, setCart] = useState<Cart>(EMPTY_CART);
  const [account, setAccount] = useState<Account | null>(null);

  const refreshCart = useCallback(async () => {
    try {
      setCart(await api<Cart>('/api/cart'));
    } catch {
      // The header badge is best-effort; pages surface their own errors.
    }
  }, []);

  const refreshAccount = useCallback(async () => {
    try {
      setAccount(await api<Account>('/api/account'));
    } catch {
      setAccount(null);
    }
  }, []);

  useEffect(() => {
    api<Runtime>('/api/runtime').then(setRuntime, () => setRuntime(null));
    void refreshCart();
    // Optional tables can appear while the app is open, so keep checking the schema.
    const loadFeatures = () => api<Features>('/api/features').then(setFeatures, () => undefined);
    void loadFeatures();
    const timer = window.setInterval(() => void loadFeatures(), 30_000);
    return () => window.clearInterval(timer);
  }, [refreshCart]);

  useEffect(() => {
    if (features.loyalty_active || features.email_verified_active) {
      void refreshAccount();
    } else {
      setAccount(null);
    }
  }, [features.loyalty_active, features.email_verified_active, refreshAccount]);

  const addToCart = useCallback(
    async (productId: number, name: string) => {
      try {
        const result = await addToCartApi(productId, 1);
        toast.success(result.message || `Added ${name} to your cart`);
        await refreshCart();
        return true;
      } catch (e) {
        toast.error((e as Error).message);
        return false;
      }
    },
    [refreshCart],
  );

  const updateQuantity = useCallback(
    async (productId: number, quantity: number) => {
      try {
        await updateCartApi(productId, quantity);
        await refreshCart();
        return true;
      } catch (e) {
        // A 404 means the line is already gone (for example, a double-click removed it first).
        // The end state is what the shopper asked for, so refresh quietly instead of erroring.
        if (!(e instanceof ApiError && e.status === 404)) toast.error((e as Error).message);
        await refreshCart();
        return e instanceof ApiError && e.status === 404;
      }
    },
    [refreshCart],
  );

  const clearCart = useCallback(async () => {
    try {
      await clearCartApi();
    } catch (e) {
      toast.error((e as Error).message);
    }
    await refreshCart();
  }, [refreshCart]);

  const value = useMemo(
    () => ({
      runtime,
      features,
      cart,
      account,
      refreshCart,
      refreshAccount,
      addToCart,
      updateQuantity,
      clearCart,
    }),
    [runtime, features, cart, account, refreshCart, refreshAccount, addToCart, updateQuantity, clearCart],
  );

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}

export function useApp(): AppState {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error('useApp must be used inside <AppProvider>');
  return ctx;
}
