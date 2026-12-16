import { Badge, Button, Card, CardContent, CardHeader, CardTitle } from '@databricks/appkit-ui/react';
import { ExternalLink, LogOut, ShoppingBag, ShoppingCart, Shield, Store, User } from 'lucide-react';
import { Suspense, lazy } from 'react';
import { Link, NavLink, Outlet, RouterProvider, createBrowserRouter, useNavigate } from 'react-router';
import { useTheme } from 'next-themes';
import { Toaster } from 'sonner';
import { LoyaltyTierBadge } from '@/components/badges';
import { RuntimeChips } from '@/components/runtime';
import { ThemeProvider, ThemeToggle } from '@/components/theme';
import { AppProvider, useApp } from '@/lib/store';
import { prefetch } from '@/lib/useFetch';
import { AuthPage } from '@/pages/AuthPage';
import { CartPage } from '@/pages/CartPage';
import { HomePage } from '@/pages/HomePage';
import { OrdersPage } from '@/pages/OrdersPage';
import { Skeleton } from '@databricks/appkit-ui/react';

// Insights pulls in the echarts-based BarChart; load it on demand so the main bundle stays small.
const loadInsightsPage = () => import('@/pages/InsightsPage');
const InsightsPage = lazy(() => loadInsightsPage().then((m) => ({ default: m.InsightsPage })));
import { ProductPage } from '@/pages/ProductPage';
import { ShopPage } from '@/pages/ShopPage';

const navClass = ({ isActive }: { isActive: boolean }) =>
  `px-3 py-1.5 rounded-md text-sm font-medium transition-colors ${
    isActive ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-muted hover:text-foreground'
  }`;

function Layout() {
  const { cart, features, runtime, account, logout } = useApp();
  const navigate = useNavigate();
  const signOut = async () => {
    await logout();
    // The next shopper starts on the home page rather than wherever this one left off.
    void navigate('/');
  };
  return (
    <div className="min-h-screen bg-background flex flex-col">
      <header className="sticky top-0 z-10 border-b bg-background/95 backdrop-blur">
        <div className="mx-auto max-w-6xl px-4 py-3 flex flex-wrap items-center gap-4">
          <Link to="/" className="flex items-center gap-2 text-lg font-bold text-primary">
            <Store className="h-5 w-5" /> DataCart
          </Link>
          <nav className="flex flex-wrap gap-1" aria-label="Main">
            <NavLink to="/" end className={navClass} onMouseEnter={() => prefetch('/api/shop/featured')} onFocus={() => prefetch('/api/shop/featured')}>
              Home
            </NavLink>
            <NavLink to="/shop" className={navClass} onMouseEnter={() => prefetch('/api/shop/products')} onFocus={() => prefetch('/api/shop/products')}>
              Shop
            </NavLink>
            <NavLink to="/orders" className={navClass} onMouseEnter={() => prefetch('/api/orders')} onFocus={() => prefetch('/api/orders')}>
              Orders
            </NavLink>
            {features.insights_active && (
              <NavLink
                to="/insights"
                className={navClass}
                onMouseEnter={() => {
                  void loadInsightsPage();
                  prefetch('/api/insights');
                }}
                onFocus={() => {
                  void loadInsightsPage();
                  prefetch('/api/insights');
                }}
              >
                Insights
              </NavLink>
            )}
            {features.demand_active && (
              // Plain anchor on purpose: /supplier is server-rendered by FastAPI, not a client route.
              <a href="/supplier" className="inline-flex items-center gap-1 px-3 py-1.5 rounded-md text-sm font-medium text-muted-foreground hover:bg-muted hover:text-foreground">
                Supplier <ExternalLink className="h-3 w-3" />
              </a>
            )}
          </nav>
          <div className="ml-auto flex flex-wrap items-center gap-3">
            <RuntimeChips runtime={runtime} />
            {account?.loyalty_tier && (
              <div className="flex items-center gap-2">
                <LoyaltyTierBadge tier={account.loyalty_tier} />
                <span className="text-xs text-muted-foreground tabular-nums">{account.loyalty_points ?? 0} pts</span>
              </div>
            )}
            {account?.email_verified && (
              <Badge className="gap-1 bg-emerald-100 text-emerald-800 dark:bg-emerald-500/15 dark:text-emerald-300">
                <Shield className="h-3 w-3" /> Verified
              </Badge>
            )}
            {account && (
              <span className="flex items-center gap-1.5 text-sm font-medium" title={account.email}>
                <User className="h-4 w-4 text-muted-foreground" /> {account.name}
              </span>
            )}
            <ThemeToggle />
            <Button asChild variant="outline" size="sm">
              <Link to="/cart" aria-label={`Cart, ${cart.item_count} items`}>
                <ShoppingCart className="h-4 w-4" />
                Cart
                {cart.item_count > 0 && (
                  <span className="ml-1 rounded-full bg-primary px-1.5 text-xs text-primary-foreground">
                    {cart.item_count}
                  </span>
                )}
              </Link>
            </Button>
            <Button variant="ghost" size="icon" aria-label="Log out" title="Log out" onClick={() => void signOut()}>
              <LogOut className="h-4 w-4" />
            </Button>
          </div>
        </div>
      </header>
      <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-6">
        <Outlet />
      </main>
      <footer className="border-t py-4 text-center text-xs text-muted-foreground">
        DataCart storefront · FastAPI backend · Databricks Lakebase
      </footer>
    </div>
  );
}

function NotFound() {
  return (
    <Card className="mx-auto mt-10 max-w-lg text-center">
      <CardHeader>
        <CardTitle>Page not found</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <p className="text-muted-foreground">That page does not exist in this storefront.</p>
        <Button asChild>
          <Link to="/shop">
            <ShoppingBag className="h-4 w-4" /> Browse the shop
          </Link>
        </Button>
      </CardContent>
    </Card>
  );
}

const router = createBrowserRouter([
  {
    element: <Layout />,
    children: [
      { path: '/', element: <HomePage /> },
      { path: '/shop', element: <ShopPage /> },
      { path: '/product/:id', element: <ProductPage /> },
      { path: '/cart', element: <CartPage /> },
      { path: '/orders', element: <OrdersPage /> },
      {
        path: '/insights',
        element: (
          <Suspense fallback={<Skeleton className="h-96" />}>
            <InsightsPage />
          </Suspense>
        ),
      },
      { path: '*', element: <NotFound /> },
    ],
  },
]);

function AppToaster() {
  const { resolvedTheme } = useTheme();
  return <Toaster position="bottom-right" richColors theme={resolvedTheme === 'dark' ? 'dark' : 'light'} />;
}

/** Every storefront route needs a customer, so signed-out visitors only see the login and signup page. */
function SessionGate() {
  const { account, accountLoading } = useApp();
  if (accountLoading) {
    return (
      <div className="mx-auto max-w-md px-4 py-20">
        <Skeleton className="h-80" />
      </div>
    );
  }
  return account ? <RouterProvider router={router} /> : <AuthPage />;
}

export default function App() {
  return (
    <ThemeProvider>
      <AppProvider>
        <SessionGate />
        <AppToaster />
      </AppProvider>
    </ThemeProvider>
  );
}
