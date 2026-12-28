import { expect, test } from '@playwright/test';

// The agent socket is played by the test, so no backend or model is involved.
test('chat shows streamed agent text live, then the complete turn', async ({ page }) => {
  let releaseTurn!: () => void;
  const turnReleased = new Promise<void>((resolve) => (releaseTurn = resolve));

  await page.routeWebSocket('**/ws/agent', (ws) => {
    ws.onMessage(async (raw) => {
      const msg = JSON.parse(String(raw)) as { query?: string };
      if (!msg.query) return;
      const send = (type: string, data: Record<string, unknown> = {}) =>
        ws.send(JSON.stringify({ type, data }));

      send('text_delta', { text: 'Looking up ' });
      send('text_delta', { text: 'earthq' });
      await turnReleased; // hold the turn open while the test checks the partial text
      send('text', { text: 'Looking up earthquakes.' });
      send('progress', { text: 'Checking the catalog first.' });
      send('tool_use', { name: 'get_catalog', input: {} });
      send('text_delta', { text: 'Done' });
      send('text', { text: 'Done.' });
      send('usage', { input_tokens: 10, output_tokens: 5, cost_usd: 0.0001 });
      send('done');
    });
  });

  await page.goto('/?test=1');
  await page.getByTestId('chat-input').fill('show earthquakes');
  await page.getByTestId('chat-input').press('Enter');

  const reply = page.locator('.chat-msg.chat-assistant');
  await expect(reply).toHaveText('Looking up earthq'); // partial text, before the turn ends
  await expect(page.getByTestId('chat-input')).toBeDisabled();

  releaseTurn();
  // Each turn's complete text replaces its deltas; progress notes and tool lines stay in
  // between.
  await expect(reply).toHaveText(
    'Looking up earthquakes.\nChecking the catalog first.\n· get_catalog\nDone.',
  );
  await expect(page.locator('.chat-msg.chat-system')).toContainText('10 in / 5 out tokens');
  await expect(page.getByTestId('chat-input')).toBeEnabled();
});

test('follow-ups share one conversation and carry the scene; New chat starts over', async ({
  page,
}) => {
  const sockets: { queries: { query: string; scene: { layers?: unknown[] } | null }[] }[] = [];

  await page.routeWebSocket('**/ws/agent', (ws) => {
    const conn = { queries: [] as (typeof sockets)[number]['queries'] };
    sockets.push(conn);
    ws.onMessage((raw) => {
      const msg = JSON.parse(String(raw));
      if (!msg.query) return;
      conn.queries.push(msg);
      ws.send(JSON.stringify({ type: 'text', data: { text: `answer ${conn.queries.length}` } }));
      ws.send(JSON.stringify({ type: 'done', data: {} }));
    });
  });

  await page.goto('/?test=1');
  const input = page.getByTestId('chat-input');
  const ask = async (q: string) => {
    await expect(input).toBeEnabled();
    await input.fill(q);
    await input.press('Enter');
  };

  await ask('show earthquakes');
  await expect(page.locator('.chat-msg.chat-assistant').last()).toHaveText('answer 1');
  await ask('make them red');
  await expect(page.locator('.chat-msg.chat-assistant').last()).toHaveText('answer 2');

  expect(sockets).toHaveLength(1); // the follow-up reused the conversation's socket
  const [first, second] = sockets[0].queries;
  expect(second.query).toBe('make them red');
  expect(Array.isArray(first.scene?.layers)).toBe(true); // the scene rides along

  await page.getByTestId('chat-new').click();
  await expect(page.locator('.chat-msg')).toHaveCount(0);
  await ask('hello again');
  await expect(page.locator('.chat-msg.chat-assistant').last()).toHaveText('answer 1');
  expect(sockets).toHaveLength(2);
});
