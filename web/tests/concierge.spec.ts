import { test, expect, type Page } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';

const empty = { restaurant_id: null, items: [], total: 0 };
const dish = {
  id: 'D001',
  restaurant_id: 'R001',
  restaurant_name: 'Test kitchen',
  name: 'Paneer Tikka',
  price: 240,
  eta_minutes: 25,
  spice_level: 2,
  veg_type: 'veg',
  jain_friendly: false,
  allergens: ['dairy'],
};
const profile = {
  id: 'test-user',
  email: 'design@example.com',
  city: 'Bengaluru',
  address: '25 Test Road',
  lat: 12.97,
  lng: 77.59,
  diet: 'veg',
  allergens: [],
  default_budget: 3000,
};

async function fixture(
  page: Page,
  options: { expensive?: boolean; fail?: boolean; delay?: number; allergens?: string[] } = {},
) {
  let cart = structuredClone(empty) as any;
  let preview: any = null;
  let order: any = null;
  const messages: string[] = [];
  let approvals = 0;
  const price = options.expensive ? 2400 : 240;
  await page.addInitScript(() => sessionStorage.setItem('twiggy.session', 'isolated-design-test'));
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/profile')
      return route.fulfill({ json: { ...profile, allergens: options.allergens ?? [] } });
    if (path === '/api/cart') return route.fulfill({ json: cart });
    if (path.endsWith('/events'))
      return route.fulfill({
        contentType: 'text/event-stream',
        body: `event: order\ndata: ${JSON.stringify({ ...order, status: 'DELIVERED' })}\n\n`,
      });
    if (path === '/api/chat/stream') {
      const message = route.request().postDataJSON().message;
      messages.push(message);
      if (options.delay) await new Promise((resolve) => setTimeout(resolve, options.delay));
      if (options.fail)
        return route.fulfill({
          status: 503,
          json: { detail: 'The kitchen is temporarily unavailable. Please try again.' },
        });
      let trace = [{ tool: 'search_dishes', status: 'ok' }];
      let suggestions: any[] = [
        { ...dish, price },
        { ...dish, id: 'D002', name: 'Masala Dosa (Special)', price: 286 },
      ];
      if (message.startsWith('add to cart')) {
        cart = {
          restaurant_id: 'R001',
          items: [
            {
              dish_id: dish.id,
              name: dish.name,
              restaurant_name: dish.restaurant_name,
              quantity: 1,
              unit_price: price,
              line_total: price,
            },
          ],
          total: price,
        };
        trace = [{ tool: 'add_to_cart', status: 'ok' }];
      } else if (message.startsWith('make ')) {
        const quantity = Number(message.split(' ').at(-1));
        cart.items[0].quantity = quantity;
        cart.items[0].line_total = quantity * price;
        cart.total = quantity * price;
        trace = [{ tool: 'update_cart', status: 'ok' }];
      } else if (message === 'checkout') {
        preview = {
          cart: structuredClone(cart),
          eta_minutes: 25,
          address: profile.address,
          expires_at: new Date(Date.now() + 600000).toISOString(),
          requires_reconfirmation: cart.total > 2000,
          approval_stage: 'initial',
        };
        trace = [{ tool: 'preview_order', status: 'ok' }];
      } else if (message === 'yes' || message === 'yes again') {
        approvals++;
        if (options.expensive && message === 'yes')
          preview = { ...preview, approval_stage: 'reconfirm' };
        else {
          order = {
            order_id: 'design-order-001',
            cart: structuredClone(cart),
            status: 'PLACED',
            address: profile.address,
            eta_minutes: 25,
            placed_at: '2026-12-27T12:15:00.000Z',
            cancelled_at: null,
          };
          preview = null;
          cart = structuredClone(empty);
          suggestions = [];
        }
        trace = [{ tool: 'place_order', status: 'ok' }];
      }
      const reply = {
        conversation_id: 'design-conversation',
        message: order
          ? 'Order placed. You can ask me to track it.'
          : preview
            ? 'Please review your order.'
            : 'Open-Meteo reports 26.5°C near Bengaluru city centre. Here are lighter meal ideas.\n1. **Paneer Tikka** from R001 – ₹240 (ETA: 25 mins)',
        suggestions,
        cart,
        preview,
        order,
        trace,
        mode: 'local',
      };
      return route.fulfill({
        contentType: 'text/event-stream',
        body: `event: tool\ndata: ${JSON.stringify(trace[0])}\n\nevent: text\ndata: ${JSON.stringify({ delta: '1. **Paneer Tikka** from R001 – ₹240 (ETA: 25 mins)' })}\n\nevent: done\ndata: ${JSON.stringify(reply)}\n\n`,
      });
    }
    return route.fulfill({ json: {} });
  });
  await page.goto('/');
  await expect(page.getByRole('button', { name: 'Profile, Bengaluru' })).toBeVisible();
  return { messages, approvals: () => approvals };
}

async function shortlist(page: Page) {
  await page.locator('#concierge-request').fill('Vegetarian dinner under ₹500');
  await page.getByRole('button', { name: 'Ask Genie', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Add Paneer Tikka', exact: true })).toBeVisible();
  await expect(page.getByRole('log')).toContainText('Here are lighter meal ideas.');
  await expect(page.locator('body')).not.toContainText(
    /Open-Meteo|Tool trace|Gemini|Local mode|ETA:|from R001|Working on your request/,
  );
  await page.getByRole('button', { name: 'Add Paneer Tikka', exact: true }).click();
}

for (const width of [320, 390, 768, 1440]) {
  test(`empty page fits ${width}px and hero submission preserves draft`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.route('**/api/**', (route) => route.fulfill({ json: {} }));
    await page.goto('/');
    await expect(page.locator('h1')).toHaveText('Good taste.Considered.');
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
    ).toBeTruthy();
    await page.locator('#concierge-request').fill('A light Jain lunch');
    await page.locator('#concierge-request').press('Enter');
    await expect(page.getByRole('dialog', { name: 'Sign in', exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Close dialog' }).click();
    await expect(page.locator('#concierge-request')).toHaveValue('A light Jain lunch');
  });
}

test('desktop discovery → quantity → review → pay → printed bill → new order', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const state = await fixture(page);
  await shortlist(page);
  await page.screenshot({ path: '../.data/concierge-menu.png', fullPage: true });
  await page.getByRole('button', { name: 'Increase quantity of Paneer Tikka' }).click();
  await expect(page.locator('.cart-total')).toContainText('₹480');
  await page.getByRole('button', { name: 'Review order', exact: true }).click();
  await page.getByRole('button', { name: 'Continue to pay', exact: true }).click();
  expect(state.approvals()).toBe(0);
  await expect(page.getByText(/simulated|No payment is taken/i)).toHaveCount(0);
  await page.getByRole('button', { name: 'Pay ₹480', exact: true }).click();
  await expect(page.locator('.printed-receipt')).toBeVisible();
  await expect(page.locator('.receipt-total')).toContainText('₹480');
  await expect(page.locator('.receipt-content')).toContainText('2 × ₹240');
  await expect(page.locator('.receipt-content')).toContainText('27 Dec 2026');
  await expect(page.getByRole('button', { name: 'New order' })).toBeEnabled({ timeout: 5000 });
  await page.screenshot({ path: '../.data/concierge-bill.png', fullPage: true });
  expect(state.approvals()).toBe(1);
  await page.getByRole('button', { name: 'New order' }).click();
  await expect(page.locator('.printed-receipt')).toHaveCount(0);
  await expect(page.locator('#concierge-request')).toBeFocused();
});

test('mobile Family Drawer supports checkout, Escape and restored focus', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await fixture(page);
  await shortlist(page);
  await page.locator('.mobile-order-trigger').click();
  await expect(page.getByRole('dialog', { name: 'Your order sheet', exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Review order', exact: true }).click();
  await page.getByRole('button', { name: 'Continue to pay', exact: true }).click();
  await page.getByRole('button', { name: 'Pay ₹240', exact: true }).click();
  await expect(page.getByRole('button', { name: 'New order' })).toBeEnabled({ timeout: 5000 });
  await page.screenshot({ path: '../.data/concierge-mobile-bill.png', fullPage: true });
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.locator('.mobile-order-trigger')).toBeFocused();
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
  ).toBeTruthy();
  await page.locator('.mobile-order-trigger').click();
  await page.getByRole('button', { name: 'New order' }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.locator('#concierge-request')).toBeFocused();
});

test('orders above ₹2,000 retain the separate second approval', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const state = await fixture(page, { expensive: true });
  await shortlist(page);
  await page.getByRole('button', { name: 'Review order', exact: true }).click();
  await page.getByRole('button', { name: 'Continue to pay', exact: true }).click();
  await page.getByRole('button', { name: 'Pay ₹2,400', exact: true }).click();
  await expect(page.getByText('One more confirmation.')).toBeVisible();
  expect(state.approvals()).toBe(1);
  await expect(page.locator('.printed-receipt')).toHaveCount(0);
  await page.getByRole('button', { name: 'Continue to pay', exact: true }).click();
  await page.getByRole('button', { name: 'Confirm & pay', exact: true }).click();
  await expect(page.locator('.printed-receipt')).toBeVisible();
  expect(state.approvals()).toBe(2);
});

test('loading blocks duplicate submits and error leaves a retryable draft', async ({ page }) => {
  await fixture(page, { fail: true, delay: 500 });
  await page.locator('#concierge-request').fill('Find dinner');
  await page.getByRole('button', { name: 'Ask Genie', exact: true }).click();
  await expect(page.locator('#concierge-request')).toBeDisabled();
  await expect(page.locator('#concierge-status .typing-dots')).toBeVisible();
  await expect(page.getByRole('alert')).toContainText('temporarily unavailable');
  await expect(page.locator('#concierge-request')).toHaveValue('Find dinner');
});

test('allergen restrictions remain visible and cannot be added from a menu row', async ({
  page,
}) => {
  await fixture(page, { allergens: ['dairy'] });
  await page.locator('#concierge-request').fill('Find dinner');
  await page.getByRole('button', { name: 'Ask Genie', exact: true }).click();
  await expect(
    page.getByRole('button', {
      name: 'Paneer Tikka: Contains dairy · excluded in your profile',
      exact: true,
    }),
  ).toBeDisabled();
  await expect(
    page.getByText('Contains dairy · excluded in your profile', { exact: true }),
  ).toHaveCount(2);
});

test('mobile drawer and menu pass automated WCAG AA checks', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await fixture(page);
  await shortlist(page);
  let audit = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
  expect(audit.violations).toEqual([]);
  await page.locator('.mobile-order-trigger').click();
  await expect(page.getByRole('dialog', { name: 'Your order sheet', exact: true })).toBeVisible();
  audit = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
  expect(audit.violations).toEqual([]);
});

test('shared-table view keeps guest additions and search working', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const share = 'a'.repeat(43);
  let groupCart: any = structuredClone(empty);
  await page.route('**/api/group-cart**', async (route) => {
    expect(route.request().headers()['x-twiggy-share']).toBe(share);
    if (route.request().method() === 'POST') {
      expect(route.request().postDataJSON().dish_id).toBe(dish.id);
      expect(route.request().postDataJSON().request_id).toBeTruthy();
      groupCart = {
        restaurant_id: 'R001',
        items: [
          { dish_id: dish.id, name: dish.name, quantity: 1, unit_price: 240, line_total: 240 },
        ],
        total: 240,
      };
      return route.fulfill({ json: groupCart });
    }
    return route.fulfill({ json: { city: 'Bengaluru', dishes: [dish], cart: groupCart } });
  });
  await page.goto(`/#group=${share}`);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Good company.Great choices.');
  await expect(page.getByRole('button', { name: 'Add one Paneer Tikka' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Show menu' }).click();
  await page.getByRole('textbox', { name: 'Search dishes' }).fill('paneer');
  await page.getByRole('button', { name: 'Search', exact: true }).click();
  await page.getByRole('button', { name: 'Add one Paneer Tikka', exact: true }).click();
  await expect(page.locator('.group-total')).toContainText('₹240');
  await expect(page.getByText('Added one Paneer Tikka.')).toBeVisible();
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
  ).toBeTruthy();
});

test('reduced motion renders a settled bill and page passes WCAG AA checks', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await fixture(page);
  let audit = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
  expect(audit.violations).toEqual([]);
  await shortlist(page);
  await page.getByRole('button', { name: 'Review order', exact: true }).click();
  await page.getByRole('button', { name: 'Continue to pay', exact: true }).click();
  await page.getByRole('button', { name: 'Pay ₹240', exact: true }).click();
  await expect(page.getByRole('button', { name: 'New order' })).toBeEnabled();
  expect(
    await page.locator('.printed-receipt').evaluate((el) => getComputedStyle(el).animationName),
  ).toBe('none');
  audit = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
  expect(audit.violations).toEqual([]);
});

for (const width of [390, 1440]) {
  test('single column menu at ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await fixture(page);
    await page.locator('#concierge-request').fill('Show dinner options');
    await page.locator('#concierge-request').press('Enter');
    const rows = page.locator('.menu-item');
    await expect(rows).toHaveCount(2);
    await page.evaluate(() => document.fonts.ready);
    const [first, second] = await rows.evaluateAll((items) =>
      items.map((item) => item.getBoundingClientRect().toJSON()),
    );
    expect(second.top).toBeGreaterThanOrEqual(first.bottom);
    expect(second.left).toBe(first.left);
    expect(first.right).toBeLessThanOrEqual(width);
    await expect(page.getByRole('log')).not.toContainText(
      /ETA:|Open-Meteo|Tool trace|Paneer Tikka/,
    );
    await page.locator('.suggestions').screenshot({ path: '../.data/menu-' + width + '.png' });
  });
}

test('tool trace starts collapsed and can be opened by keyboard', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  await fixture(page);
  await page.locator('#concierge-request').fill('Find dinner');
  await page.getByRole('button', { name: 'Ask Genie', exact: true }).click();
  const trace = page.locator('.tool-trace').first();
  await expect(trace.locator('summary')).toBeVisible();
  await expect(trace).not.toHaveAttribute('open');
  await expect(trace.getByRole('list')).toBeHidden();
  await trace.locator('summary').focus();
  await page.keyboard.press('Enter');
  await expect(trace).toHaveAttribute('open', '');
  await expect(trace.getByRole('list')).toContainText('search dishes');
});
