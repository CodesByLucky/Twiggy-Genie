import type { ReactNode } from 'react';
import { rupees } from '../data';
import type { Suggestion } from '../types';

export function MenuRow({
  dish,
  restriction,
  children,
}: {
  dish: Suggestion;
  restriction?: string;
  children: ReactNode;
}) {
  const diet =
    dish.veg_type === 'veg'
      ? 'Vegetarian'
      : dish.veg_type === 'egg'
        ? 'Contains egg'
        : 'Non-vegetarian';
  return (
    <li className="menu-item" data-dish-id={dish.id}>
      <div className="menu-description">
        <strong>{dish.name}</strong>
        <span>
          {dish.restaurant_name} · {diet}
        </span>
        <small>
          Spice {dish.spice_level}/5 ·{' '}
          {dish.allergens.length
            ? 'Contains ' + dish.allergens.join(', ').replaceAll('_', ' ')
            : 'No listed allergens'}
        </small>
        {restriction && <span role="status">{restriction}</span>}
      </div>
      <div className="menu-price">
        {rupees(dish.price)}
        {dish.eta_minutes != null && <small>{dish.eta_minutes} min</small>}
      </div>
      {children}
    </li>
  );
}
