import { ArrowDown, ArrowUpRight, Check, CircleAlert } from 'lucide-react';
import { useEffect } from 'react';
import { ORDER_LABELS } from '../data';
import type { Order, Profile } from '../types';
import { Typing } from './Typing';
import { Button } from './ui/button';
import { DynamicIsland, DynamicIslandProvider, useDynamicIslandSize } from './ui/dynamic-island';

function ConciergeStatus({
  working,
  restoring,
  error,
  order,
  typing,
}: {
  working: boolean;
  restoring: boolean;
  error: string;
  order: Order | null;
  typing: boolean;
}) {
  const { setSize } = useDynamicIslandSize();
  const active = working || restoring || Boolean(error) || Boolean(order);
  useEffect(() => {
    setSize(active ? 'compactLong' : 'compact');
  }, [active, setSize]);
  const text = restoring
    ? 'Restoring your table'
    : working
      ? 'Considering your request'
      : error
        ? 'Your request needs attention'
        : order
          ? `Order ${ORDER_LABELS[order.status].toLowerCase()}`
          : 'Your concierge is ready';
  return (
    <DynamicIsland id="concierge-status" disableMotion={typing}>
      <div className="concierge-status-content" role="status" aria-live="polite">
        {working ? (
          <Typing />
        ) : (
          <>
            {error ? (
              <CircleAlert size={14} />
            ) : working || restoring ? (
              <span className="status-dot" />
            ) : (
              <Check size={14} />
            )}
            <span>{text}</span>
          </>
        )}
      </div>
    </DynamicIsland>
  );
}

export function ConciergeHero({
  draft,
  setDraft,
  send,
  working,
  restoring,
  error,
  order,
  profile,
  typing,
}: {
  draft: string;
  setDraft: (value: string) => void;
  send: (text: string) => void;
  working: boolean;
  restoring: boolean;
  error: string;
  order: Order | null;
  profile: Profile | null;
  typing: boolean;
}) {
  return (
    <div className="hero-composition">
      <section className="concierge-hero" aria-labelledby="hero-title">
        <span className="hero-monogram" aria-hidden="true">
          G
        </span>
        <div className="hero-topline">
          <span className="eyebrow">THE DINING CONCIERGE</span>
          <span className="hero-edition">TWIGGY / GENIE</span>
        </div>
        <div className="hero-editorial">
          <h1 id="hero-title">
            Good taste.
            <br />
            <em>Considered.</em>
          </h1>
          <div className="hero-aside">
            <span className="editorial-rule" />
            <p>
              A little craving. A few preferences.
              <br />
              Let’s make a meal of it.
            </p>
            <a href="#genie">
              Find your next favourite <ArrowDown size={15} />
            </a>
          </div>
        </div>
        <div className="hero-bottomline">
          <span>YOUR APPETITE. YOUR TERMS.</span>
          <span>
            {profile?.city
              ? `DELIVERING IN ${profile.city.toUpperCase()}`
              : 'A PERSONAL APPROACH TO ORDERING'}
          </span>
        </div>
      </section>
      <div className="concierge-composer">
        <div className="composer-label">
          <label htmlFor="concierge-request">What are you in the mood for?</label>
          <span>Leave the details to Genie.</span>
        </div>
        <form
          onSubmit={(event) => {
            event.preventDefault();
            send(draft);
          }}
        >
          <textarea
            id="concierge-request"
            rows={1}
            maxLength={1000}
            value={draft}
            disabled={working || restoring}
            placeholder="Something comforting, vegetarian, under ₹500…"
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault();
                event.currentTarget.form?.requestSubmit();
              }
            }}
          />
          <Button
            className="concierge-submit"
            type="submit"
            aria-label={working ? 'Considering your request' : 'Ask Genie'}
            disabled={working || restoring || !draft.trim()}
          >
            <span>{working ? 'Considering' : 'Ask Genie'}</span>
            <ArrowUpRight size={19} />
          </Button>
        </form>
        <div className="composer-foot">
          <span>Tell us your budget, dietary needs, and what to leave out.</span>
          <span>
            Enter to send <span aria-hidden="true">↵</span>
          </span>
        </div>
      </div>
      <div className="hero-underline">
        <span>A GOOD MEAL STARTS WITH A CONVERSATION.</span>
        <DynamicIslandProvider initialSize="compact">
          <ConciergeStatus
            working={working}
            restoring={restoring}
            error={error}
            order={order}
            typing={typing}
          />
        </DynamicIslandProvider>
      </div>
    </div>
  );
}
