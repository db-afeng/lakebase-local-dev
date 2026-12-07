import {
  Badge,
  BarChart,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Empty,
  EmptyDescription,
  EmptyHeader,
  EmptyTitle,
  Skeleton,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@databricks/appkit-ui/react';
import { Database } from 'lucide-react';
import { Link } from 'react-router';
import type { Insights, ProductInsight } from '@/lib/api';
import { formatDateTime, money } from '@/lib/format';
import { TONE } from '@/lib/tones';
import { useFetch } from '@/lib/useFetch';

const STOCK_LABEL: Record<ProductInsight['stock_status'], string> = {
  out: 'Sold out',
  low: 'Low stock',
  ok: 'In stock',
};

const STOCK_TONE: Record<ProductInsight['stock_status'], string> = {
  out: TONE.danger,
  low: TONE.warning,
  ok: TONE.success,
};

/** Computed live by GET /api/insights from orders, order items, inventory and reviews (cancelled orders excluded). */
export function InsightsPage() {
  const { data, error, loading } = useFetch<Insights>('/api/insights');

  if (error) return <p className="text-destructive">Could not load insights: {error}</p>;
  if (!data && loading) {
    return (
      <div className="space-y-6">
        <div className="grid gap-4 grid-cols-2 lg:grid-cols-4">
          {[0, 1, 2, 3].map((i) => (
            <Skeleton key={i} className="h-28" />
          ))}
        </div>
        <Skeleton className="h-80" />
      </div>
    );
  }
  if (!data?.available || !data.products || data.products.length === 0) {
    return (
      <Empty>
        <EmptyHeader>
          <EmptyTitle>Insights are not available</EmptyTitle>
          <EmptyDescription>
            Insights need the orders and order items tables. Once orders exist, this page fills in automatically.
          </EmptyDescription>
        </EmptyHeader>
      </Empty>
    );
  }

  const rows = data.products;
  const revenue30 = rows.reduce((s, r) => s + Number(r.revenue_30d), 0);
  const units30 = rows.reduce((s, r) => s + Number(r.units_sold_30d), 0);
  const restock = rows.filter((r) => r.stock_status !== 'ok');
  const reviewed = rows.filter((r) => r.review_count > 0);
  const reviewTotal = reviewed.reduce((s, r) => s + r.review_count, 0);
  const avgRating =
    reviewTotal === 0 ? 0 : reviewed.reduce((s, r) => s + Number(r.avg_rating) * r.review_count, 0) / reviewTotal;
  const top = [...rows].sort((a, b) => Number(b.revenue_30d) - Number(a.revenue_30d)).slice(0, 10);
  const leader = top[0];
  const ranked = [...rows].sort((a, b) => a.sales_rank - b.sales_rank);
  const refreshed = rows[0]?.refreshed_at;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold">Store insights</h1>
        <p className="flex items-center gap-1 text-sm text-muted-foreground">
          <Database className="h-4 w-4" /> Computed live from orders, inventory and reviews
          {refreshed ? ` · as of ${formatDateTime(refreshed)}` : ''}.
        </p>
      </div>

      <div className="grid gap-4 grid-cols-2 lg:grid-cols-4">
        <Kpi label="Revenue" period="last 30 days" value={money(revenue30)} />
        <Kpi label="Units sold" period="last 30 days" value={units30.toLocaleString('en-US')} />
        <Kpi
          label="Products to restock"
          period="at or below reorder level"
          value={`${restock.length} of ${rows.length}`}
          warn={restock.length > 0}
        />
        <Kpi
          label="Average rating"
          period={`${reviewTotal} reviews`}
          value={reviewTotal ? `${avgRating.toFixed(2)} / 5` : 'No reviews'}
        />
      </div>

      {leader && Number(leader.revenue_30d) > 0 && (
        <Card>
          <CardHeader>
            <CardTitle>{leader.name} leads revenue over the last 30 days</CardTitle>
            <CardDescription>Top 10 products by revenue, last 30 days (USD)</CardDescription>
          </CardHeader>
          <CardContent>
            <BarChart
              // Horizontal bars draw the first category at the bottom, so reverse to put the leader on top.
              data={[...top].reverse().map((r) => ({ product: r.name, revenue: Math.round(Number(r.revenue_30d)) }))}
              xKey="product"
              yKey="revenue"
              orientation="horizontal"
              height={360}
              valueFormatter={(v) => money(Number(v))}
              ariaLabel="Revenue by product, last 30 days"
            />
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader>
          <CardTitle>
            {restock.length > 0
              ? `${restock.length} ${restock.length === 1 ? 'product needs' : 'products need'} restocking`
              : 'Stock levels are healthy'}
          </CardTitle>
          <CardDescription>Ranked by all-time units sold. Stock is compared with each product's reorder level.</CardDescription>
        </CardHeader>
        <CardContent className="overflow-x-auto">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-12">Rank</TableHead>
                <TableHead>Product</TableHead>
                <TableHead className="text-right">Units (30d)</TableHead>
                <TableHead className="text-right">Units (all)</TableHead>
                <TableHead className="text-right">Revenue (all)</TableHead>
                <TableHead className="text-right">Reviews</TableHead>
                <TableHead className="text-right">On hand</TableHead>
                <TableHead>Stock</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {ranked.map((r) => (
                <TableRow key={r.product_id}>
                  <TableCell>{r.sales_rank}</TableCell>
                  <TableCell>
                    <Link to={`/product/${r.product_id}`} className="hover:text-primary">
                      {r.name}
                    </Link>
                    <div className="text-xs text-muted-foreground">{r.category}</div>
                  </TableCell>
                  <TableCell className="text-right tabular-nums">{r.units_sold_30d}</TableCell>
                  <TableCell className="text-right tabular-nums">{r.units_sold}</TableCell>
                  <TableCell className="text-right tabular-nums">{money(Number(r.revenue))}</TableCell>
                  <TableCell className="text-right tabular-nums">
                    {r.review_count > 0 ? `${Number(r.avg_rating).toFixed(1)} (${r.review_count})` : '—'}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">{r.stock_on_hand}</TableCell>
                  <TableCell>
                    <Badge className={STOCK_TONE[r.stock_status]}>{STOCK_LABEL[r.stock_status]}</Badge>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
    </div>
  );
}

function Kpi({ label, period, value, warn }: { label: string; period: string; value: string; warn?: boolean }) {
  return (
    <Card className="py-4 gap-1">
      <CardContent className="px-4">
        <div className="text-sm text-muted-foreground">{label}</div>
        <div className={`text-2xl font-bold tabular-nums ${warn ? 'text-amber-700 dark:text-amber-300' : ''}`}>{value}</div>
        <div className="text-xs text-muted-foreground">{period}</div>
      </CardContent>
    </Card>
  );
}
