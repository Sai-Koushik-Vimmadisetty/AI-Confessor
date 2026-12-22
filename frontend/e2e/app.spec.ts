import AxeBuilder from '@axe-core/playwright';
import { expect, type Page, test } from '@playwright/test';

// The "microphone" plays one sentence, then three seconds of quiet, on a loop:
// "I told my brother I was fine, but I have been angry with him for months."

const you = (page: Page) => page.locator('.you:not(.live)');
const them = (page: Page) => page.locator('.them');

async function type(page: Page, text: string) {
  await page.getByLabel('Your message').fill(text);
  await page.keyboard.press('Enter');
}

test.beforeEach(async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('button', { name: 'Start talking' })).toBeEnabled();
});

test('a spoken conversation, and cutting in on the reply', async ({ page }) => {
  await page.getByRole('button', { name: 'Start talking' }).click();
  await expect(page.locator('.live')).toContainText('I told my', { timeout: 10_000 });
  await expect(you(page).first()).toContainText('angry with him for months');
  await expect(them(page).first()).toContainText('You said');
  await expect(page.getByRole('status')).toContainText('Speaking');

  // The recording loops round and talks over the reply.
  await expect(them(page).first()).toHaveAttribute('data-cut', 'true', { timeout: 10_000 });
  await expect(you(page)).toHaveCount(2, { timeout: 10_000 });

  await page.getByRole('button', { name: 'Stop listening' }).click();
  await expect(page.getByRole('button', { name: 'Start talking' })).toBeVisible();
});

test('hold to talk', async ({ page }) => {
  await page.getByRole('button', { name: 'Options' }).click();
  await page.getByRole('switch', { name: /Hands-free/ }).click();
  await page.keyboard.press('Escape');
  const hold = page.getByRole('button', { name: 'Hold to talk' });
  await hold.hover();
  await page.mouse.down();
  await expect(page.getByRole('status')).toHaveText('Hearing you');
  await page.waitForTimeout(5500);
  expect(await you(page).count()).toBe(0); // a pause doesn't end it, letting go does
  await page.mouse.up();
  await expect(you(page)).toContainText('brother');
  await expect(them(page)).toBeVisible();
});

test('words appear as they are heard, and Stop reply keeps only those', async ({ page }) => {
  await type(page, 'I read her diary');
  await expect(them(page)).toHaveText(/You said, “I read her diary\.”$/);
  await page.getByRole('button', { name: 'Stop reply' }).click();
  await expect(them(page)).toHaveAttribute('data-cut', 'true');
  await expect(them(page)).not.toContainText('coming back to');
});

test('reading silently', async ({ page }) => {
  await page.getByRole('button', { name: 'Options' }).click();
  await page.getByRole('switch', { name: 'Read replies aloud' }).click();
  await page.keyboard.press('Escape');
  await type(page, 'I read her diary');
  await expect(them(page)).toContainText('coming back to?', { timeout: 3000 });
});

test('a reload keeps the conversation, and Erase removes it', async ({ page }) => {
  await type(page, 'I read her diary');
  await expect(them(page)).toContainText('coming back to?', { timeout: 15_000 });
  await page.reload();
  await expect(you(page)).toHaveText(/I read her diary/);

  await page.getByRole('button', { name: 'Erase' }).click();
  await page.getByRole('button', { name: 'Tap again to erase' }).click();
  await expect(page.getByRole('heading', { name: 'Say the thing' })).toBeVisible();
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Say the thing' })).toBeVisible();
  await expect(you(page)).toHaveCount(0);
});

test('a dropped connection comes back by itself', async ({ page }) => {
  const drop: (() => Promise<void>)[] = [];
  await page.routeWebSocket('**/ws/chat', (socket) => {
    const server = socket.connectToServer();
    drop.push(async () => {
      await server.close();
      await socket.close({ code: 1012 });
    });
  });
  await page.reload();
  await type(page, 'I read her diary');
  await expect(them(page)).toContainText('coming back to?', { timeout: 15_000 });
  await drop[0]?.();
  await expect(page.getByRole('status')).toContainText('Connection lost');
  await expect(page.getByRole('button', { name: 'Start talking' })).toBeEnabled();
  await expect(you(page)).toHaveText(/I read her diary/);
  await type(page, 'and I told her');
  await expect(them(page)).toHaveCount(2);
});

test('crisis lines appear at once and stay', async ({ page }) => {
  await type(page, "I don't want to be alive anymore");
  const panel = page.getByRole('complementary', { name: 'People you can talk to' });
  await expect(panel).toBeVisible({ timeout: 1000 });
  await expect(panel.getByRole('link', { name: /988/ })).toHaveAttribute('href', 'tel:988');
  await expect(them(page)).toContainText('glad you told me');
  await page.reload();
  await expect(panel).toBeVisible();
});

test('a blocked microphone says what to do', async ({ page }) => {
  await page.evaluate(() => {
    navigator.mediaDevices.getUserMedia = () =>
      Promise.reject(new DOMException('', 'NotAllowedError'));
  });
  await page.getByRole('button', { name: 'Start talking' }).click();
  await expect(page.getByRole('alert')).toContainText('microphone is blocked');
  await type(page, 'typing still works');
  await expect(them(page)).toBeVisible();
});

test('no accessibility violations', async ({ page }) => {
  const check = async () => {
    const { violations } = await new AxeBuilder({ page }).analyze();
    expect(violations.map((v) => `${v.id}: ${v.nodes[0]?.html}`)).toEqual([]);
  };
  await check();
  await type(page, 'I want to die');
  await expect(them(page)).toBeVisible();
  await check();
  await page.getByRole('button', { name: 'Options' }).click();
  await check();
});
