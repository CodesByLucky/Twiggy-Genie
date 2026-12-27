import { useEffect, useRef, useState } from 'react';
import { ChevronDown, Copy, RefreshCw, UsersRound } from 'lucide-react';
import { api, errorMessage } from '../api';
import type { Cart } from '../types';

type Snapshot = { active: boolean; finished: number; cart: Cart };
function signature(cart: Cart) {
  return cart.items
    .map((item) => item.dish_id + ':' + item.quantity + ':' + item.line_total)
    .sort()
    .join('|');
}

export function useGroupOrder(
  token: string,
  cart: Cart,
  disabled: boolean,
  refresh: (value: Cart) => void,
) {
  const [active, setActive] = useState(false);
  const [link, setLink] = useState('');
  const [finished, setFinished] = useState(0);
  const [stale, setStale] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [note, setNote] = useState('');
  const current = signature(cart);
  useEffect(() => {
    setLink('');
    setActive(false);
    setFinished(0);
    setStale(false);
    setNote('');
    setMessage('');
  }, [token]);

  useEffect(() => {
    if (!token || disabled || busy) return;
    let stopped = false;
    let pending = false;
    async function check() {
      if (pending || document.hidden) return;
      pending = true;
      try {
        const result = await api<Snapshot>('/group-cart/status', { token });
        if (stopped || !result.cart) return;
        setActive(result.active);
        setFinished(result.finished);
        if (!result.active) setLink('');
        const changed = signature(result.cart) !== current;
        setStale(changed);
        if (changed) setNote('');
      } catch {
        if (!stopped && active) setNote('Unable to check for updates. Refresh to retry.');
      } finally {
        pending = false;
      }
    }
    void check();
    const timer = active ? window.setInterval(check, 5000) : undefined;
    window.addEventListener('focus', check);
    document.addEventListener('visibilitychange', check);
    return () => {
      stopped = true;
      window.clearInterval(timer);
      window.removeEventListener('focus', check);
      document.removeEventListener('visibilitychange', check);
    };
  }, [token, active, current, disabled, busy]);

  async function manage(action: 'create' | 'close' | 'refresh' | 'copy') {
    setBusy(true);
    setMessage('');
    setNote('');
    try {
      if (action === 'create') {
        const result = await api<{ token: string }>('/group-cart/link', { method: 'POST', token });
        setLink(window.location.origin + '/#group=' + result.token);
        setFinished(0);
        setActive(true);
      } else if (action === 'copy') {
        await navigator.clipboard.writeText(link);
        setMessage('Link copied.');
      } else if (action === 'close') {
        await api('/group-cart/link', { method: 'DELETE', token });
        setActive(false);
        setLink('');
        setFinished(0);
        setMessage('Group closed. Your selections are still in the cart.');
      } else {
        refresh(await api<Cart>('/cart', { token }));
        setStale(false);
        setNote('Cart refreshed.');
      }
    } catch (problem) {
      if (action === 'refresh') setNote(errorMessage(problem));
      else setMessage(errorMessage(problem));
    } finally {
      setBusy(false);
    }
  }
  return { active, link, finished, stale, disabled: busy || disabled, manage, message, note };
}

type Group = ReturnType<typeof useGroupOrder>;

export function GroupOrder({ group }: { group: Group }) {
  const panel = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    function outside(event: PointerEvent) {
      if (panel.current && !panel.current.contains(event.target as Node))
        panel.current.open = false;
    }
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, []);
  return (
    <details
      className="group-order"
      ref={panel}
      onKeyDown={(event) => {
        if (event.key === 'Escape' && panel.current) {
          panel.current.open = false;
          panel.current.querySelector('summary')?.focus();
        }
      }}
    >
      <summary>
        <UsersRound size={17} />
        Group order
        <ChevronDown size={14} />
      </summary>
      <div className="group-popover">
        <h2>{group.active ? 'Your group' : 'Invite your table'}</h2>
        <p>
          {group.active
            ? 'Guests can add dishes until you close the group, place your order or the hour ends.'
            : 'Share a link so everyone can choose their dishes. You’ll review the final order.'}
        </p>
        {group.link && (
          <>
            <input
              aria-label="Group cart link"
              readOnly
              value={group.link}
              onFocus={(event) => event.target.select()}
            />
            <button
              className="button accent-button"
              disabled={group.disabled}
              onClick={() => group.manage('copy')}
            >
              <Copy size={15} />
              Copy link
            </button>
          </>
        )}
        {!group.active && (
          <button
            className="button accent-button"
            disabled={group.disabled}
            onClick={() => group.manage('create')}
          >
            Create group
          </button>
        )}
        {group.active && (
          <button
            className="button"
            disabled={group.disabled}
            onClick={() => group.manage('close')}
          >
            Close group
          </button>
        )}
        <small role="status">{group.message}</small>
      </div>
    </details>
  );
}

export function RefreshCart({ group }: { group: Group }) {
  return (
    <div className="group-refresh">
      <button
        className="button"
        data-stale={group.stale}
        disabled={group.disabled}
        onClick={() => group.manage('refresh')}
      >
        <RefreshCw size={16} />
        Refresh cart
      </button>
      <small role="status">
        {group.stale ? 'New selections · Refresh to review' : group.note}
        {group.finished > 0 && (
          <span>
            {group.finished} {group.finished === 1 ? 'guest has' : 'guests have'} finished
          </span>
        )}
      </small>
    </div>
  );
}
