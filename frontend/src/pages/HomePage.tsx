import { Button, Card, CardContent, Skeleton } from '@databricks/appkit-ui/react';
import { ArrowRight, Award, Info, TrendingUp, Zap } from 'lucide-react';
import type { ReactNode } from 'react';
import { Link } from 'react-router';
import { ProductGrid } from '@/components/product';
import type { Featured } from '@/lib/api';
import { useApp } from '@/lib/store';
import { useFetch } from '@/lib/useFetch';

export function HomePage() {
  const { data, error, loading } = useFetch<Featured>('/api/shop/featured');
  const { features, account } = useApp();

  return (
    <div className="space-y-10">
      <section className="relative overflow-hidden rounded-2xl bg-gradient-to-br from-teal-600 via-teal-700 to-teal-900 px-8 py-12 text-white">
        <h1 className="text-3xl md:text-4xl font-bold">Everything you need, delivered.</h1>
        <p className="mt-2 text-lg text-teal-50/90">
          {data
            ? `Browse ${data.total_products} products across ${data.total_categories} categories.`
            : loading
              ? 'Loading the catalogue…'
              : 'Browse our catalogue.'}
        </p>
        <Button asChild size="lg" variant="secondary" className="mt-6">
          <Link to="/shop">
            Shop now <ArrowRight className="h-4 w-4" />
          </Link>
        </Button>
      </section>

      {error && (
        <Card className="border-destructive/40">
          <CardContent className="py-4 text-sm text-destructive">Could not load the storefront: {error}</CardContent>
        </Card>
      )}

      {features.loyalty_active && (
        <Card className="py-4">
          <CardContent className="flex items-start gap-3 px-4">
            <Award className="mt-0.5 h-6 w-6 shrink-0 text-primary" />
            <div>
              <h2 className="font-semibold">Loyalty rewards are active</h2>
              <p className="text-sm text-muted-foreground">
                Earn points on every purchase.{' '}
                {account?.loyalty_tier
                  ? `You are a ${account.loyalty_tier} member with ${account.loyalty_points ?? 0} points.`
                  : 'Place an order to start earning.'}
              </p>
            </div>
          </CardContent>
        </Card>
      )}

      {data && data.promo_deals.length > 0 && (
        <Section
          title="Spring sale deals"
          icon={<Zap className="h-5 w-5 text-rose-600" />}
          action={
            <Button asChild variant="ghost" size="sm">
              <Link to="/shop">View all</Link>
            </Button>
          }
        >
          <ProductGrid products={data.promo_deals} />
        </Section>
      )}

      <Section title="Best sellers" icon={<TrendingUp className="h-5 w-5 text-primary" />}>
        {!data ? (
          <SkeletonGrid />
        ) : data.best_sellers_unavailable ? (
          <Notice>Best sellers appear once the order history is available.</Notice>
        ) : data.best_sellers.length === 0 ? (
          <Notice>No orders have been placed yet.</Notice>
        ) : (
          <ProductGrid products={data.best_sellers} />
        )}
      </Section>

      <Section title="Top rated">
        {!data ? (
          <SkeletonGrid />
        ) : data.reviews_unavailable ? (
          <Notice>Reviews are not enabled for this database yet.</Notice>
        ) : data.top_rated.length === 0 ? (
          <Notice>Products appear here after they collect at least two reviews.</Notice>
        ) : (
          <ProductGrid products={data.top_rated} />
        )}
      </Section>
    </div>
  );
}

function Section({
  title,
  icon,
  action,
  children,
}: {
  title: string;
  icon?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="space-y-4">
      <div className="flex items-center justify-between gap-2">
        <h2 className="flex items-center gap-2 text-xl font-semibold">
          {icon}
          {title}
        </h2>
        {action}
      </div>
      {children}
    </section>
  );
}

function Notice({ children }: { children: ReactNode }) {
  return (
    <p className="flex items-center gap-2 rounded-lg border border-dashed px-4 py-6 text-sm text-muted-foreground">
      <Info className="h-4 w-4 shrink-0" /> {children}
    </p>
  );
}

function SkeletonGrid() {
  return (
    <div className="grid gap-4 grid-cols-1 sm:grid-cols-2 lg:grid-cols-4">
      {[0, 1, 2, 3].map((i) => (
        <Skeleton key={i} className="h-72" />
      ))}
    </div>
  );
}
