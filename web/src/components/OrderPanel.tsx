import {
  ArrowUpRight,
  Check,
  Clock3,
  MapPin,
  Minus,
  Plus,
  ReceiptText,
  ShoppingBag,
  Trash2,
} from 'lucide-react';
import { ORDER_LABELS, ORDER_STEPS, rupees } from '../data';
import type { Cart, Order, Preview } from '../types';
import { useEffect, useRef, useState } from 'react';
import { RollingNumber } from './ui/rolling-number';
import { TextureButton } from './ui/texture-button';
import { PrintedBill } from './PrintedBill';
import {
  FamilyDrawerRoot,
  FamilyDrawerTrigger,
  FamilyDrawerPortal,
  FamilyDrawerOverlay,
  FamilyDrawerContent,
  FamilyDrawerAnimatedWrapper,
  FamilyDrawerTitle,
  FamilyDrawerDescription,
  FamilyDrawerClose,
} from './ui/family-drawer';

type OrderTrackingProps = Readonly<{
  order: Order;
  working: boolean;
  send: (message: string, label?: string) => void;
}>;

function OrderTracking({ order, working, send }: OrderTrackingProps) {
  const stage = ORDER_STEPS.indexOf(order.status);
  return (
    <section className="tracking" aria-labelledby="tracking-title">
      <div className="tracking-title">
        <h3 id="tracking-title">Your order</h3>
        <span aria-live="polite">{ORDER_LABELS[order.status]}</span>
      </div>
      <p className="tracking-reference" title={order.order_id}>
        Order {order.order_id.slice(0, 8).toUpperCase()} · {rupees(order.cart.total)}
      </p>
      {(order.deliveries ?? []).map((delivery) => (
        <p key={delivery.restaurant_id}>
          {delivery.restaurant_name} · Estimated {delivery.eta_minutes} min
        </p>
      ))}
      {stage >= 0 && (
        <ol className="progress-list" aria-label="Delivery progress">
          {ORDER_STEPS.map((status, index) => (
            <li
              className={index <= stage ? 'step-reached' : ''}
              key={status}
              aria-current={index === stage ? 'step' : undefined}
            >
              <span>{index < stage && <Check size={11} />}</span>
              {ORDER_LABELS[status]}
            </li>
          ))}
        </ol>
      )}
      {stage >= 0 && stage < 3 && (
        <button
          className="text-button"
          type="button"
          disabled={working}
          onClick={() => send('cancel order', 'Cancel order')}
        >
          Cancel this order
        </button>
      )}
    </section>
  );
}

type OrderPanelProps = Readonly<{
  refreshControl: React.ReactNode;
  stale: boolean;
  newOrder: () => void;
  typing: boolean;
  cart: Cart;
  hasSuggestions: boolean;
  preview: Preview | null;
  order: Order | null;
  working: boolean;
  send: (message: string, label?: string) => void;
}>;

export function OrderPanel({
  refreshControl,
  stale,
  cart,
  hasSuggestions,
  preview,
  order,
  working,
  send,
  newOrder,
  typing,
}: OrderPanelProps) {
  const [pay, setPay] = useState(false);
  const [open, setOpen] = useState(false);
  const startingNew = useRef(false);
  const [mobile, setMobile] = useState(() => window.matchMedia('(max-width: 767px)').matches);
  useEffect(() => {
    const query = window.matchMedia('(max-width: 767px)');
    const update = () => {
      setMobile(query.matches);
      if (!query.matches) setOpen(false);
    };
    const show = () => {
      if (query.matches) setOpen(true);
    };
    query.addEventListener('change', update);
    document.addEventListener('twiggy:open-order', show);
    return () => {
      query.removeEventListener('change', update);
      document.removeEventListener('twiggy:open-order', show);
    };
  }, []);
  useEffect(() => {
    setPay(false);
    if (preview) setOpen(true);
  }, [preview?.expires_at, preview?.approval_stage]);
  useEffect(() => {
    if (order) setOpen(true);
  }, [order?.order_id]);
  const reconfirming = preview?.approval_stage === 'reconfirm';
  const shownCart = preview?.cart ?? cart;
  const count = shownCart.items.reduce((total, item) => total + item.quantity, 0);
  const sheet = (
    <aside className="order-panel" aria-labelledby="cart-title" id="your-cart">
      <div className="order-sheet-kicker">
        <span>THE ORDER SHEET</span>
        <span>PERSONAL SELECTION</span>
      </div>
      <header className="cart-heading">
        <h2 id="cart-title">Your table.</h2>
        <span>
          {count} {count === 1 ? 'item' : 'items'}
        </span>
      </header>
      {mobile && refreshControl}
      {order && shownCart.items.length === 0 ? (
        <PrintedBill
          order={order}
          newOrder={() => {
            startingNew.current = true;
            setOpen(false);
            newOrder();
          }}
          working={working}
        />
      ) : (
        <>
          {shownCart.items.length === 0 ? (
            <div className="cart-empty">
              <span className="empty-plate" aria-hidden="true">
                <ReceiptText size={25} strokeWidth={1} />
              </span>
              <p>A place for something good.</p>
              <span>
                Your selections will appear here.
                <br />
                Start with a craving. We’ll take it from there.
              </span>
            </div>
          ) : (
            <ul className="cart-items" aria-label={preview ? 'Order preview items' : 'Cart items'}>
              {shownCart.items.map((item) => (
                <li key={item.dish_id}>
                  <div className="cart-line">
                    <strong>{item.name}</strong>
                    <strong>{rupees(item.line_total)}</strong>
                  </div>
                  {item.restaurant_name && <small>{item.restaurant_name}</small>}
                  <div className="cart-line">
                    <small>{rupees(item.unit_price)} each</small>
                    <div className="quantity">
                      <button
                        className="icon-button quantity-button"
                        aria-label={`Decrease quantity of ${item.name}`}
                        disabled={working}
                        onClick={() => {
                          if (item.quantity === 1)
                            send(`remove ${item.dish_id}`, `Remove ${item.name}`);
                          else
                            send(
                              `make ${item.dish_id} ${item.quantity - 1}`,
                              `Make ${item.name} × ${item.quantity - 1}`,
                            );
                        }}
                      >
                        {item.quantity === 1 ? <Trash2 size={13} /> : <Minus size={14} />}
                      </button>
                      <span aria-label={`Quantity: ${item.quantity}`}>{item.quantity}</span>
                      <button
                        className="icon-button quantity-button"
                        aria-label={`Increase quantity of ${item.name}`}
                        disabled={working || item.quantity >= 100}
                        onClick={() =>
                          send(
                            `make ${item.dish_id} ${item.quantity + 1}`,
                            `Make ${item.name} × ${item.quantity + 1}`,
                          )
                        }
                      >
                        <Plus size={14} />
                      </button>
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          )}
          <div className="cart-total">
            <span>Total</span>
            <strong aria-label={rupees(shownCart.total)}>
              <RollingNumber value={shownCart.total} format={rupees} disabled={typing} />
            </strong>
          </div>
          {count > 0 && !hasSuggestions && !preview && (
            <button
              type="button"
              className="button add-more-button"
              disabled={working}
              onClick={() => send('add more dishes', 'Show more dishes')}
            >
              <Plus size={16} aria-hidden="true" /> Add more dishes
            </button>
          )}
          {preview ? (
            <div className="order-preview" aria-label="Order preview">
              <h3 id="preview-title" tabIndex={-1}>
                {pay
                  ? 'A final detail.'
                  : reconfirming
                    ? 'One more confirmation.'
                    : 'Review your order'}
              </h3>
              <p>
                <MapPin size={16} aria-hidden="true" />
                {preview.address}
              </p>
              <p>
                <Clock3 size={16} aria-hidden="true" />
                Estimated {preview.eta_minutes} min
              </p>
              {preview.requires_reconfirmation && (
                <small>Orders above ₹2,000 need two confirmations.</small>
              )}
              {(preview.deliveries ?? []).length > 1 && (
                <div>
                  <small>Restaurants deliver separately. The estimate covers all deliveries.</small>
                  {preview.deliveries?.map((delivery) => (
                    <p key={delivery.restaurant_id}>
                      {delivery.restaurant_name} · {delivery.eta_minutes} min
                    </p>
                  ))}
                </div>
              )}
              <TextureButton
                className="button dark-button cart-action texture-action"
                disabled={working}
                onClick={() => {
                  if (!pay) {
                    setPay(true);
                    return;
                  }
                  send(
                    reconfirming ? 'yes again' : 'yes',
                    reconfirming ? 'Yes, confirm again' : 'Yes, confirm this order',
                  );
                }}
              >
                {working
                  ? 'Please wait…'
                  : pay
                    ? reconfirming
                      ? 'Confirm & pay'
                      : `Pay ${rupees(shownCart.total)}`
                    : 'Continue to pay'}
                <ArrowUpRight size={18} />
              </TextureButton>
              {pay && (
                <button className="text-button" disabled={working} onClick={() => setPay(false)}>
                  Back to review
                </button>
              )}
            </div>
          ) : (
            <TextureButton
              className="button dark-button cart-action texture-action"
              disabled={working || !count}
              onClick={() => send('checkout', 'Review my order')}
            >
              Review order
              <ArrowUpRight size={18} />
            </TextureButton>
          )}
        </>
      )}
      {order && <OrderTracking order={order} send={send} working={working} />}
    </aside>
  );
  if (!mobile)
    return (
      <>
        {sheet}
        {refreshControl}
      </>
    );
  return (
    <FamilyDrawerRoot open={open} onOpenChange={setOpen}>
      <FamilyDrawerTrigger asChild>
        <button className="mobile-order-trigger" data-stale={stale}>
          <ShoppingBag size={18} />
          <span>
            {stale ? 'Refresh cart' : 'Your order'}{' '}
            <small>
              {count} {count === 1 ? 'item' : 'items'}
            </small>
          </span>
          <strong>{rupees(shownCart.total)}</strong>
          <ArrowUpRight size={18} />
        </button>
      </FamilyDrawerTrigger>
      <FamilyDrawerPortal>
        <FamilyDrawerOverlay className="order-drawer-overlay" />
        <FamilyDrawerContent
          className="order-drawer-content"
          onCloseAutoFocus={(event) => {
            if (startingNew.current) {
              event.preventDefault();
              startingNew.current = false;
              document.getElementById('concierge-request')?.focus();
            }
          }}
        >
          <FamilyDrawerAnimatedWrapper className="order-drawer-inner">
            <FamilyDrawerTitle className="sr-only">Your order sheet</FamilyDrawerTitle>
            <FamilyDrawerDescription className="sr-only">
              Review your selections and confirm your order.
            </FamilyDrawerDescription>
            <FamilyDrawerClose className="drawer-close" />
            {sheet}
          </FamilyDrawerAnimatedWrapper>
        </FamilyDrawerContent>
      </FamilyDrawerPortal>
    </FamilyDrawerRoot>
  );
}
