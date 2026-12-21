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
  // Each turn's complete text replaces its deltas; tool lines stay in between.
  await expect(reply).toHaveText('Looking up earthquakes.\n· get_catalog\nDone.');
  await expect(page.locator('.chat-msg.chat-system')).toContainText('10 in / 5 out tokens');
  await expect(page.getByTestId('chat-input')).toBeEnabled();
});
