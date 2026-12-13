// Run the actual Flask-rendered scripts. No web server or provider connection is needed.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { execFileSync } = require('node:child_process');
const { chromium } = require('playwright');
const { createInstrumenter } = require('istanbul-lib-instrument');
const { createCoverageMap } = require('istanbul-lib-coverage');

const assets = JSON.parse(execFileSync(process.env.PYTHON || 'python', ['-c', [
  'import app, json',
  'client = app.app.test_client()',
  'print(json.dumps([client.get(path).text for path in ["/", "/sw.js"]]))',
].join('\n')]));
const coverage = createCoverageMap({});
function instrument(code, name) {
  const engine = createInstrumenter({ compact: false });
  const source = engine.instrumentSync(code, name);
  coverage.addFileCoverage(engine.lastFileCoverage());
  return source;
}

// Move handler bodies into the same document scope for instrumentation. Generated
// table buttons pass the row index exactly as in the original HTML string.
function instrumentPage(html) {
  const handlers = [];
  html = html.replace(/ (on\w+)="([^"]*)"/g, (_, event, body) => {
    const name = 'handle' + handlers.length;
    const index = "'+i+'";
    handlers.push(`function ${name}(event,index){${body.replace(index, 'index')}}`);
    return ` ${event}="${name}.call(this,event${body.includes(index) ? ',' + index : ''})"`;
  });
  return html.replace(/<script>([\s\S]*?)<\/script>/, (_, source) =>
    '<script>' + instrument(handlers.join('\n'), 'html-handlers.js') + '\n' +
    instrument(source, 'index.html.js') + '</script>');
}

async function serviceWorker(source) {
  const handlers = {};
  const stored = [];
  const deleted = [];
  const origin = 'http://localhost';
  let waiting = true, claimed = false, cacheName;
  const self = {
    addEventListener: (event, fn) => { handlers[event] = fn; }, location: { origin },
    skipWaiting: () => { waiting = false; }, clients: { claim: () => { claimed = true; } },
  };
  const context = {
    self, URL,
    caches: {
      open: async name => { cacheName = name; return { addAll: items => stored.push(...items) }; },
      keys: async () => ['old', cacheName],
      delete: key => deleted.push(key),
      match: req => stored.includes(new URL(req.url).pathname) ? 'cached' : undefined,
    },
    fetch: async req => {
      if (req.offline) throw new Error('offline');
      return 'network';
    },
  };
  vm.runInNewContext(instrument(source, 'sw.js'), context);
  for (const event of ['install', 'activate']) {
    let work;
    handlers[event]({ waitUntil: promise => { work = promise; } });
    await work;
  }
  assert.equal(waiting, false);
  assert.equal(claimed, true);
  assert.deepEqual(stored, ['/', '/icon.svg', '/manifest.webmanifest']);
  assert.deepEqual(deleted, ['old']);
  async function dispatch(method, url, offline = false) {
    let reply;
    handlers.fetch({ request: { method, url, offline }, respondWith: p => { reply = p; } });
    return reply;
  }
  assert.equal(await dispatch('POST', origin + '/api/volume'), undefined);
  assert.equal(await dispatch('GET', 'https://elsewhere.invalid/'), undefined);
  assert.equal(await dispatch('GET', origin), 'network');
  assert.equal(await dispatch('GET', origin, true), 'cached');
  coverage.merge(context.__coverage__);
}

const catalog = { locations: [
  { location_code: 2840, location_name: 'United States', languages: [{language_code:'en',language_name:'English'}] },
  { location_code: 9, location_name: 'A & B', languages: [{language_code:'en',language_name:'English'}] },
] };
const origin = 'http://localhost';
const partial = {
  cost: 0.03, costs: { google_ads: 0.03 }, cost_complete: false,
  raw_rows: 2, seed_count: 2, resume_at: 1, errors: ['labs_ideas: HTTP 429'],
  rows: [
    { keyword: 'green', sources: ['google_ads'], seeds: ['tea + fruit'], volume: null, kind: 'query', score: null },
    { keyword: 'leaf', sources: ['google_ads'], seeds: ['tea + fruit'], volume: 0, kind: 'query', score: null },
  ],
};
const delta = {
  cost: 0.02, costs: { labs_ideas: 0.02 }, cost_complete: true, raw_rows: 3, seed_count: 2,
  rows: [
    { keyword: 'Green', sources: ['labs_ideas'], seeds: [], seed_batch: ['tea', 'fruit'], volume: 0, kind: 'query', score: 9 },
    { keyword: 'Leaf', sources: ['labs_ideas'], seeds: [], seed_batch: ['tea', 'fruit'], volume: null, kind: 'query', score: null },
    { keyword: 'A & "B"', sources: ['labs_ideas'], seeds: [], seed_batch: ['tea', 'fruit'], volume: null, kind: 'query', score_label: 'Breakout' },
  ],
};

async function browserTests(browser) {
  const page = await browser.newPage({ acceptDownloads: true });
  const html = instrumentPage(assets[0]);
  const errors = [], requests = [];
  let replies = {};
  page.on('pageerror', err => errors.push(err.message));
  page.setDefaultTimeout(4000);
  await page.route('**/*', route => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname === '/') return route.fulfill({ contentType: 'text/html', body: html });
    if (!url.pathname.startsWith('/api/')) return route.fulfill({status: 204});
    const name = url.pathname.split('/').pop();
    requests.push({ name, ...req.postDataJSON() });
    if (!replies[name]) {
      errors.push('Unexpected request: ' + name);
      return route.abort();
    }
    return route.fulfill(replies[name]);
  });
  await page.addInitScript(() => {
    if (sessionStorage.getItem('offline')) delete Navigator.prototype.serviceWorker;
    else navigator.serviceWorker.register = async () => { throw new Error('worker unavailable'); };
  });
  const text = selector => page.locator(selector).textContent();
  const click = selector => page.locator(selector).click();
  const button = name => page.getByRole('button', {name, exact:true}).click();
  const status = async expected => {
    await page.waitForFunction(s => document.querySelector('#status').textContent.includes(s), expected);
  };
  const capture = async () => coverage.merge(await page.evaluate(() => window.__coverage__));
  const download = async () => {
    const event = page.waitForEvent('download');
    await button('CSV');
    const file = await event;
    assert.equal(file.suggestedFilename(), 'keywords.csv');
    return fs.readFileSync(await file.path(), 'utf8');
  };

  await page.goto(origin);
  assert.deepEqual(errors, []);
  assert.equal(await page.locator('#secretModal').isVisible(), true);
  await click('#secretModal .ghost');
  await button('CSV');
  await click('#volumeBtn');
  assert.match(await text('#secretStatus'), /Enter your DataForSEO/);
  await page.locator('#secretModal').click({position:{x:10,y:10}});
  await click('#discoverBtn');
  await button('Use in this tab');
  await page.waitForSelector('#secretModal', {state:'hidden'});
  await button('Credentials');
  await page.fill('#dfsLogin', ' test ');
  await page.fill('#dfsPassword', 'fake');
  replies.catalog = {json: {locations: []}};
  await button('Use in this tab');
  await status('fallback list');
  assert.equal(requests.at(-1).login, 'test');
  await page.waitForSelector('#secretModal', {state:'hidden'});
  for (const selector of ['#volumeBtn','#discoverBtn']) {
    await page.selectOption('#loc','');
    await click(selector);
    await status('Select a country');
    await page.selectOption('#loc','2764');
    assert.equal(await page.inputValue('#lang'), 'th');
    await click(selector);
    await status('Enter seed keywords');
  }
  await page.fill('#keywords', ' tea \n\n fruit ');
  await click('[value=google_ads]');
  await click('#discoverBtn');
  await status('Select at least one source');
  await click('[value=google_ads]');
  assert.equal(requests.length, 1);

  replies.catalog = {json: {locations: [{ location_code: 1, location_name: 'X', languages: [] }]}};
  await page.evaluate(() => loadCountryCatalog());
  await status('fallback list');
  replies.catalog = {json: catalog};
  await page.evaluate(() => loadCountryCatalog());
  assert.equal(await text('#status'), '');
  assert.equal(await page.inputValue('#loc'), '9');
  assert.equal(await text('#loc option:first-child'), 'A & B');
  await page.selectOption('#loc','2840');
  await page.evaluate(() => loadCountryCatalog());
  assert.equal(await page.inputValue('#loc'), '2840');
  // An older response cannot overwrite the catalog or display a stale error.
  for (const fail of [false, true]) {
    await page.evaluate(async fail => {
      const fetchOriginal = window.fetch;
      let resolve;
      window.fetch = () => new Promise(done => { resolve = done; });
      const request = loadCountryCatalog();
      window.fetch = fetchOriginal;
      await loadCountryCatalog();
      resolve(new Response(fail ? '{"error":"late"}' : '{"locations":[]}'));
      await request;
    }, fail);
    assert.equal(await text('#status'), '');
    assert.equal(await page.locator('#loc option').count(), 2);
  }

  replies.volume = {status: 502, body:'not JSON'};
  await click('#volumeBtn');
  await status('HTTP 502');
  replies.volume = {json: {}};
  await click('#volumeBtn');
  await status('Done · cost $0.0000');
  replies.volume = {json: {cost:0.03, rows:[
    {keyword:'green',source:'volume',volume:null},
    {keyword:'leaf',source:'volume',volume:0},
    {keyword:'tea',source:'volume',volume:1200},
  ]}};
  await click('#volumeBtn');
  await status('Done · cost $0.0300');
  assert.deepEqual(requests.at(-1).keywords, ['tea','fruit']);
  assert.deepEqual(await page.locator('#tbody .vol').allTextContents(), ['—','0','1,200']);
  const volumeCsv = await download();
  assert.match(volumeCsv, /"green","volume","","query","",""/);
  assert.match(volumeCsv, /"leaf","volume","","query","0",""/);

  await button('Add selected to basket');
  assert.equal(await text('#basketCount'), '0');
  await click('#tbody input >> nth=0');
  await click('#tbody input >> nth=0');
  await click('#allResults');
  assert.equal(await page.locator('#tbody input:checked').count(), 3);
  await click('#allResults');
  assert.equal(await page.locator('#tbody input:checked').count(), 0);
  await click('#allResults');
  await button('Add selected to basket');
  assert.deepEqual(await page.locator('#basketList .vol').allTextContents(), ['1,200','—','0']);
  await button('Remove duplicates');
  assert.equal(await text('#basketCount'), '3');
  await click('#basketList input >> nth=1');
  await button('Selected → seeds');
  assert.equal(await page.inputValue('#keywords'), 'green');
  await click('header button:first-of-type');
  await button('Remove selected');
  await click('#basketList button >> nth=0');
  await button('Selected → seeds');
  assert.equal(await page.inputValue('#keywords'), 'leaf');
  await button('Add all');
  page.once('dialog', d => d.dismiss());
  await button('Clear all');
  assert.equal(await text('#basketCount'), '3');
  await click('#basket .ghost >> nth=0');

  await page.fill('#keywords','tea\nfruit');
  await page.fill('#maxResults','');
  await page.fill('#relatedDepth','');
  await click('[value=labs_ideas]');
  replies.discover = {json: {error:'Invalid source'}};
  await click('#discoverBtn');
  await status('Invalid source');
  replies.discover = {json: {}};
  await click('#discoverBtn');
  await status('0 unique');
  replies.discover = {json: {errors:['a','b','c'], cost_complete:false}};
  await click('#discoverBtn');
  await status('warnings (3): a · b …');
  replies.discover = {json: partial};
  await click('#discoverBtn');
  await status('labs_ideas: HTTP 429');
  assert.match(await text('#status'), /accounted cost \$0.0300 \(final cost unknown\)/);
  assert.equal(await text('#discoverBtn'), 'Resume unfinished requests');
  assert.equal(requests.at(-1).start_at, 0);
  const count = requests.length;
  page.once('dialog', d => d.dismiss());
  await click('#discoverBtn');
  assert.equal(requests.length, count);
  replies.discover = {json: delta};
  page.once('dialog', d => d.accept());
  await click('#discoverBtn');
  await status('3 unique out of 5');
  assert.equal(requests.at(-1).start_at, 1);
  assert.equal(requests.length, count+1);
  assert.match(await text('#status'), /accounted cost \$0.0500 \(final cost unknown\)/);
  assert.match(await text('#tbody'), /google_ads, labs_ideas/);
  assert.match(await text('#tbody'), /Batch \(individual seed unknown\): tea \| fruit/);
  const csv = await download();
  assert.ok(csv.includes('"A & ""B""","labs_ideas","Batch (individual seed unknown): tea|fruit","query","","Breakout"'));
  assert.ok(csv.includes('"green","google_ads|labs_ideas","tea + fruit|Batch (individual seed unknown): tea|fruit","query","0","9"'));
  await button('Add all');
  const basket = await page.evaluate(() => JSON.parse(localStorage.getItem('keyword-basket')));
  assert.equal(basket.find(x => x.keyword==='green').volume, 0);
  assert.equal(basket.find(x => x.keyword==='A & "B"').volume, null);
  await page.locator('#backdrop').click({position:{x:10,y:10}});

  replies.discover = {json: partial};
  await click('#discoverBtn');
  await status('labs_ideas: HTTP 429');
  await page.fill('#keywords','coffee');
  assert.equal(await text('#discoverBtn'), 'Discover keywords');
  await page.evaluate(() => discoverKeywords());
  assert.equal(requests.at(-1).start_at, 0);
  await page.evaluate(() => getVolume());
  assert.equal(await text('#discoverBtn'), 'Discover keywords');
  await click('header button:first-of-type');
  page.once('dialog', d => d.accept());
  await button('Clear all');
  await button('Selected → seeds');
  assert.equal(await text('#basketCount'), '0');
  await click('#basket .ghost >> nth=0');
  const merged = await page.evaluate(() => {
    const entry = {keyword:'tea', kind:'query', sources:['trends'], seeds:['hot'], volume:0, score:10};
    const run = {cost:0.01, costs:{trends:0.01}, raw_rows:1, cost_complete:true};
    return combineDiscovery({...run,rows:[entry]},
      {...run,rows:[{...entry,volume:20,score:5}]}, 1);
  });
  assert.equal(merged.rows[0].score,10);
  assert.equal(merged.rows[0].volume,20);
  assert.equal(merged.cost_complete,true);
  assert.equal(merged.costs.trends,0.02);
  await capture();

  await page.reload();
  await page.waitForFunction(() => document.querySelector('#loc').options.length === 2);
  await page.selectOption('#loc','9');
  await button('Credentials');
  await button('Clear credentials');
  assert.equal(await page.inputValue('#dfsLogin'), '');
  assert.equal(await page.inputValue('#loc'), '');
  await page.evaluate(() => {
    sessionStorage.setItem('dfs-session','bad');
    sessionStorage.setItem('offline','1');
    localStorage.setItem('keyword-basket','bad');
  });
  await capture();
  await page.reload();
  assert.equal(await text('#basketCount'), '0');
  assert.equal(await page.locator('#secretModal').isVisible(), true);
  await page.evaluate(() => {
    basketSelect(42,true);
    mergeIntoBasket([{keyword:'   '}]);
    const loc = document.getElementById('loc');
    loc.options[0].dataset.langs = 'xx';
    syncLang();
    sstatus('ready');
  });
  assert.equal(await text('#lang'), 'xx');
  assert.equal(await text('#basketCount'), '0');
  assert.equal(await page.evaluate(() => esc(null)), '');
  assert.deepEqual(errors, []);
  await capture();
}

async function main() {
  await serviceWorker(assets[1]);
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_PATH});
  try {
    await browserTests(browser);
  } finally {
    await browser.close();
  }
  for (const name of coverage.files()) {
    const file = coverage.fileCoverageFor(name);
    console.log(name, file.toSummary().toJSON());
    for (const [id, counts] of Object.entries(file.b)) {
      if (counts.includes(0)) console.log('Missing branch', file.branchMap[id].loc.start, counts);
    }
    for (const [id,count] of Object.entries(file.s)) {
      if (!count) console.log('Missing statement', file.statementMap[id].start);
    }
  }
  for (const key of ['statements','functions','branches','lines']) {
    const metric = coverage.getCoverageSummary()[key];
    assert.equal(metric.covered, metric.total, key);
  }
}
main().catch(err => { console.error(err); process.exitCode=1; });
