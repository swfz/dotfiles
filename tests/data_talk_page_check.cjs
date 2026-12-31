// claude/skills/data-talk/assets/page.html の動作確認。ページのひな型を直したら手元で実行する(CI では動かさない)。
// Artifact の DB は、このファイルの stub で代える。python3 が必要。
//   PLAYWRIGHT=<@playwright/test か playwright があるディレクトリ> node tests/data_talk_page_check.cjs [スクリーンショットの出力先]
const { chromium } = require(process.env.PLAYWRIGHT || 'playwright');
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');

const shots = process.argv[2];
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'data-talk-'));
execFileSync('python3', [path.join(__dirname, '../claude/skills/data-talk/scripts/data_talk.py'), 'page', '--title', '問い合わせ件数を見ていく', '--source', '架空の問い合わせ', '-o', `${tmp}/page.html`]);

// ブラウザ側で動く DB の代わり。put(path, data) で Claude からの書き込みを、docs で保存された中身を見る
const stub = () => {
  // 実際の DB と同じく、書いたパスを見ている購読だけに知らせる
  const docs = (window.docs = new Map()), listeners = new Set();
  const snap = (p) => { const d = docs.get(p); return { id: p.split('/').pop(), data: () => d, metadata: { fromCache: false, hasPendingWrites: false } }; };
  const query = (c) => { const d = [...docs.keys()].filter((p) => p.startsWith(c + '/')).map(snap).sort((a, b) => (a.data().order ?? 0) - (b.data().order ?? 0)); return { docs: d, empty: !d.length, metadata: { fromCache: false } }; };
  const listen = (match, read) => (next) => { const l = { match, f: () => next(read()) }; listeners.add(l); l.f(); return () => listeners.delete(l); };
  window.put = (p, d) => { docs.set(p, d); listeners.forEach((l) => l.match(p) && l.f()); };
  // 実際の DB の update は、入れ子のオブジェクトも再帰的に混ぜる
  const merge = (a, b) => Object.fromEntries(Object.keys({ ...a, ...b }).map((k) => [k, !(k in b) ? a[k] : b[k]?.constructor === Object && a?.[k]?.constructor === Object ? merge(a[k], b[k]) : b[k]]));
  window.denied = false;
  window.delay = 0;
  window.failures = 0;
  const write = async (p, d) => { if (window.denied) { setTimeout(() => listeners.forEach((l) => l.match(p) && l.f()), 20); throw { code: 'invalid_argument' }; } if (window.failures-- > 0) throw { code: 'unavailable' }; window.put(p, d); if (window.delay) await new Promise((r) => setTimeout(r, window.delay)); };
  const collection = (c) => ({ onSnapshot: listen((p) => p.startsWith(c + '/'), () => query(c)), orderBy: () => collection(c) });
  const doc = (p) => ({ get: async () => snap(p), onSnapshot: listen((q) => q === p, () => snap(p)), set: (d) => write(p, d), update: (d) => write(p, merge(docs.get(p), d)) });
  for (const [p, d] of Object.entries(JSON.parse(sessionStorage.seed || '{}'))) docs.set(p, d);
  window.claude = { use: async () => ({ doc, collection }) };
};

const months = Array.from({ length: 12 }, (_, i) => `${i + 1}月`), companies = ['A社', 'B社', 'C社'], kinds = ['使い方', '不具合'];
const facts = months.flatMap((m, i) => companies.flatMap((c, j) => kinds.map((k, l) => ({ m, c, k, n: 10 + i * 3 + j * 7 + l * 5 + (i === 7 && !j ? 400 : 0), h: 100 + i + l * 50 }))));
const sum = (rows, key = 'n') => rows.reduce((a, r) => a + r[key], 0);
const base = { finding: '所見', query: 'select 1' };
const dims = ['company', 'kind'];
const card = {
  line: { ...base, order: 1, title: '月別の件数', chart: { type: 'line', agg: 'sum', unit: '件', hi: ['8月'], columns: ['x', ...dims, 'y'], rows: facts.map((f) => [f.m, f.c, f.k, f.n]) } },
  avg: { ...base, order: 2, title: '種別ごとの平均', chart: { type: 'bar', agg: 'avg', unit: '時間', columns: ['x', ...dims, 'y', 'weight'], rows: facts.map((f) => [f.k, f.c, f.k, f.h, f.n]) } },
  median: { ...base, order: 3, title: '中央値', chart: { type: 'bar', agg: 'none', columns: ['x', 'y'], rows: [['使い方', 8.8], ['不具合', 24.2]] } },
  stack: { ...base, order: 4, question: '内訳は？', title: '会社別の内訳', chart: { type: 'bar', agg: 'sum', columns: ['x', 'series', 'kind', 'y'], rows: facts.map((f) => [f.m, f.c, f.k, f.n]) } },
  heat: { ...base, order: 5, title: '月と会社', chart: { type: 'heatmap', agg: 'sum', columns: ['x', 'series', ...dims, 'y'], rows: facts.map((f) => [f.m, f.c, f.c, f.k, f.n]) } },
  scatter: { ...base, order: 6, title: '件数と時間', chart: { type: 'scatter', agg: 'none', xlabel: '件数', ylabel: '時間', columns: ['name', 'x', 'y', 'series', 'company'], rows: companies.map((c, i) => [c, 10 * i, 5 + i, c, c]) } },
};

(async () => {
  const server = http.createServer((_, res) => { res.setHeader('content-type', 'text/html; charset=utf-8'); res.end(fs.readFileSync(`${tmp}/page.html`)); }).listen(0, '127.0.0.1');
  await new Promise((r) => server.once('listening', r));
  const browser = await chromium.launch(), page = await browser.newPage({ viewport: { width: 1000, height: 900 } }), errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  const url = `http://127.0.0.1:${server.address().port}`;
  await page.addInitScript(stub);
  await page.goto(url);
  const put = (p, d) => page.evaluate(([a, b]) => put(a, b), [p, d]), settle = () => page.waitForTimeout(80);
  const doc = (p) => page.evaluate((a) => docs.get(a), p);
  const rects = () => page.evaluate(() => [...document.querySelectorAll('#bar,#conclusion,article,.plot')].map((e) => { const r = e.getBoundingClientRect(); return [e.id || e.dataset.id, r.top + scrollY, r.height]; }));
  const table = (id) => page.evaluate((i) => Object.fromEntries([...document.querySelectorAll(`#card-${i} tr`)].map((r) => { const c = [...r.cells].map((x) => x.textContent); return [c.slice(0, -1).join('/'), Number(c.at(-1).replaceAll(',', ''))]; })), id);
  const note = (id) => page.textContent(`#card-${id} .plot + .line`);
  const checks = [];
  const check = async (name, f) => { try { await f(); checks.push(true); console.log(`ok   ${name}`); } catch (e) { checks.push(false); console.log(`FAIL ${name}\n${e.message}`); } };

  await check('空のページが表示される', async () => assert.equal(await page.textContent('#state'), 'まだグラフがありません'));
  const empty = await rects();
  await put('meta/page', { filters: [{ key: 'company', label: '会社', values: companies }, { key: 'kind', label: '種別', values: kinds }] });
  await check('選択欄が後から届いても、上の帯の位置と高さが変わらない', async () => assert.deepEqual(await rects(), empty));
  for (const id of ['line', 'avg', 'median']) await put(`cards/${id}`, card[id]);
  await settle();
  const three = await rects();
  for (const id of ['stack', 'heat', 'scatter']) await put(`cards/${id}`, card[id]);
  await settle();
  const all = await rects();
  await check('カードを足しても既存のカードが動かない', async () => assert.deepEqual(all.slice(0, three.length), three));

  await page.evaluate(() => (window.mark = document.querySelector('#card-line svg')));
  await put('cards/line', { ...card.line });
  await check('内容が同じ更新では描き直さない', async () => assert.ok(await page.evaluate(() => window.mark === document.querySelector('#card-line svg'))));

  await page.selectOption('#f-company', 'A社');
  await settle();
  await check('絞り込みで位置と高さが変わらない', async () => assert.deepEqual(await rects(), all));
  await check('絞り込んだ合計が、元データを同じ条件で集計した値と一致する', async () => {
    const t = await table('line');
    for (const m of months) assert.equal(t[m], sum(facts.filter((f) => f.m === m && f.c === 'A社')));
  });
  await check('絞り込んだ平均が、元データの加重平均と一致する', async () => {
    const t = await table('avg');
    for (const k of kinds) { const r = facts.filter((f) => f.k === k && f.c === 'A社'); assert.equal(t[k], Math.round((sum(r, 'h') / sum(r)) * 100) / 100); }
  });
  await check('反映できないグラフは、その旨を出して数字を変えない', async () => { assert.match(await note('median'), /「会社」の絞り込みは反映していません/); assert.deepEqual(await table('median'), { 使い方: 8.8, 不具合: 24.2 }); assert.match(await note('stack'), /会社/); });
  await check('点の説明に値と条件が入る', async () => assert.match(await page.evaluate(() => [...document.querySelectorAll('#card-line title')].map((t) => t.textContent).join()), /8月: \d+件（会社=A社）/));
  const titles = (id) => page.evaluate((i) => [...document.querySelectorAll(`#card-${i} svg title`)].map((e) => e.textContent).join('|'), id);
  await check('散布図も絞り込まれ、軸の範囲は変わらない', async () => { assert.deepEqual(await table('scatter'), { 'A社/A社/0': 5 }); assert.match(await page.evaluate(() => [...document.querySelectorAll('#card-scatter svg text')].map((e) => e.textContent).join('|')), /\|20\|/); });
  await check('どの種類のグラフも、点の説明に値と、反映した条件だけが入る', async () => { assert.match(await titles('avg'), /使い方: [\d.]+時間（会社=A社）/); assert.match(await titles('heat'), /A社 8月: \d+（会社=A社）/); assert.match(await titles('scatter'), /件数 0、時間 5（会社=A社）/); assert.match(await titles('median'), /8.8（全体）/); });
  await check('数字のラベルを指しても、点の説明が取れる', async () => { for (const id of ['line', 'avg']) { await page.locator(`#card-${id}`).scrollIntoViewIfNeeded(); assert.match(await page.evaluate((i) => { const r = [...document.querySelectorAll(`#card-${i} svg text.v`)][0].getBoundingClientRect(); return document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2).querySelector('title')?.textContent || ''; }, id), /（会社=A社）/); } });
  await check('強調した点と凡例が出る', async () => { assert.equal(await page.locator('#card-line circle[r="6"]').count(), 1); assert.equal(await page.locator('#card-stack .legend span').count(), 3); });
  await check('質問とクエリが表示される', async () => { assert.equal(await page.textContent('#card-stack .head .line:not(.from)'), '質問: 内訳は？'); assert.equal(await page.textContent('#card-stack pre'), 'select 1'); });
  await check('絞り込みが DB に保存される', async () => assert.deepEqual(await doc('state/filter'), { values: { company: 'A社', kind: '' } }));
  if (shots) await page.screenshot({ path: `${shots}/filtered.png`, fullPage: true });

  await page.click('#card-line .keep');
  await settle();
  await check('残すと、そのときの条件も残る', async () => { assert.equal((await doc('cards/line')).keep, true); assert.deepEqual((await doc('cards/line')).keptFilter, { company: 'A社', kind: '' }); assert.match(await note('line'), /残したときの条件: 会社=A社/); });
  await check('残しても位置と高さが変わらない', async () => assert.deepEqual(await rects(), all));

  await put('state/filter', { values: { company: '', kind: '不具合' } });
  await settle();
  await check('Claude が DB を書くと画面の絞り込みが切り替わる', async () => { assert.equal(await page.inputValue('#f-kind'), '不具合'); assert.equal((await table('line'))['1月'], sum(facts.filter((f) => f.m === '1月' && f.k === '不具合'))); });
  await put('state/filter', { values: { company: 'ない会社' } });
  await check('選択肢にない値は無視する', async () => assert.equal(await page.inputValue('#f-company'), ''));
  await put('state/filter', { values: { company: 'A社', kind: '' } });
  await page.evaluate(() => document.querySelector('#clear').click());
  await settle();
  await check('解除すると全体の数字に戻る', async () => { assert.equal((await table('line'))['1月'], sum(facts.filter((f) => f.m === '1月'))); assert.deepEqual(await doc('state/filter'), { values: { company: '', kind: '' } }); });
  await page.evaluate(() => (window.delay = 200));
  await page.selectOption('#f-company', 'A社');
  await put('state/filter', { values: { company: 'B社', kind: '' } });
  await page.waitForTimeout(300);
  await check('保存中に届いた絞り込みも、最後は DB と一致する', async () => assert.equal(await page.inputValue('#f-company'), 'B社'));
  await page.evaluate(() => (window.delay = 0));
  await page.evaluate(() => document.querySelector('#clear').click());
  await page.evaluate(() => (window.failures = 1));
  await page.selectOption('#f-company', 'C社');
  await page.waitForTimeout(1300);
  await check('一時的な失敗は、保存し直す', async () => assert.equal((await doc('state/filter'))?.values.company, 'C社'));
  await page.evaluate(() => document.querySelector('#clear').click());
  await settle();
  await page.evaluate(() => (window.denied = true));
  await page.selectOption('#f-kind', '使い方');
  await settle();
  await check('保存を断られても、自分の画面では絞り込める', async () => { assert.equal(await page.inputValue('#f-kind'), '使い方'); assert.match(await page.textContent('#state'), /この画面だけ/); });
  await put('meta/conclusion', { points: [] });
  await check('保存を断られた人の絞り込みは、結論が届いても解除されない', async () => assert.equal(await page.inputValue('#f-kind'), '使い方'));
  await page.evaluate(() => (window.denied = false));
  await page.evaluate(() => document.querySelector('#clear').click());

  await put('meta/conclusion', { points: [{ text: '山はA社', cards: ['line', 'none'] }] });
  await check('結論が届いても下のグラフが動かない', async () => { assert.deepEqual(await rects(), all); assert.equal(await page.textContent('#conclusion summary'), '結論: 1 点'); assert.equal(await page.locator('#conclusion a').count(), 1); });

  await put('meta/conclusion', { points: [null, { text: '形違い', cards: 'line' }] });
  await check('結論の形が少し違っても表示する', async () => { assert.equal(await page.textContent('#conclusion summary'), '結論: 1 点'); assert.equal(await page.locator('#conclusion a').count(), 1); });
  await put('cards/line', { ...(await doc('cards/line')), title: '直した題名' });
  await check('題名を直すと結論のリンクも変わる', async () => assert.equal(await page.textContent('#conclusion a'), '直した題名'));
  await page.click('#conclusion summary');
  const opened = await rects();
  await put('meta/conclusion', { points: [{ text: '山はA社' }, { text: '2 点目' }] });
  await check('開いた結論に点が増えても下が動かない', async () => assert.deepEqual(await rects(), opened));
  await page.click('#card-scatter summary');
  const table1 = await rects();
  await page.selectOption('#f-company', 'A社');
  await settle();
  await check('散布図の表を開いたまま絞り込んでも動かない', async () => assert.deepEqual(await rects(), table1));
  await page.evaluate(() => document.querySelector('#clear').click());
  await page.click('#card-scatter summary');
  await page.click('#conclusion summary');

  const days = Array.from({ length: 365 }, (_, i) => new Date(Date.UTC(2026, 0, 1 + i)).toISOString().slice(0, 10));
  const extra = {
    days: { type: 'line', agg: 'sum', columns: ['x', 'y'], rows: days.map((d, i) => [d, 100 + i]) },
    dheat: { type: 'heatmap', agg: 'sum', columns: ['x', 'series', 'y'], rows: days.slice(0, 12).map((d, i) => [d, 's', i * 10]) },
    rate: { type: 'line', agg: 'avg', columns: ['x', 'y', 'weight'], rows: [['1月', 35, 10000], ['2月', 49, 10000]] },
    big: { type: 'line', agg: 'sum', columns: ['x', 'y'], rows: [['1月', 1234567890], ['2月', 2234567890]] },
    bigbar: { type: 'bar', agg: 'sum', columns: ['x', 'y'], rows: [['1月', 1234567890123]] },
    sparse: { type: 'scatter', agg: 'none', columns: ['x', 'y', 'company'], rows: [[1, 2, 'A社']] },
    near: { type: 'line', agg: 'sum', columns: ['x', 'series', 'y'], rows: months.flatMap((m, i) => companies.map((c, j) => [m, c, 400 + i + j * 8])) },
    hiEnd: { type: 'line', agg: 'sum', hi: ['12月'], columns: ['x', 'y'], rows: months.map((m, i) => [m, i === 11 ? 1220000 : 1000]) },
    neg: { type: 'bar', agg: 'sum', columns: ['x', 'y'], rows: [['a', -123456789], ['b', 223456789], ['c', 50000000]] },
    scoped: { type: 'bar', agg: 'none', scope: { company: 'A社' }, columns: ['x', 'y'], rows: [['a', 7]] },
    ints: { type: 'bar', agg: 'sum', columns: ['x', 'y'], rows: [['a', 1e12], ['a', -1e12], ['a', 1]] },
    cancel: { type: 'bar', agg: 'sum', columns: ['x', 'y'], rows: [['a', 0.1], ['a', 0.2], ['a', -0.3]] },
    nulls: { type: 'bar', agg: 'sum', columns: ['x', 'company', 'y'], rows: [['a', 'A社', null], ['b', 'B社', 1]] },
    gaps: { type: 'bar', agg: 'sum', columns: ['x', 'company', 'y'], rows: [['a', 'A社', 3], ['b', 'B社', 4]] },
  };
  for (const [id, chart] of Object.entries(extra)) await put(`cards/${id}`, { order: 10, title: id, chart });
  await settle();
  await check('日付の目盛りが省略されず、互いに区別できる', async () => { for (const id of ['days', 'dheat']) { const t = await page.evaluate((i) => [...document.querySelectorAll(`#card-${i} svg text`)].map((e) => e.textContent).filter((x) => /^20\d\d-/.test(x)), id); assert.ok(t.length > 1); assert.equal(new Set(t).size, t.length); assert.ok(t.every((x) => x.length === 10), t.join()); } });
  await check('点が密でも、指した位置の点の説明が取れる', async () => {
    await page.locator('#card-days').scrollIntoViewIfNeeded();
    const wrong = await page.evaluate(() => { const c = [...document.querySelectorAll('#card-days circle')]; return c.filter((e, i) => { const r = e.getBoundingClientRect(), hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); return !hit?.querySelector('title')?.textContent.endsWith(`: ${100 + i}`); }).length; });
    assert.equal(await page.locator('#card-days circle').count(), 365);
    assert.equal(wrong, 0);
  });
  await check('足して 0 になる小数に誤差が出ず、整数は丸めない', async () => { assert.deepEqual(await table('cancel'), { a: 0 }); assert.deepEqual(await table('ints'), { a: 1 }); });
  await check('近い系列の点を指しても、その系列の説明が取れる', async () => {
    await page.locator('#card-near').scrollIntoViewIfNeeded();
    assert.deepEqual(await page.evaluate(() => [...document.querySelectorAll('#card-near circle')].filter((c) => c.querySelector('title')).flatMap((c) => { const r = c.getBoundingClientRect(), hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2).querySelector('title')?.textContent, own = c.querySelector('title').textContent; return hit === own ? [] : [`${own} -> ${hit}`]; })), []);
  });
  await check('小さい率が 0 にならない', async () => assert.deepEqual(await table('rate'), { '1月': 0.0035, '2月': 0.0049 }));
  await check('文字が枠からはみ出さない', async () => assert.deepEqual(await page.evaluate(() => [...document.querySelectorAll('.plot svg text')].filter((t) => { const a = t.getBoundingClientRect(), b = t.closest('.plot').getBoundingClientRect(); return a.left < b.left - 1 || a.right > b.right + 1; }).map((t) => t.closest('article').id + ' ' + t.textContent)), []));
  const beforeB = await rects();
  await page.selectOption('#f-company', 'B社');
  await settle();
  await check('該当なしになっても高さが変わらず、合計は 0 になる', async () => { assert.deepEqual(await rects(), beforeB); assert.deepEqual(await table('gaps'), { a: 0, b: 4 }); assert.deepEqual(await table('nulls'), { a: 0, b: 1 }); assert.match(await page.textContent('#card-sparse .plot'), /当てはまるデータがありません/); });
  await check('条件を固定したグラフは、絞り込みが違っても固定した条件を伝える', async () => { assert.match(await titles('scoped'), /a: 7（会社=A社）/); assert.match(await note('scoped'), /会社=A社 に固定/); assert.doesNotMatch(await note('scoped'), /反映していません/); });
  await page.click('#card-median .keep');
  await settle();
  await check('反映していない条件は、残した条件に入れない', async () => assert.deepEqual((await doc('cards/median')).keptFilter, { company: '', kind: '' }));
  await page.evaluate(() => document.querySelector('#clear').click());

  const broken = { a: null, b: { type: 'pie' }, c: { type: 'line', agg: 'sum', columns: ['x', 'y'], rows: [] }, d: { type: 'line', agg: 'sum', columns: ['x', 'y'], rows: [['1月', 0]] }, e: { type: 'line', agg: 'sum', columns: ['x', 'y'], rows: [['1月', 'x'], null] }, f: { type: 'line', agg: 'sum', columns: ['x', 'y'], rows: [['a', -5], ['b', null], ['c', 3]] }, g: { type: 'bar', agg: 'sum', columns: ['x', 'y'], rows: [['<img src=x onerror=alert(1)>', -5], ['b', 3]] }, h: { type: 'heatmap', agg: 'sum', columns: ['x', 'series', 'y'], rows: [['a', 's', null]] }, i: { type: 'line', agg: 'sum', hi: 8, columns: ['x', 'y'], rows: [['a', 1]] }, j: { type: 'line', agg: 'sum', columns: ['x', 'y'], rows: [['a', 1]] } };
  for (const [id, chart] of Object.entries(broken)) await put(`cards/${id}`, { order: 20, title: id, chart });
  await settle();
  await check('壊れた定義・空・1 点・負の値・値なしでも、ほかのカードは表示される', async () => { assert.equal(await page.locator('article').count(), 30); assert.equal(await page.locator('#card-j svg').count(), 1); assert.equal(await page.locator('#card-line svg').count(), 1); assert.equal(await page.locator('#card-d svg').count(), 1); assert.match(await page.textContent('#card-b .plot'), /表示できません/); assert.match(await page.textContent('#card-c .plot'), /データがありません/); assert.equal(await page.locator('img').count(), 0); });
  await check('座標に NaN が無い', async () => assert.equal(await page.evaluate(() => /NaN|Infinity/.test(document.querySelector('#cards').innerHTML)), false));
  if (shots) await page.screenshot({ path: `${shots}/wide.png`, fullPage: true });
  await page.setViewportSize({ width: 360, height: 800 });
  await settle();
  await check('幅 360px で横にはみ出さない', async () => assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 360));
  await check('幅 360px でも、負の値がある棒の長さに差が出る', async () => { const w = await page.evaluate(() => [...document.querySelectorAll('#card-neg rect')].map((r) => Number(r.getAttribute('width')))); assert.ok(w[1] > w[0] && w[0] > w[2] && w[2] > 5, w.join()); });
  await check('折りたたみの中で、質問の全文が読める', async () => assert.match(await page.textContent('#card-stack details'), /質問: 内訳は？/));
  if (shots) await page.screenshot({ path: `${shots}/narrow.png`, fullPage: true });

  await page.evaluate(() => { docs.delete('cards/j'); put('meta/page', { filters: [{ key: 'kind', label: '種別', values: ['使い方', '不具合'] }] }); put('cards/i', docs.get('cards/i')); });
  await check('DB から消えたカードは画面からも消える', async () => assert.equal(await page.locator('#card-j').count(), 0));
  await check('絞り込みの項目を入れ替えても、残したときの条件は消えない', async () => assert.match(await note('line'), /残したときの条件: company=A社/));
  await page.selectOption('#f-kind', '不具合');
  for (let i = 0; i < 2; i++) { await page.click('#card-line .keep'); await settle(); }
  await check('項目を入れ替えて残し直すと、前の条件が混ざらない', async () => assert.deepEqual((await doc('cards/line')).keptFilter, { company: '', kind: '不具合' }));
  await put('meta/page', { filters: [{ key: 'company', label: '会社', values: companies }, { key: 'kind', label: '種別', values: kinds }] });

  // 開き直し: 印と結論が残り、結論が開いた状態で始まる
  await page.evaluate(([a, b]) => { sessionStorage.seed = JSON.stringify({ 'cards/k': { ...a, keep: true, keptFilter: { company: 'A社' } }, 'meta/page': docs.get('meta/page'), 'meta/conclusion': { points: [{ text: b, cards: ['k'] }] }, 'state/filter': { values: { company: 'B社', kind: '' } } }); }, [card.line, '山はA社']);
  await page.reload();
  await settle();
  await check('開き直しても印・条件・絞り込み・結論が出る', async () => { assert.equal(await page.textContent('#card-k .keep'), '残した'); assert.equal(await page.getAttribute('#card-k .keep', 'aria-pressed'), 'true'); assert.match(await note('k'), /会社=A社/); assert.equal(await page.inputValue('#f-company'), 'B社'); assert.equal(await page.evaluate(() => document.querySelector('#conclusion').open), true); });

  // 深掘りの並び: 右へ深掘り、同じグラフから複数出たら縦、別の話題は下の行
  await page.evaluate(() => (sessionStorage.seed = '{}'));
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.reload();
  const box = (id) => page.evaluate((i) => { const r = document.querySelector(`#card-${i}`).getBoundingClientRect(); return { left: r.left, top: r.top + scrollY, right: r.right, bottom: r.bottom + scrollY }; }, id);
  const boxes = async (ids) => Object.fromEntries(await Promise.all(ids.map(async (i) => [i, await box(i)])));
  await put('meta/page', { filters: [] });
  await put('cards/p', { ...card.line, order: 1 });
  await put('cards/q', { ...card.median, order: 2 });
  await settle();
  const roots = await boxes(['p', 'q']);
  await put('cards/p1', { ...card.median, order: 3, parent: 'p', title: '1 つ目' });
  await settle();
  const first = await boxes(['p', 'p1']);
  await check('深掘りは元のグラフの右に並び、元のグラフは動かない', async () => { assert.deepEqual(first.p, roots.p); assert.ok(first.p1.left >= first.p.right); assert.equal(first.p1.top, first.p.top); });
  await put('cards/p2', { ...card.median, order: 4, parent: 'p', title: '2 つ目' });
  await put('cards/p11', { ...card.median, order: 5, parent: 'p1', title: 'さらに右' });
  await settle();
  const tree = await boxes(['p', 'p1', 'p2', 'p11', 'q']);
  await check('同じグラフから 2 つ出すと縦に並び、先にあったグラフは動かない', async () => { assert.equal(tree.p2.left, tree.p1.left); assert.ok(tree.p2.top >= tree.p1.bottom); assert.deepEqual({ p: tree.p, p1: tree.p1 }, first); });
  await check('さらに掘ると、その右に並ぶ', async () => { assert.ok(tree.p11.left >= tree.p1.right); assert.equal(tree.p11.top, tree.p1.top); });
  await check('別の話題は、枝分かれと重ならず下の行に並ぶ', async () => { assert.equal(tree.q.left, tree.p.left); assert.ok(tree.q.top >= tree.p2.bottom); });
  await check('増えたグラフの名前が帯に出て、押すと見える位置まで動く', async () => {
    await put('cards/p111', { ...card.median, order: 6, parent: 'p11', title: '画面の外' });
    await settle();
    const seen = () => page.evaluate(() => { const r = document.querySelector('#card-p111').getBoundingClientRect(); return r.left >= 0 && r.right <= innerWidth; });
    assert.equal(await seen(), false);
    assert.match(await page.textContent('#new'), /画面の外/);
    await page.click('#new');
    await page.waitForTimeout(600);
    assert.equal(await seen(), true);
    assert.equal(await page.textContent('#new'), '');
  });
  await check('枝が長くても、ページ全体は横にはみ出さない', async () => assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 1440));
  await put('cards/loop1', { ...card.median, order: 7, parent: 'loop2' });
  await put('cards/loop2', { ...card.median, order: 8, parent: 'loop1' });
  await put('cards/orphan', { ...card.median, order: 9, parent: 'ない' });
  await page.evaluate(() => { docs.delete('cards/p1'); put('cards/q', docs.get('cards/q')); });
  await settle();
  await check('元のグラフが無い・互いを指す場合も、グラフは消えない', async () => { for (const i of ['p', 'p2', 'p11', 'p111', 'q', 'loop1', 'loop2', 'orphan']) assert.equal(await page.locator(`#card-${i} svg`).count(), 1, i); assert.equal(await page.locator('#card-p1').count(), 0); });
  await page.setViewportSize({ width: 360, height: 800 });
  await settle();
  await check('スマホ幅では縦に並び、元のグラフの名前が出る', async () => { const b = await boxes(['p', 'p2']); assert.equal(b.p.left, b.p2.left); assert.ok(b.p2.top >= b.p.bottom); assert.match(await page.innerText('#card-p2 .from'), /「月別の件数」から/); assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 360); });

  await check('例外が出ていない', async () => assert.deepEqual(errors, []));

  await browser.close();
  server.close();
  fs.rmSync(tmp, { recursive: true });
  console.log(`${checks.filter(Boolean).length}/${checks.length}`);
  process.exit(checks.every(Boolean) ? 0 : 1);
})();
