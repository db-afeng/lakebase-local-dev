export const money = (n: number) =>
  Number(n).toLocaleString('en-US', { style: 'currency', currency: 'USD', minimumFractionDigits: 2 });

export function formatDate(value?: string | null) {
  if (!value) return '';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString('en-US', { dateStyle: 'medium' });
}

export function formatDateTime(value?: string | null) {
  if (!value) return '';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('en-US', { dateStyle: 'medium', timeStyle: 'short' });
}

/** The price a shopper pays: the active promotion's sale price when there is one. */
export function effectivePrice(product: { price: number; sale_price?: number | null }) {
  return product.sale_price != null ? Number(product.sale_price) : Number(product.price);
}
