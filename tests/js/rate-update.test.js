import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import { TOKEN, dashboard, flush } from './fakes/dashboard.js';

const ORIGIN = 'http://127.0.0.1:8787';
const UPDATE_URL = `${ORIGIN}/api/rates/update`;
const TOKENS_URL = `${ORIGIN}/api/tokens`;
const NO_KEY_DETAIL = 'No Firecrawl key is stored. Store a Firecrawl API key with `usagedash rates set-key`.';
const NOT_UPDATED = 'Rates were not updated: ';
const CHECKING = 'Checking the vendors’ pricing pages…';
const RESULT = {
  checked_at: '2026-11-10T16:00:00+00:00',
  pages: [
    {
      provider: 'claude',
      display_name: 'Claude',
      models_read: 21,
      error: null,
      changes: [
        {
          model: 'unlisted-demo-model',
          previous: null,
          fetched: { input: '2000000', cache_read: '200000', cache_write: null, output: '10000000' },
        },
      ],
    },
    { provider: 'codex', display_name: 'Codex', models_read: 8, error: null, changes: [] },
  ],
};

const refused = () => ({ status: 409, body: JSON.stringify({ detail: NO_KEY_DETAIL }) });
const unreachable = () => Promise.reject(new TypeError('synthetic connection refused'));
const succeeds = () => ({ status: 200, body: JSON.stringify(RESULT) });

/**
 * Installs the page markup the rate update touches, and a dashboard whose rate updates end as listed.
 *
 * Every other API call is answered 500, so the page's own loads fail under their own source names.
 *
 * @param {Array<() => { status: number, body: string } | Promise<never>>} outcomes - How each rate
 *   update in turn ends.
 */
function installPage(outcomes) {
  const nodes = new Map();
  const element = () => ({
    className: '',
    textContent: '',
    dataset: {},
    hidden: false,
    disabled: false,
    children: [],
    listeners: {},
    classList: { add() {}, remove() {}, contains: () => false },
    setAttribute() {},
    addEventListener(type, listener) {
      this.listeners[type] = listener;
    },
    append() {},
    replaceChildren(...children) {
      this.children = children;
    },
  });
  for (const id of ['token-body', 'measure', 'refresh', 'check-rates', 'rates-status', 'load-error', 'updated']) {
    nodes.set(id, element());
  }
  globalThis.document = {
    body: element(),
    getElementById: (id) => nodes.get(id) ?? null,
    querySelectorAll: () => [],
    querySelector: () => null,
    createElement: () => element(),
    createElementNS: () => element(),
  };
  globalThis.window = {
    location: { hash: '', pathname: '/', search: '' },
    history: { replaceState() {} },
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    addEventListener() {},
    innerWidth: 1200,
    innerHeight: 800,
    __USAGEDASH_TOKEN: TOKEN,
    __USAGEDASH_ORIGIN: ORIGIN,
  };
  globalThis.setInterval = () => 0;
  const remaining = [...outcomes];
  const board = dashboard(ORIGIN, (url) =>
    url === UPDATE_URL ? remaining.shift()() : { status: 500, body: '{"detail": "synthetic"}' },
  );
  const calls = (url) => board.api.filter((call) => call.url.split('?')[0] === url);
  return {
    button: nodes.get('check-rates'),
    status: nodes.get('rates-status'),
    failures: () => nodes.get('load-error').children.map((child) => child.textContent),
    rateFailures: () =>
      nodes
        .get('load-error')
        .children.map((child) => child.textContent)
        .filter((message) => message.startsWith(NOT_UPDATED)),
    updates: () => calls(UPDATE_URL),
    tokenLoads: () => calls(TOKENS_URL).length,
  };
}

/** Clicks Check rates and waits until the page has dealt with that update's answer. */
async function checkRates(page) {
  const click = page.button.listeners.click();
  await flush(() => page.button.disabled === false);
  await click;
}

describe('the Check rates button', { concurrency: false }, () => {
  it('says why a refused or unreachable check failed, and a retry clears it and reprices', async () => {
    const page = installPage([refused, unreachable, succeeds]);
    await import('../../src/usagedash/static/app.js?rates=retry');
    await flush(() => page.tokenLoads() >= 1);
    const loadsBefore = page.tokenLoads();

    await checkRates(page);
    assert.deepEqual(page.rateFailures(), [`${NOT_UPDATED}${NO_KEY_DETAIL}`]);
    assert.equal(page.status.textContent, '');
    assert.equal(page.button.disabled, false);
    assert.equal(page.tokenLoads(), loadsBefore);

    await checkRates(page);
    assert.equal(page.rateFailures().length, 1);
    assert.equal(page.rateFailures()[0].includes(NO_KEY_DETAIL), false);
    assert.equal(page.status.textContent, '');
    assert.equal(page.button.disabled, false);
    assert.equal(page.tokenLoads(), loadsBefore);

    await checkRates(page);
    assert.deepEqual(page.rateFailures(), []);
    assert.equal(
      page.status.textContent,
      'Rates checked. Claude has 1 newly priced: ' +
        'unlisted-demo-model (input $2, cache read $0.2, output $10). Codex has no change.',
    );
    assert.equal(page.button.disabled, false);
    assert.equal(page.tokenLoads(), loadsBefore + 1);
    assert.equal(page.updates().length, 3);
  });

  it('sends a signed POST from the page, and holds the button while the check is under way', async () => {
    let finish;
    const pending = () =>
      new Promise((resolve) => {
        finish = () => resolve(succeeds());
      });
    const page = installPage([pending]);
    await import('../../src/usagedash/static/app.js?rates=pending');
    await flush(() => page.tokenLoads() >= 1);

    const click = page.button.listeners.click();
    await flush(() => page.updates().length === 1);

    assert.equal(page.button.disabled, true);
    assert.equal(page.status.textContent, CHECKING);
    const [update] = page.updates();
    assert.equal(update.method, 'POST');
    assert.match(update.authorization, /^Usagedash /);
    assert.equal(update.authorization.includes(TOKEN), false);
    assert.equal(update.body, null);

    finish();
    await click;
    assert.equal(page.button.disabled, false);
    assert.match(page.status.textContent, /^Rates checked\. /);
  });

  it('names a refusal that explains nothing by its status, and keeps the other failures on the board', async () => {
    const page = installPage([() => ({ status: 503, body: 'not json' })]);
    await import('../../src/usagedash/static/app.js?rates=status');
    await flush(() => page.failures().some((message) => message.includes('responded 500')));

    await checkRates(page);

    assert.deepEqual(page.rateFailures(), [`${NOT_UPDATED}the dashboard responded 503`]);
    assert.ok(page.failures().some((message) => message.includes('responded 500')));
  });

  it('reports an answer that lists no pages as a failure, not as a check that changed nothing', async () => {
    const page = installPage([() => ({ status: 200, body: '{"checked_at": "2026-11-10T16:00:00+00:00"}' })]);
    await import('../../src/usagedash/static/app.js?rates=shape');
    await flush(() => page.tokenLoads() >= 1);

    await checkRates(page);

    assert.deepEqual(page.rateFailures(), [`${NOT_UPDATED}a rate update does not list its pages`]);
    assert.equal(page.status.textContent, '');
  });
});
