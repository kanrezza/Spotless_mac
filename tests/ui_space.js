// Kiểm thử tab Dung lượng (007): FAKE_HOME=/tmp/fhu node tests/ui_space.js
const {chromium} = require('playwright');
const {spawn, execFileSync} = require('child_process');
const path = require('path'), fs = require('fs');
const OUT = path.join(__dirname, 'out'); fs.mkdirSync(OUT, {recursive: true});
const HOME = process.env.FAKE_HOME || '/tmp/fhu';
const fail = m => { console.error('❌ ' + m); process.exit(1); };
const ok = m => console.log('✓ ' + m);
fs.rmSync(HOME, {recursive: true, force: true});
execFileSync('python3', [path.join(__dirname, 'make_fake_home.py'), HOME], {stdio: 'ignore'});
const proj = path.join(HOME, 'Projects/du-an-cu');
fs.mkdirSync(proj, {recursive: true});
for (let i = 0; i < 6; i++) fs.writeFileSync(path.join(proj, `f${i}.txt`), 'lap di lap lai '.repeat(90000));
(async () => {
  const srv = spawn('python3', [path.join(__dirname, '..', 'src', 'don_mac.py'), '--native'],
    {env: {...process.env, HOME}, stdio: ['pipe', 'pipe', 'inherit']});
  const url = await new Promise(r => srv.stdout.on('data', d => { const m = String(d).match(/DONMAC_URL (\S+)/); if (m) r(m[1]); }));
  const b = await chromium.launch();
  const p = await b.newPage({viewport: {width: 1240, height: 950}, deviceScaleFactor: 2});
  const errs = []; p.on('pageerror', e => errs.push(e.message));
  p.on('dialog', d => d.accept());
  await p.goto(url);

  await p.click('[data-tab=space]');
  await p.waitForSelector('.spmap .spcell', {timeout: 60000});
  const m1 = await p.$eval('#sp-body', x => x.textContent);
  if (!m1.includes('Bản đồ dung lượng') || !m1.includes('Projects')) fail('bản đồ thiếu dữ liệu: ' + m1.slice(0, 200));
  ok('Bản đồ: vẽ ô và liệt kê thư mục');
  await p.screenshot({path: `${OUT}/space-map.png`, fullPage: true});
  await p.click('.spmap .spcell.dir[data-sppath*="Projects"]');
  await p.waitForFunction(() => document.querySelector('#sp-body').textContent.includes('Lên một cấp'), null, {timeout: 30000});
  if (!(await p.$eval('#sp-body', x => x.textContent)).includes('du-an-cu')) fail('đi sâu vào Projects không thấy thư mục con');
  ok('bấm ô thư mục → đi sâu vào trong, có đường quay lại');

  await p.click('[data-spsub=reclaim]');
  await p.waitForSelector('#sp-body .pflow', {timeout: 30000});
  const rc = await p.$eval('#sp-body', x => x.textContent);
  for (const w of ['Trống thật bây giờ', 'Lấy lại được ngay', 'Thùng rác', 'Finder'])
    if (!rc.includes(w)) fail('mục Có thể giải phóng thiếu: ' + w);
  ok('Có thể giải phóng: trống thật, lấy ngay được, giải thích Finder');

  await p.click('[data-spsub=move]');
  await p.waitForSelector('#spsrc', {timeout: 30000});
  await p.fill('#spsrc', '~/Projects/du-an-cu');
  await p.click('#spest');
  await p.waitForFunction(() => document.querySelector('#sp-body').textContent.includes('tiết kiệm'), null, {timeout: 30000});
  ok('Ước tính nén: báo trước tiết kiệm được bao nhiêu');
  await p.click('#spzip');
  await p.waitForFunction(() => document.querySelector('#sp-body').textContent.includes('Đã nén'), null, {timeout: 120000});
  if (!fs.existsSync(path.join(HOME, 'Projects/du-an-cu.tar.gz'))) fail('không thấy tệp nén');
  if (fs.existsSync(path.join(proj, 'f0.txt'))) fail('bản gốc chưa được dọn');
  ok('Nén thật: tạo .tar.gz và chuyển bản gốc vào Thùng rác');
  await p.screenshot({path: `${OUT}/space-move.png`, fullPage: true});
  await p.click('[data-spex]');
  await p.waitForFunction(() => !document.querySelector('[data-spex]'), null, {timeout: 60000});
  if (!fs.existsSync(path.join(proj, 'f0.txt'))) fail('giải nén không trả lại tệp');
  ok('Giải nén về chỗ cũ');

  await p.click('[data-tab=big]');
  await p.waitForSelector('#usedf', {timeout: 30000});
  const opts = await p.$$eval('#usedf option', o => o.map(x => x.textContent));
  if (!opts.some(o => o.includes('Chưa mở bao giờ')) || !opts.some(o => o.includes('Hơn 2 năm')))
    fail('thiếu bộ lọc lần mở: ' + opts.join('|'));
  await p.selectOption('#usedf', 'never');
  ok('Tệp lớn: có bộ lọc “chưa mở bao giờ”');

  await p.click('[data-tab=activity]');
  await p.waitForSelector('#alight', {timeout: 30000});
  await p.check('#alight');
  await p.waitForFunction(() => document.querySelector('#astamp').textContent.includes('Tiết kiệm'), null, {timeout: 20000});
  ok('Chế độ tiết kiệm: đổi nhịp cập nhật');
  if (errs.length) fail('lỗi JS: ' + errs.join(' | ')); ok('không có lỗi JS');
  await b.close(); srv.kill(); console.log('UI SPACE PASSED'); process.exit(0);
})().catch(e => fail(e.stack));
