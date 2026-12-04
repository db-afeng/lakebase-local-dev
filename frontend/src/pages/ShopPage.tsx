import { Button, Input, Skeleton } from '@databricks/appkit-ui/react';
import { Search } from 'lucide-react';
import { useEffect, useState } from 'react';
import { ProductGrid } from '@/components/product';
import type { ProductList } from '@/lib/api';
import { useFetch } from '@/lib/useFetch';

export function ShopPage() {
  const [category, setCategory] = useState('');
  const [searchInput, setSearchInput] = useState('');
  const [search, setSearch] = useState('');

  // Debounce typing so each keystroke does not hit the database.
  useEffect(() => {
    const t = window.setTimeout(() => setSearch(searchInput.trim()), 250);
    return () => window.clearTimeout(t);
  }, [searchInput]);

  const params = new URLSearchParams();
  if (category) params.set('category', category);
  if (search) params.set('search', search);
  const query = params.toString();
  const { data, error, loading } = useFetch<ProductList>(`/api/shop/products${query ? `?${query}` : ''}`);

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
        <div>
          <h1 className="text-2xl font-bold">Shop</h1>
          {data && (
            <p className="text-sm text-muted-foreground">
              {data.total} products{category ? ` in ${category}` : ''}
            </p>
          )}
        </div>
        <div className="relative md:w-80">
          <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            className="pl-9"
            placeholder="Search products"
            aria-label="Search products"
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
          />
        </div>
      </div>

      <div className="flex flex-wrap gap-2" role="group" aria-label="Category">
        {['', ...(data?.categories ?? [])].map((c) => (
          <Button
            key={c || 'all'}
            size="sm"
            variant={category === c ? 'default' : 'outline'}
            aria-pressed={category === c}
            onClick={() => setCategory(c)}
          >
            {c || 'All'}
          </Button>
        ))}
      </div>

      {error && <p className="text-destructive">Could not load products: {error}</p>}
      {!data && loading ? (
        <div className="grid gap-4 grid-cols-1 sm:grid-cols-2 lg:grid-cols-4">
          {[0, 1, 2, 3, 4, 5, 6, 7].map((i) => (
            <Skeleton key={i} className="h-72" />
          ))}
        </div>
      ) : data && data.products.length === 0 ? (
        <p className="text-muted-foreground">No products match your search.</p>
      ) : (
        data && <ProductGrid products={data.products} />
      )}
    </div>
  );
}
