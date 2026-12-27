# Twiggy Genie — a considered dining concierge

The interface uses ivory `#EDE6D8`, paper `#FBF8F2`, ink `#1A1613`, oxblood `#6B1D2A` and champagne `#B08D57`. Instrument Serif provides editorial headings; Instrument Sans provides interface text. Monospace is reserved for receipt details. Corners stay between zero and four pixels, with hairline dividers and an eight-pixel spacing rhythm.

The layer order is page, ink hero and faded G, overlapping request composer, single-column menu rows, sticky order sheet / mobile drawer, and notifications. Shadows become wider and softer on higher layers. No hero photography, gradients, translucent glass, sparkles, emoji, chat bubbles, fabricated ratings or statistics are used.

## Sources and adaptations

The component sources were retrieved from the public Cult UI registry after reviewing each component's documentation:

- [Dynamic Island](https://www.cult-ui.com/docs/components/dynamic-island): real concierge and order status; four-pixel corners; reduced motion; reversible size changes.
- [Rolling Number](https://www.cult-ui.com/docs/components/rolling-number): order total; settled values for reduced motion and while typing.
- The regular and shared menus use the same compact row with a restaurant, price, ETA, dietary details and an action.
- [Family Drawer](https://www.cult-ui.com/docs/components/family-drawer): mobile order sheet with accessible title, description, focus containment, Escape and focus restoration.
- [Texture Button](https://www.cult-ui.com/docs/components/texture-button): Review and Pay actions; gradients replaced by solid oxblood, a hairline border and an inset highlight.
- [shadcn/ui Button](https://ui.shadcn.com/docs/components/button): hero submission primitive. Tailwind v4 and Motion provide the shared component foundation.

The [Rauno craft collection](https://rauno.me/craft) informed the attention to press response, springs and small transitions. No code was copied from that site. Upstream MIT notices are retained in `licenses/`.

## Behavior

The existing `useTwiggy` hook continues to own authentication, profile preferences, Gemini/MCP requests, SSE messages, cart mutation, quotes, tracking and errors. Presentation components consume that state. The hero and conversation forms share the same editable draft. Group-cart access and voice controls remain available.

Checkout is Review → Continue to pay → explicit simulated Pay → printed bill. Continue to pay makes no API call. Pay submits the existing explicit approval intent. Orders above ₹2,000 still require a separate second review and approval; preview freshness and all commerce restrictions remain server enforced. The receipt uses the returned order's items, quantities, prices, total and timestamp. It feeds from a dark slot over three seconds in 28 steps, with subpixel jitter and a torn edge. Reduced motion shows the settled receipt immediately. New order clears the finished conversation and local tracking selection without signing out or changing the profile.

## Verification

Run `npm --prefix web test` for the Playwright suite. Tests use isolated mocked API/SSE responses and consume no Gemini quota. They cover responsive layouts, authentication draft retention, menu restrictions, quantity edits, explicit approval, the second approval, mobile focus behavior, printing, new orders, errors and WCAG AA checks with axe. These checks supplement the existing backend suite; they do not claim universal accessibility or organizer hidden-test coverage.
