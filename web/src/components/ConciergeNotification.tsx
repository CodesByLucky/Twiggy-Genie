import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { useEffect, useRef, useState } from 'react';
import { X, ArrowUpRight } from 'lucide-react';
import { ORDER_LABELS } from '../data';
import type { Order } from '../types';

export function ConciergeNotification({
  order,
  error,
  typing,
}: {
  order: Order | null;
  error: string;
  typing: boolean;
}) {
  const previous = useRef('');
  const [notice, setNotice] = useState<{ title: string; text: string; error: boolean } | null>(
    null,
  );
  const reduced = useReducedMotion();
  useEffect(() => {
    if (error) {
      setNotice({ title: 'A small interruption.', text: error, error: true });
      return;
    }
    if (!order) {
      previous.current = '';
      setNotice(null);
      return;
    }
    const key = `${order.order_id}:${order.status}`;
    if (previous.current !== key) {
      previous.current = key;
      setNotice({
        title: 'From your order.',
        text: `Order ${order.order_id.slice(0, 8).toUpperCase()} · ${ORDER_LABELS[order.status]}`,
        error: false,
      });
    }
  }, [order?.order_id, order?.status, error]);
  useEffect(() => {
    if (!notice || notice.error || typing) return;
    const timer = window.setTimeout(() => setNotice(null), 6000);
    return () => clearTimeout(timer);
  }, [notice, typing]);
  return (
    <div className="notification-stack" aria-live="polite">
      <AnimatePresence initial={false}>
        {notice && (
          <motion.div
            className="concierge-notification"
            key={notice.text}
            initial={reduced || typing ? false : { opacity: 0, y: -12 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -8 }}
            transition={
              reduced || typing ? { duration: 0 } : { type: 'spring', stiffness: 380, damping: 32 }
            }
          >
            <ArrowUpRight size={18} />
            <div>
              <strong>{notice.title}</strong>
              <p>{notice.text}</p>
            </div>
            <button
              aria-label="Dismiss notification"
              className="icon-button"
              onClick={() => setNotice(null)}
            >
              <X size={16} />
            </button>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
