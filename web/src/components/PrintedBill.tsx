import { useEffect, useState } from 'react';
import { useReducedMotion } from 'motion/react';
import type { Order } from '../types';
import { rupees } from '../data';

export function PrintedBill({
  order,
  newOrder,
  working,
}: {
  order: Order;
  newOrder: () => void;
  working: boolean;
}) {
  const reduced = useReducedMotion();
  const [printed, setPrinted] = useState(Boolean(reduced));
  useEffect(() => {
    setPrinted(Boolean(reduced));
  }, [order.order_id, reduced]);
  return (
    <section className="bill-printer" aria-labelledby="bill-title">
      <div className="printer-housing">
        <span>TWIGGY / GENIE</span>
        <span className="printer-indicator" />
        <div className="printer-slot" />
      </div>
      <div className="receipt-feed">
        <article
          className="printed-receipt"
          key={order.order_id}
          onAnimationEnd={(event) => {
            if (event.animationName === 'receipt-feed') setPrinted(true);
          }}
        >
          <div className="receipt-content">
            <span className="receipt-brand">twiggy.</span>
            <h3 id="bill-title">YOUR BILL</h3>
            <p>Simulated order</p>
            <div className="receipt-divider" />
            <p className="receipt-reference">
              {order.order_id.slice(0, 8).toUpperCase()}
              <br />
              <time dateTime={order.placed_at}>
                {new Date(order.placed_at).toLocaleString('en-IN', {
                  day: '2-digit',
                  month: 'short',
                  year: 'numeric',
                  hour: '2-digit',
                  minute: '2-digit',
                })}
              </time>
            </p>
            <ul>
              {order.cart.items.map((item) => (
                <li key={item.dish_id}>
                  <div>
                    <span>{item.name}</span>
                    <small>
                      {item.quantity} × {rupees(item.unit_price)}
                    </small>
                  </div>
                  <span>{rupees(item.line_total)}</span>
                </li>
              ))}
            </ul>
            <div className="receipt-total">
              <span>TOTAL</span>
              <strong>{rupees(order.cart.total)}</strong>
            </div>
            <p className="receipt-note">
              No payment was taken.
              <br />
              Thank you for your good taste.
            </p>
            <span className="receipt-end">— THE END, FOR NOW —</span>
          </div>
        </article>
      </div>
      <p className="print-status" role="status">
        {printed ? 'Your bill. With our compliments.' : 'Printing your bill…'}
      </p>
      <button className="button new-order-button" disabled={working || !printed} onClick={newOrder}>
        New order <span aria-hidden="true">↗</span>
      </button>
    </section>
  );
}
