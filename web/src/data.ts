import type { Cart, OrderStatus } from './types';

export const CITY_CENTRES: Record<string, readonly [number, number]> = {
  Bengaluru: [12.9716, 77.5946],
  Chennai: [13.0827, 80.2707],
  Delhi: [28.6139, 77.209],
  Hyderabad: [17.385, 78.4867],
  Mumbai: [19.076, 72.8777],
  Pune: [18.5204, 73.8567],
};

export const ALLERGEN_LABELS: Record<string, string> = {
  dairy: 'Dairy',
  egg: 'Egg',
  gluten: 'Gluten',
  peanut: 'Peanut',
  shellfish: 'Shellfish',
  soy: 'Soy',
  tree_nut: 'Tree nuts',
};

export const STARTERS = [
  { label: 'My usual', message: 'Show my usual' },
  { label: 'Food for this time', message: 'Suggest food for this time' },
  { label: 'Weather picks', message: 'Suggest food for the weather' },
  {
    label: 'Spicy veg under ₹300',
    message: 'Find something spicy and vegetarian under ₹300, no peanuts.',
  },
  { label: 'A light Jain lunch', message: 'Find me a light Jain lunch.' },
  { label: 'Something in 30 min', message: 'What can arrive in 30 minutes?' },
];

export const ORDER_LABELS: Record<OrderStatus, string> = {
  PLACED: 'Placed',
  ACCEPTED: 'Accepted',
  PREPARING: 'Preparing',
  OUT_FOR_DELIVERY: 'Out for delivery',
  DELIVERED: 'Delivered',
  CANCELLED: 'Cancelled',
};

export const ORDER_STEPS: OrderStatus[] = [
  'PLACED',
  'ACCEPTED',
  'PREPARING',
  'OUT_FOR_DELIVERY',
  'DELIVERED',
];

export const EMPTY_CART: Cart = { restaurant_id: null, items: [], total: 0 };

const inr = new Intl.NumberFormat('en-IN', {
  style: 'currency',
  currency: 'INR',
  maximumFractionDigits: 0,
});

export function rupees(amount: number) {
  return inr.format(amount);
}
