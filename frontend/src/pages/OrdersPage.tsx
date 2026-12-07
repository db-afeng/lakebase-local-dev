import { Button, Card, CardContent, Skeleton } from '@databricks/appkit-ui/react';
import { ArrowRight, Package, TriangleAlert } from 'lucide-react';
import { Link } from 'react-router';
import { OrderStatusBadge, PriorityBadge } from '@/components/badges';
import type { Order } from '@/lib/api';
import { formatDateTime, money } from '@/lib/format';
import { useFetch } from '@/lib/useFetch';

/** Orders are stored one row per product line; the backend returns those rows flat. */
export function OrdersPage() {
  const { data, error, errorStatus, loading } = useFetch<{ orders: Order[] }>('/api/orders');

  if (error) {
    // 503 means the orders table is missing (PITR recovery). Show a dedicated page, not a generic error.
    if (errorStatus === 503) {
      return (
        <div className="flex flex-col items-center gap-4 py-20 text-center">
          <TriangleAlert className="h-12 w-12 text-amber-600" />
          <h1 className="text-2xl font-bold">Orders service unavailable</h1>
          <p className="max-w-md text-muted-foreground">
            The orders system is temporarily down because of a database incident. Products and browsing still
            work while your data is being recovered.
          </p>
          <Button asChild>
            <Link to="/shop">
              Continue shopping <ArrowRight className="h-4 w-4" />
            </Link>
          </Button>
        </div>
      );
    }
    return (
      <div className="flex flex-col items-center gap-4 py-20 text-center">
        <TriangleAlert className="h-12 w-12 text-destructive" />
        <h1 className="text-2xl font-bold">Could not load your orders</h1>
        <p className="text-muted-foreground">{error}</p>
      </div>
    );
  }

  if (!data) return loading ? <Skeleton className="h-64" /> : null;

  if (data.orders.length === 0) {
    return (
      <div className="flex flex-col items-center gap-4 py-20 text-center">
        <Package className="h-12 w-12 text-muted-foreground" />
        <h1 className="text-2xl font-bold">No orders yet</h1>
        <p className="text-muted-foreground">Place your first order to see it here.</p>
        <Button asChild>
          <Link to="/shop">Start shopping</Link>
        </Button>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <h1 className="flex items-center gap-2 text-2xl font-bold">
        <Package className="h-6 w-6" /> Your orders
      </h1>
      {data.orders.map((o) => (
        <Card key={o.id} className="py-4">
          <CardContent className="space-y-2 px-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="font-semibold">Order #{o.id}</div>
              <div className="flex flex-wrap items-center gap-2">
                <PriorityBadge priority={o.priority} />
                <OrderStatusBadge status={o.status} />
              </div>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
              <span>
                {o.product} <span className="text-muted-foreground">× {o.quantity}</span>
              </span>
              <span className="font-semibold tabular-nums">{money(o.total)}</span>
            </div>
            <div className="text-xs text-muted-foreground">{formatDateTime(o.order_date)}</div>
          </CardContent>
        </Card>
      ))}
    </div>
  );
}
