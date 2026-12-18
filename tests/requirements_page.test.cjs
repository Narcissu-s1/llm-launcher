// 使用本地 Playwright 运行 node --test tests/requirements_page.test.cjs。
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const { pathToFileURL } = require('node:url');

const docs = path.join(__dirname, '..', 'docs');

async function launchBrowser(t) {
  let playwright;
  try {
    playwright = require.resolve('playwright');
  } catch {
    return t.skip('未安装可选的 Playwright');
  }
  const { chromium } = require(playwright);
  const options = fs.existsSync(chromium.executablePath()) ? {} : {channel: 'chrome'};
  const browser = await chromium.launch(options).catch(error => {
    if (/not found|executable doesn't exist/i.test(error.message)) return null;
    throw error;
  });
  if (!browser) return t.skip('缺少 Chromium 或 Chrome');
  t.after(() => browser.close());
  return browser;
}

test('需求页按固定标识迁移旧记录，重排和刷新后保持人工选择', async t => {
  const source = path.join(docs, 'llm-launcher-需求文档.html');
  if (!fs.existsSync(source)) return t.skip('本地需求文档未随仓库提供');
  const browser = await launchBrowser(t);
  if (!browser) return;

  // 测试副本使用独立浏览器配置，绝不改写原页面和用户进度。
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'requirements-page-'));
  t.after(() => fs.rmSync(dir, {recursive: true, force: true}));
  const file = path.join(dir, 'page.html');
  fs.copyFileSync(source, file);
  const page = await browser.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(pathToFileURL(file).href);
  const ids = await page.locator('.checklist li, .verify-tag').evaluateAll(
    elements => elements.map(el => el.id)
  );
  assert.ok(ids.every(Boolean));
  assert.equal(new Set(ids).size, ids.length);
  const first = page.locator('#req-0');
  const second = page.locator('#req-1');
  const tag = page.locator('#verify-0');
  const nfr = page.locator('[data-phase="nfr"]');
  const done = element => element.evaluate(el => el.classList.contains('done'));
  const count = page.locator('.section .count').first();
  const total = await page.locator('.checklist li').count();
  const initial = await page.locator('.checklist li.done').count();
  const originalGroup = await page.locator('.section').first().locator('li').count();
  const originalDone = await page.locator('.section').first().locator('li.done').count();

  // 在旧版首次迁移前插入和重排，避免用新版 DOM 顺序猜旧索引。
  const reordered = await page.evaluate(() => {
    localStorage.setItem('llm-launcher-checklist', JSON.stringify({0: false, 1: true}));
    localStorage.setItem('llm-launcher-verify', JSON.stringify({0: 'pending', 1: 'verified'}));
    const first = document.getElementById('req-0');
    first.before(document.getElementById('req-1'));
    const inserted = first.cloneNode(true);
    inserted.id = 'req-new';
    inserted.classList.remove('done');
    first.parentElement.prepend(inserted);
    document.getElementById('verify-0').before(document.getElementById('verify-1'));
    return '<!DOCTYPE html>' + document.documentElement.outerHTML;
  });
  fs.writeFileSync(file, reordered);
  await page.reload();
  assert.equal(await done(first), false);
  assert.equal(await done(second), true);
  assert.equal(await done(page.locator('#req-new')), false);
  assert.equal(await tag.textContent(), '待验证');
  assert.equal(await count.textContent(), (originalDone - 1) + '/' + (originalGroup + 1));
  assert.ok((await page.locator('#global-pct').textContent()).startsWith((initial - 1) + '/' + (total + 1) + ' '));
  assert.equal(await page.locator('.phase-badge').first().textContent(), '进行中');

  await first.click();
  await second.click();
  await tag.click();
  await nfr.locator('.phase-header').click();
  await nfr.locator('.verify-tag').last().click();
  await page.reload();
  assert.equal(await done(first), true);
  assert.equal(await done(second), false);
  assert.equal(await tag.textContent(), '已验证');
  assert.equal(await nfr.locator('.phase-badge').textContent(), '3/4');
  await tag.click();
  await page.reload();
  assert.equal(await tag.textContent(), '待验证');
  await nfr.locator('.phase-header').click();
  await nfr.locator('.verify-tag').last().click();
  assert.equal(await nfr.locator('.verify-tag').last().textContent(), '已完成');
  assert.equal(await nfr.locator('.phase-badge').textContent(), '4/4');
  assert.deepEqual(errors, []);
});

test('离线参数指南的卡片归属、折叠、搜索、清空和枚举', async t => {
  const source = path.join(docs, 'llama-server-参数指南.html');
  if (!fs.existsSync(source)) return t.skip('本地参数指南未随仓库提供');
  const browser = await launchBrowser(t);
  if (!browser) return;
  const page = await browser.newPage({offline: true});
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(pathToFileURL(source).href);

  const total = await page.locator('.param').count();
  assert.ok(total > 0);
  assert.equal(await page.locator('.cat > .cat-body > .param[data-keys]').count(), total);
  assert.ok((await page.locator('.topbar .sub').first().textContent()).includes(total + ' 张卡'));
  const counts = page.locator('.cat-count');
  const initial = await counts.allTextContents();
  const body = page.locator('#cat-mem .cat-body');
  const header = page.locator('#cat-mem .cat-header');
  await header.click();
  await body.waitFor({state: 'hidden'});
  await header.click();
  await body.waitFor({state: 'visible'});

  const search = page.locator('#search');
  const loadMode = page.locator('.param[data-keys~="--load-mode"]');
  const fit = page.locator('.param[data-keys~="--fit"]');
  await page.keyboard.press('/');
  assert.ok(await search.evaluate(el => el === document.activeElement));
  await page.keyboard.type('--LOAD-MODE');
  assert.ok(await loadMode.isVisible());
  assert.match(await loadMode.getAttribute('class'), /\bhighlight\b/);
  assert.equal(await fit.isVisible(), false);
  await search.fill('模型加载模式');
  assert.ok(await loadMode.isVisible());
  assert.doesNotMatch(await loadMode.getAttribute('class'), /\bhighlight\b/);
  assert.match(await page.locator('#cat-mem .cat-count').textContent(), /^1\/\d+$/);
  await search.fill('不存在的参数_xyz');
  assert.equal(await page.locator('.param:visible').count(), 0);
  await page.keyboard.press('Escape');
  assert.equal(await search.inputValue(), '');
  assert.equal(await page.locator('.cat.collapsed, .param.highlight').count(), 0);
  assert.equal(await page.locator('.param:visible').count(), total);
  assert.deepEqual(await counts.allTextContents(), initial);
  assert.deepEqual(await fit.locator('.param-vals .val').allTextContents(), ['on', 'off']);
  assert.deepEqual(errors, []);
});
