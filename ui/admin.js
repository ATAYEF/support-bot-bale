(() => {
'use strict';
const TOKEN = document.querySelector('meta[name="admin-token"]').content;
const $ = (s, r = document) => r.querySelector(s);
const nf = new Intl.NumberFormat('fa-IR');
const toFa = (str) => String(str).replace(/\d/g, (d) => '۰۱۲۳۴۵۶۷۸۹'[d]);
const toEn = (str) => String(str).replace(/[۰-۹]/g, (d) => '۰۱۲۳۴۵۶۷۸۹'.indexOf(d)).replace(/[٠-٩]/g, (d) => '٠١٢٣٤٥٦٧٨٩'.indexOf(d));
/* تبدیل میلادی ⇄ شمسی (همان الگوریتم سمت پایتون؛ تست‌شده) */
const G_DAYS = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334];
function toJalali(gy, gm, gd) {
  const gy2 = gm > 2 ? gy + 1 : gy;
  let days = 355666 + 365 * gy + Math.floor((gy2 + 3) / 4) - Math.floor((gy2 + 99) / 100) + Math.floor((gy2 + 399) / 400) + gd + G_DAYS[gm - 1];
  let jy = -1595 + 33 * Math.floor(days / 12053); days %= 12053;
  jy += 4 * Math.floor(days / 1461); days %= 1461;
  if (days > 365) { jy += Math.floor((days - 1) / 365); days = (days - 1) % 365; }
  return days < 186 ? [jy, 1 + Math.floor(days / 31), 1 + (days % 31)] : [jy, 7 + Math.floor((days - 186) / 30), 1 + ((days - 186) % 30)];
}
/* شمسی → میلادی (وارونِ toJalali؛ همان الگوریتم سمت پایتون) */
function toGregorian(jy, jm, jd) {
  jy += 1595;
  let days = -355668 + 365 * jy + Math.floor(jy / 33) * 8 + Math.floor(((jy % 33) + 3) / 4) + jd + (jm < 7 ? (jm - 1) * 31 : (jm - 7) * 30 + 186);
  let gy = 400 * Math.floor(days / 146097); days %= 146097;
  if (days > 36524) { days -= 1; gy += 100 * Math.floor(days / 36524); days %= 36524; if (days >= 365) days += 1; }
  gy += 4 * Math.floor(days / 1461); days %= 1461;
  if (days > 365) { gy += Math.floor((days - 1) / 365); days = (days - 1) % 365; }
  let gd = days + 1;
  const mdays = [0, 31, (gy % 4 === 0 && gy % 100 !== 0) || gy % 400 === 0 ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  let gm = 0; while (gm < 13 && gd > mdays[gm]) { gd -= mdays[gm]; gm++; }
  return [gy, gm, gd];
}
const pad = (n) => String(n).padStart(2, '0');
/* epoch (ثانیه) → «۱۴۰۵/۰۷/۱۳ ۱۹:۵۱» */
function fmtTs(sec, withTime = true) {
  if (sec == null || sec === '') return '—';
  const d = new Date(Number(sec) * 1000);
  if (isNaN(d)) return String(sec);
  const [jy, jm, jd] = toJalali(d.getFullYear(), d.getMonth() + 1, d.getDate());
  return toFa(jy + '/' + pad(jm) + '/' + pad(jd) + (withTime ? ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes()) : ''));
}
/* رشتهٔ ISO محلیِ ذخیره‌شده در لاگ → شمسی */
function fmtIso(iso) { const d = new Date(iso); return isNaN(d) ? (iso || '') : fmtTs(d.getTime() / 1000); }
const todayJalali = (offsetDays = 0) => { const d = new Date(Date.now() + offsetDays * 86400000); const [y, m, dd] = toJalali(d.getFullYear(), d.getMonth() + 1, d.getDate()); return toFa(y + '/' + pad(m) + '/' + pad(dd)); };

/* ---------- ابزارهای DOM ---------- */
function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'text') el.textContent = v;
    else if (k === 'value') el.value = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2).toLowerCase(), v);
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat()) { if (kid == null || kid === false) continue; el.append(kid.nodeType ? kid : document.createTextNode(String(kid))); }
  return el;
}
const clear = (el) => { while (el.firstChild) el.removeChild(el.firstChild); return el; };

async function api(method, path, body) {
  const res = await fetch(path, { method, headers: { 'X-Admin-Token': TOKEN, 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) });
  if (!res.ok) {
    let msg = res.statusText, data = null;
    try { data = await res.json(); msg = data.error || msg; } catch (_) { /* بدنهٔ غیر JSON */ }
    if (res.status === 401 && data && data.login) { location.reload(); }  // نشست پایان یافته یا ربات ری‌استارت شده: صفحهٔ ورود
    const e = new Error(msg); e.status = res.status; throw e;
  }
  return (res.headers.get('content-type') || '').includes('json') ? res.json() : res;
}

function toast(msg, kind) {
  const el = h('div', { class: 'toast' + (kind === 'error' ? ' error' : ''), role: kind === 'error' ? 'alert' : 'status', text: msg });
  $('#toasts').append(el);
  const remove = () => el.remove();
  el.addEventListener('click', remove);           // کلیک همیشه بستن فوری است
  if (kind === 'error') el.title = 'برای بستن کلیک کنید';
  setTimeout(remove, kind === 'error' ? 9000 : 3500);  // خطاها بیشتر می‌مانند ولی بالاخره محو می‌شوند
}
let busyOps = 0;  // عملیات‌های در حال انجام (دکمه‌ها): تا پایان آن‌ها تازه‌سازی پس‌زمینه صبر می‌کند
async function guard(button, fn) {
  if (button) button.disabled = true;
  busyOps++;
  try { return await fn(); } catch (e) { toast(e.message || 'خطای ناشناخته', 'error'); } finally { busyOps--; if (button) button.disabled = false; }
}

/* هشدار ترک فرم‌های بخش‌ها (بجز پایگاه دانش که وضعیت ویژهٔ خودش را دارد): وضعیت هر بخش پس از هر بارگذاری‌اش
   «پاک» ثبت می‌شود؛ هر تغییر بعد از آن یعنی ذخیره‌نشده، و جابه‌جایی بخش یا بستن صفحه قبل از ذخیره هشدار می‌دهد. */
const cleanSnapshots = {};
function formSnapshot(id) {
  const root = $('#sec-' + id);
  if (!root) return '';
  return JSON.stringify([...root.querySelectorAll('input, textarea, select')]
    .filter((el) => !['search', 'file', 'button', 'submit'].includes(el.type) && !el.hasAttribute('data-nodirty'))  // فیلترهای نمایش داده نیستند
    .map((el) => (el.type === 'checkbox' || el.type === 'radio' ? el.checked : el.value)));
}
function markClean(id = current) { if (id && id !== 'knowledge') cleanSnapshots[id] = formSnapshot(id); }
function sectionDirty(id = current) {
  return !!id && id !== 'knowledge' && id in cleanSnapshots && cleanSnapshots[id] !== formSnapshot(id);
}
window.addEventListener('beforeunload', (e) => { if (sectionDirty()) { e.preventDefault(); e.returnValue = ''; } });

/* تازه‌سازی پس‌زمینه بدون جابه‌جا کردن کاربر: اسکرول صفحه و بخش‌های اسکرول‌شده، فوکوس روی دکمه‌ها و ردیف‌های بازشده
   پس از بازسازی برمی‌گردند. */
async function refreshKeepingView(load) {
  const sec = $('#sec-' + current);
  const win = { x: window.scrollX, y: window.scrollY };
  const scrolled = [...sec.querySelectorAll('*')].filter((el) => el.scrollTop > 0).map((el) => [el, el.scrollTop]);
  const act = document.activeElement;
  const sig = (el) => el.tagName + '|' + (el.textContent || '').trim().slice(0, 60);
  const focusSig = act && sec.contains(act) && /^(BUTTON|A)$/.test(act.tagName) ? sig(act) : null;
  const focusIndex = focusSig ? [...sec.querySelectorAll(act.tagName)].filter((x) => sig(x) === focusSig).indexOf(act) : -1;
  const openRows = [...sec.querySelectorAll('tr.ref-row[aria-expanded="true"][data-tid]')].map((r) => r.dataset.tid);
  try {
    await load();
  } finally {
    window.scrollTo(win.x, win.y);
    for (const [el, top] of scrolled) if (el.isConnected) el.scrollTop = top;
    for (const tid of openRows) {
      const row = sec.querySelector('tr.ref-row[data-tid="' + tid + '"]');
      if (row && row.getAttribute('aria-expanded') !== 'true') row.click();
    }
    if (focusSig && focusIndex >= 0) {
      const same = [...sec.querySelectorAll(focusSig.split('|')[0].toLowerCase())].filter((x) => sig(x) === focusSig);
      if (same[focusIndex]) same[focusIndex].focus({ preventScroll: true });
    }
  }
}

/* ---------- دیالوگ تأیید/پرسش: جایگزین accessible برای confirm() و prompt() بومی ----------
   مزیت‌ها: هم‌شکل و هم‌زبان بقیهٔ پنل، قابل بومی‌سازی، فوکوس محبوس با <dialog>، بستن با Escape،
   و برچسب‌گذاری با aria-labelledby/aria-describedby برای صفحه‌خوان‌ها. هر دو حالت Promise برمی‌گردانند:
   askConfirm ← true/null  |  askPrompt ← متن وارد‌شده/null (لغو). */
const askDlg = $('#askDialog'), askInput = $('#askInput');
let askMode = null, askResolve = null;
function askConfirm(msg, opts) {
  const o = opts || {};
  return new Promise((resolve) => {
    askResolve = resolve; askMode = 'confirm';
    $('#askTitle').textContent = o.title || 'تأیید';
    $('#askMsg').textContent = msg;
    $('#askField').hidden = true;
    const ok = $('#askOk');
    ok.textContent = o.okText || 'تأیید';
    ok.className = o.danger ? 'danger' : 'primary';
    askDlg.showModal();
    ok.focus();
  });
}
function askPrompt(msg, opts) {
  const o = opts || {};
  return new Promise((resolve) => {
    askResolve = resolve; askMode = 'prompt';
    $('#askTitle').textContent = o.title || 'پرسش';
    $('#askMsg').textContent = msg;
    $('#askLabel').textContent = o.label || 'پاسخ';
    $('#askField').hidden = false;
    askInput.value = o.value || '';
    askInput.placeholder = o.placeholder || '';
    const ok = $('#askOk');
    ok.textContent = o.okText || 'تأیید';
    ok.className = 'primary';
    askDlg.showModal();
    askInput.focus(); askInput.select();
  });
}
$('#askOk').addEventListener('click', () => askDlg.close('ok'));
$('#askCancel').addEventListener('click', () => askDlg.close('cancel'));
askInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); $('#askOk').click(); } });
askDlg.addEventListener('close', () => {
  const resolve = askResolve, mode = askMode;
  askResolve = null; askMode = null;
  if (!resolve) return;
  if (askDlg.returnValue === 'ok') resolve(mode === 'prompt' ? askInput.value : true);
  else resolve(null);  // انصراف یا Escape
});
const ago = (sec) => sec < 90 ? 'چند لحظه' : sec < 5400 ? nf.format(Math.round(sec / 60)) + ' دقیقه' : sec < 172800 ? nf.format(Math.round(sec / 3600)) + ' ساعت' : nf.format(Math.round(sec / 86400)) + ' روز';
// زمان نسبی فهرست گفتگوها: بیش از ۶۰ تا ۱۲۰ دقیقه «۱ ساعت»؛ بیش از ۲۴ ساعت بر اساس تعداد روزهای تقویمی (به وقت تهران):
// یک روز «دیروز»، دو روز و بیشتر «۲ روز» و …
const TEHRAN_DAY = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Tehran', year: 'numeric', month: '2-digit', day: '2-digit' });
function tehranDayNumber(ms) {
  const [y, mo, d] = TEHRAN_DAY.format(new Date(ms)).split('-').map(Number);
  return Math.round(Date.UTC(y, mo - 1, d) / 86400000);
}
const agoChat = (sec) => {
  if (sec < 90) return 'چند لحظه';
  if (sec < 3600) return nf.format(Math.round(sec / 60)) + ' دقیقه';          // زیر ۶۰ دقیقه: بر حسب دقیقه
  if (sec <= 86400) return nf.format(Math.round(sec / 3600)) + ' ساعت';       // بیش از ۶۰ دقیقه تا ۲۴ ساعت: بر حسب ساعت
  const days = tehranDayNumber(Date.now()) - tehranDayNumber(Date.now() - sec * 1000);  // بیش از ۲۴ ساعت: روز تقویمی (تهران)
  return days <= 1 ? 'دیروز' : nf.format(days) + ' روز';
};
/* رجیستری مسیرها (کد پایدار ← دسته/رنگ/برچسب)؛ از /api/routes بارگذاری می‌شود. اگر نرسید، به تطبیق قدیمیِ متن فارسی برمی‌گردیم. */
let ROUTE_META = {};
async function loadRoutes() {
  try { ROUTE_META = Object.fromEntries((await api('GET', '/api/routes')).map((r) => [r.code, r])); } catch (e) { /* پنل بدون رجیستری هم کار می‌کند */ }
}
const statusClass = (s, code) => {
  if (code && ROUTE_META[code]) return ROUTE_META[code].tone;
  const b = (s || '').split(' | ')[0];
  if (/^(پاسخ از FAQ|پاسخ از حافظه|پاسخ از مدل)/.test(b)) return /خطای سرویس/.test(s || '') ? 'danger' : 'ok';
  if (b.startsWith('ارجاع به کارشناس')) return 'warn';
  if (b.startsWith('محدودیت نرخ')) return 'danger';
  if (b.startsWith('بی‌ربط')) return 'muted';
  return 'info';
};

/* ---------- ناوبری ---------- */
const SECTIONS = {
  outrules: ['قواعد خروجی مدل', 'قواعدی که مدل همیشه باید رعایت کند یا هرگز نگوید؛ عبارت ممنوع، جمله‌های حاوی آن را از پاسخ حذف می‌کند.'],
  syslog: ['گزارش سیستم', 'همان رویدادهای پنجرهٔ cmd ربات، جدیدترین اول؛ فیلتر بر اساس سطح و جست‌وجو در متن.'],
  overview: ['نمای کلی', 'وضعیت و عملکرد ربات در بازهٔ انتخابی.'],
  referrals: ['ارجاع‌ها', 'صندوق ارجاع‌های باز، آرشیو پاسخ‌های کارشناس و پرسش‌های پیشنهادی.'],
  unanswered: ['خلأهای دانش', 'پرسش‌هایی که ربات پاسخ قطعی نداشت؛ با افزودن به FAQ یا پایگاه دانش، دانش ربات را کامل کنید.'],
  cost: ['هزینه و مصرف', 'مصرف توکن، هزینهٔ تخمینی و صرفهٔ مسیرهای بدون مدل.'],
  tester: ['آزمایش پیام', 'ببینید یک پیام در ربات چه مسیری را طی می‌کند.'],
  tuning: ['بازیابی و مدل', 'آستانه‌های بازیابی، طول گفتگو، سقف خروجی، حافظه و قیمت مدل — بدون ری‌استارت.'],
  limits: ['سقف پیام‌ها', 'محدودیت تعداد و طول پیام کاربران.'],
  announcements: ['اطلاعیه‌ها', 'اطلاعیهٔ عمومی یا هدفمند با کلیدواژه.'],
  faqs: ['پرسش‌های متداول', 'پاسخ‌های تأییدشده که بدون مدل ارسال می‌شوند.'],
  irrelevant: ['سوالات نامرتبط', 'واژه‌ها و جمله‌هایی (سلام، تشکر و ...) که بدون مدل «بی‌ربط» حساب می‌شوند.'],
  replies: ['پاسخ‌های پیش‌فرض', 'متن پاسخ‌های آمادهٔ ربات (بی‌ربط، تصویر، محدودیت‌ها، خطاها و ...) که بدون مدل ارسال می‌شوند؛ بازنویسی بلافاصله اعمال می‌شود.'],
  memory: ['حافظهٔ پاسخ‌ها', 'پاسخ‌های ذخیره‌شدهٔ ربات برای پرسش‌های تکراری؛ مشاهده، جست‌وجو و حذف.'],
  expert: ['پشتیبان ربات', 'ارجاع‌ها و پیام‌های نیازمند پشتیبان به همهٔ افراد این فهرست می‌رسند؛ هر تغییر بلافاصله اعمال می‌شود.'],
  eval: ['آزمون ربات', 'بررسی خودکار اینکه پرسش‌های آزمایشی به درستی پاسخ داده می‌شوند؛ بعد از هر تغییر، بدون مدل و بدون هزینه.'],
  knowledge: ['پایگاه دانش', 'ویرایش مستندات با بررسی ساختار و نسخه‌بندی.'],
  logs: ['گفتگوها', 'فهرست گفتگوهای کاربران با ربات؛ جست‌وجو، فیلتر (تاریخ شمسی) و خروجی CSV.'],
  send: ['ارسال پیام', 'ارسال پیام عمومی به همهٔ کاربران یا پیام خصوصی از طریق چت آی‌دی.'],
  access: ['دسترسی ادمین', 'آدرس، پورت و رمز عبور پنل؛ برای باز کردن پنل از رایانهٔ دیگر.'],
  backup: ['پشتیبان‌گیری', 'همه‌چیز در دیتابیس است؛ این بخش فایل‌های نمود در data را به‌روز می‌کند و متن فایل‌ها را از آن‌ها برمی‌گرداند.'],
};
let current = null;
const loaders = {};
async function showSection(id) {
  if (!SECTIONS[id]) id = 'overview';
  if (current === 'knowledge' && id !== 'knowledge' && kb.dirty) {
    const leave = await askConfirm('تغییرات ذخیره‌نشدهٔ پایگاه دانش از بین نمی‌رود ولی ذخیره هم نشده است. خارج شوید؟', { okText: 'خروج', danger: true });
    if (!leave) {
      // اگر هش از طریق دکمهٔ بازگشت مرورگر عوض شده باشد، با بخش فعلی هماهنگ می‌مانیم
      if (location.hash !== '#' + current) history.replaceState(null, '', '#' + current);
      return;
    }
  }
  if (current && current !== id && sectionDirty(current)) {
    const leave = await askConfirm('تغییرات ذخیره‌نشدهٔ این بخش از بین می‌رود. خارج شوید؟', { okText: 'خروج', danger: true });
    if (!leave) {
      if (location.hash !== '#' + current) history.replaceState(null, '', '#' + current);
      return;
    }
  }
  current = id;
  ensureSectionGroupOpen(id);
  for (const s of Object.keys(SECTIONS)) $('#sec-' + s).hidden = s !== id;
  document.body.classList.toggle('view-chat', id === 'logs');  // گفتگوها: صفحه با ارتفاع ثابت؛ فقط فهرست و ترد پیام اسکرول می‌خورند
  for (const b of document.querySelectorAll('#nav button[data-section]')) { if (b.dataset.section === id) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current'); }
  const pageTitle = $('#pageTitle');
  pageTitle.textContent = SECTIONS[id][0]; $('#pageHint').textContent = SECTIONS[id][1];
  document.title = SECTIONS[id][0] + ' | پنل مدیریت ربات';
  // pushState (نه replaceState): هر تعویض بخش یک ورودی تاریخچه می‌سازد تا دکمهٔ بازگشت مرورگر بین بخش‌ها حرکت کند
  if (location.hash !== '#' + id) history.pushState(null, '', '#' + id);
  // انتقال فوکوس به عنوان بخش؛ صفحه‌خوان عنوان جدید را می‌خواند و کاربر کیبورد نقطهٔ شروع را می‌یابد
  pageTitle.setAttribute('tabindex', '-1');
  pageTitle.focus({ preventScroll: true });
  await guard(null, () => loaders[id] && loaders[id]());
}
for (const b of document.querySelectorAll('#nav button[data-section]')) b.addEventListener('click', () => showSection(b.dataset.section));
for (const b of document.querySelectorAll('[data-go]')) b.addEventListener('click', () => showSection(b.dataset.go));

/* ---------- گروه‌های منوی اصلی ---------- */
const NAV_GROUPS = ['support', 'knowledge', 'quality', 'behavior'];
function setNavGroup(name, open) {
  const btn = document.querySelector('.nav-group-toggle[data-nav-group="' + name + '"]');
  const panel = document.querySelector('[data-nav-group-panel="' + name + '"]');
  if (!btn || !panel) return;
  btn.setAttribute('aria-expanded', String(open));
  panel.hidden = !open;
}
/* همهٔ گروه‌ها هنگام باز شدن پنل بسته‌اند؛ وضعیت باز/بستهٔ گروه‌ها ذخیره نمی‌شود. */
for (const name of NAV_GROUPS) {
  const btn = document.querySelector('.nav-group-toggle[data-nav-group="' + name + '"]');
  setNavGroup(name, false);
  btn?.addEventListener('click', () => setNavGroup(name, btn.getAttribute('aria-expanded') !== 'true'));
}
function ensureSectionGroupOpen(id) {
  const child = document.querySelector('#nav button[data-section="' + id + '"]');
  const panel = child?.closest('.nav-group');
  const name = panel?.dataset.navGroupPanel;
  if (name) setNavGroup(name, true);
}

const mobileMenu = $('#mobileMenu'), navBackdrop = $('#navBackdrop');
function closeMobileNav() { $('.sidebar').classList.remove('mobile-open'); navBackdrop.hidden = true; }
mobileMenu.addEventListener('click', () => { $('.sidebar').classList.add('mobile-open'); navBackdrop.hidden = false; });
navBackdrop.addEventListener('click', closeMobileNav);
for (const b of document.querySelectorAll('#nav button[data-section]')) b.addEventListener('click', () => { if (window.matchMedia('(max-width: 900px)').matches) closeMobileNav(); });

/* ---------- سلامت (نشان بالای صفحه) ---------- */
async function refreshHealth() {
  try {
    const st = await api('GET', '/api/state');
    const hl = st.health, now = Date.now() / 1000, pill = $('#health');
    $('#appVersion').textContent = hl.version ? 'نسخه ' + hl.version + ' · به‌روزرسانی ' + hl.updated_at : '';
    const stale = hl.last_poll_ok && now - hl.last_poll_ok > 120;
    const recentErr = hl.last_error && now - hl.last_error.ts < 300;
    let cls = 'ok', txt = '● فعال';
    if (hl.outbox_pending > 0) { cls = 'warn'; txt = '● ' + nf.format(hl.outbox_pending) + ' اعلان در صف ارسال'; }
    if (stale || recentErr) { cls = 'danger'; txt = stale ? '● دریافت پیام متوقف است' : '● خطای اخیر'; }
    pill.className = 'pill ' + cls; pill.textContent = txt;
    pill.title = hl.last_error ? 'آخرین خطا: ' + hl.last_error.text : '';
    const sBadge = $('#supportBadge'); sBadge.hidden = !hl.support_waiting; sBadge.textContent = nf.format(hl.support_waiting);
    return st;
  } catch (e) { const pill = $('#health'); pill.className = 'pill danger'; pill.textContent = '● ارتباط با ربات قطع است'; return null; }
}

/* ---------- نمای کلی ---------- */
const GROUP_LABELS = { filtered: 'بی‌ربط', faq: 'پاسخ از FAQ', cache: 'پاسخ از حافظه', model: 'پاسخ از مدل', referral: 'ارجاع به کارشناس', rate: 'محدودیت نرخ', other: 'سایر' };
let verFormReady = false;
async function loadVersionCard() {
  const card = $('#versionCard');
  let v;
  try { v = await api('GET', '/api/version'); } catch (e) { card.hidden = true; return; }
  card.hidden = false;
  $('#verNow').textContent = 'اکنون: نسخه ' + v.version + ' · به‌روزرسانی ' + v.updated_at + (v.code_version !== v.version || v.code_updated_at !== v.updated_at ? ' · فایل version.py: ' + v.code_version + ' (' + v.code_updated_at + ')' : '');
  $('#verNumber').value = v.code_version || v.version || '';
  $('#verDate').placeholder = v.updated_at;
  if (!verFormReady) { $('#verDate').value = ''; verFormReady = true; }
  try {
    const u = await api('GET', '/api/update/check');
    const status = $('#updateStatus'), install = $('#updateInstall');
    status.textContent = u.supported ? (u.update_available ? 'نسخه ' + u.available_version + ' آماده است.' : 'این نسخه به‌روز است.') : (u.message || 'بروزرسانی در دسترس نیست.');
    install.hidden = !u.update_available;
  } catch (e) { $('#updateStatus').textContent = e.message || 'بررسی بروزرسانی ناموفق بود.'; }
}

$('#updateCheck').addEventListener('click', () => guard($('#updateCheck'), async () => {
  const u = await api('GET', '/api/update/check');
  $('#updateStatus').textContent = u.supported ? (u.update_available ? 'نسخه ' + u.available_version + ' آماده است.' : 'این نسخه به‌روز است.') : (u.message || 'بروزرسانی در دسترس نیست.');
  $('#updateInstall').hidden = !u.update_available;
}));
$('#updateInstall').addEventListener('click', () => guard($('#updateInstall'), async () => {
  if (!(await askConfirm('نسخه جدید دریافت و برنامه پس از نصب دوباره اجرا شود؟'))) return;
  const progress = $('#updateProgress');
  progress.hidden = false;
  $('#updateInstall').disabled = true;
  await api('POST', '/api/update/install', {});
  $('#updateStatus').textContent = 'بروزرسانی دریافت شد؛ برنامه در حال راه‌اندازی مجدد است.';
}));
$('#verSave').addEventListener('click', () => guard($('#verSave'), async () => {
  const body = { updated_at: $('#verDate').value.trim() };
  if (!(await askConfirm('شماره نسخه و تاریخ به‌روزرسانی تغییر کند؟ (فیلد خالی = بدون تغییر)'))) return;
  try { await api('PUT', '/api/version', body); }
  catch (err) {
    if (/شماره نسخه/.test(err.message)) return setFieldError($('#verNumber'), err.message);
    if (/تاریخ/.test(err.message)) return setFieldError($('#verDate'), err.message);
    throw err;
  }
  $('#verNumber').value = ''; $('#verDate').value = '';
  toast('شماره نسخه ذخیره شد.'); await refreshHealth(); await loadVersionCard();
}));
$('#verReset').addEventListener('click', () => guard($('#verReset'), async () => {
  if (!(await askConfirm('شماره نسخه و تاریخ با مقدار فایل version.py جایگزین شود؟', { danger: true }))) return;
  await api('POST', '/api/version/reset', {});
  toast('با مقدار فایل version.py همگام شد.'); await refreshHealth(); await loadVersionCard();
}));
loaders.overview = async () => {
  loadVersionCard().catch(() => {});
  const [st, stats, sat] = await Promise.all([refreshHealth(), api('GET', '/api/stats?days=' + $('#statDays').value),
    api('GET', '/api/satisfaction?days=' + $('#statDays').value).catch(() => null)]);
  const hl = st && st.health ? st.health : {};
  const k = st && st.knowledge ? st.knowledge : {};
  const openRef = Number(hl.open_referrals || 0);
  const total = Number(stats.total || 0);
  const freePct = Number(stats.free_pct || 0);
  const responsePct = total ? Math.round((100 * (total - openRef)) / total) : 0;
  const usersTotal = Number((await api('GET', '/api/users?limit=1').catch(() => ({ total: 0 }))).total || 0);

  const cards = [
    ['پیام‌ها', nf.format(total), 'در بازه انتخابی'],
    ['تعداد کاربران', nf.format(usersTotal), 'کاربرانی که با ربات گفتگو کرده‌اند'],
    ['ارجاع باز', nf.format(openRef), openRef ? 'نیازمند اقدام' : 'همه پاسخ داده شده'],
    ['بدون هزینه مدل', nf.format(freePct) + '٪', 'پاسخ بدون فراخوانی مدل'],
  ];
  const box = clear($('#statCards'));
  for (const [label, value, note] of cards) box.append(
    h('div', { class: 'stat' }, h('span', { text: label }), h('strong', { text: value }), h('small', { text: note }))
  );

  const attention = clear($('#attentionBox'));
  const issues = [];
  if (openRef) issues.push({ cls: 'danger', text: nf.format(openRef) + ' کاربر منتظر پاسخ کارشناس هستند.', go: 'referrals', action: 'مشاهده ارجاع‌ها' });
  if (Number(hl.outbox_pending || 0)) issues.push({ cls: 'warn', text: nf.format(hl.outbox_pending) + ' پیام در صف ارسال مانده و هنوز فرستاده نشده است.', go: 'syslog', action: 'بررسی لاگ‌ها' });
  if (hl.last_error) issues.push({ cls: 'danger', text: 'آخرین خطا: ' + hl.last_error.text, go: 'syslog', action: 'مشاهده لاگ‌ها' });
  const stale = hl.last_poll_ok && Date.now() / 1000 - hl.last_poll_ok > 120;
  if (stale) issues.push({ cls: 'danger', text: 'دریافت پیام بیش از ۲ دقیقه است که به‌روزرسانی نشده.', go: 'syslog', action: 'بررسی لاگ‌ها' });
  attention.hidden = false;
  attention.className = 'attention-box' + (issues.some(x => x.cls === 'danger') ? ' danger' : '');
  if (!issues.length) {
    attention.append(h('div', { class: 'attention-title' }, h('strong', { text: '✓ همه چیز مرتب است' }), h('span', { class: 'badge ok', text: 'عملیات عادی' })));
    attention.append(h('div', { class: 'hint', text: 'در حال حاضر موردی نیازمند اقدام فوری نیست.' }));
  } else {
    attention.append(h('div', { class: 'attention-title' }, h('strong', { text: '⚠ نیازمند توجه' }), h('span', { class: 'badge ' + (issues.some(x => x.cls === 'danger') ? 'danger' : 'warn'), text: nf.format(issues.length) + ' مورد' })));
    const list = h('div', { class: 'attention-list' });
    for (const item of issues) {
      const btn = h('button', { type: 'button', class: 'ghost small', text: item.action, onclick: () => showSection(item.go) });
      list.append(h('div', { class: 'attention-item' }, h('span', {}, h('i', { class: 'attention-dot ' + item.cls }), h('span', { text: item.text })), btn));
    }
    attention.append(list);
  }

  const bars = clear($('#groupBars'));
  const entries = Object.entries(stats.groups || {}).sort((a, b) => b[1] - a[1]);
  if (!entries.length) bars.append(h('p', { class: 'empty', text: 'در این بازه پیامی ثبت نشده است.' }));
  const max = entries.length ? entries[0][1] : 1;
  // درصد هر مسیر از کل پاسخ‌های بازهٔ انتخابی؛ زیر ۱۰٪ با یک رقم اعشار (مثلاً ۰٫۵٪) تا مسیرهای کوچک صفر نشوند
  const groupTotal = entries.reduce((sum, [, n]) => sum + n, 0);
  for (const [g, n] of entries) {
    const fill = h('div', { class: 'fill' }); fill.style.width = Math.max(2, Math.round(100 * n / max)) + '%';
    const pct = groupTotal ? (100 * n / groupTotal) : 0;
    const pctText = nf.format(pct < 10 ? Math.round(pct * 10) / 10 : Math.round(pct)) + '٪';
    bars.append(h('div', { class: 'bar' }, h('span', { text: GROUP_LABELS[g] || g }), h('div', { class: 'track' }, fill),
      h('span', { class: 'bar-value', text: nf.format(n) + ' (' + pctText + ')', title: 'سهم این مسیر: ' + pctText + ' از ' + nf.format(groupTotal) + ' پاسخ' })));
  }

  const satBox = clear($('#satisfaction'));
  if (sat) {
    const allTime = sat.all_time || { total: 0 };
    if (!sat.total) {
      satBox.append(h('p', { class: 'empty', text: 'در این بازه امتیازی ثبت نشده است.' + (allTime.total ? ' از ابتدا: ' + nf.format(allTime.total) + ' امتیاز، میانگین ' + nf.format(allTime.average) + ' از ۵.' : '') }));
    } else {
      const LABELS = ['خیلی ضعیف', 'ضعیف', 'متوسط', 'خوب', 'عالی'];
      satBox.append(h('p', { class: 'sat-summary' }, h('strong', { class: 'sat-avg', text: nf.format(sat.average) }), h('span', { text: 'از ۵ · ' + nf.format(sat.total) + ' امتیاز در این بازه' + (allTime.total !== sat.total ? ' · از ابتدا: میانگین ' + nf.format(allTime.average) + ' (' + nf.format(allTime.total) + ' امتیاز)' : '') })));
      const top = Math.max(...sat.dist, 1);
      const list = h('div', { class: 'bars' });
      for (let i = 4; i >= 0; i--) {
        const n = sat.dist[i];
        const fill = h('div', { class: 'fill' }); fill.style.width = (n ? Math.max(2, Math.round(100 * n / top)) : 0) + '%';
        list.append(h('div', { class: 'bar' }, h('span', { text: nf.format(i + 1) + ' — ' + LABELS[i] }), h('div', { class: 'track' }, fill),
          h('span', { class: 'bar-value', text: nf.format(n) + ' (' + nf.format(Math.round(100 * n / sat.total)) + '٪)' })));
      }
      satBox.append(list);
    }
  }

  const sys = clear($('#systemStatus'));
  const activeAnn = Number((st && st.announcements) || 0);  // اطلاعیه‌های فعال (نه صف ارسال)
  const recentErr = hl.last_error && Date.now() / 1000 - hl.last_error.ts < 300;
  const systemRows = [
    ['دریافت پیام', stale ? 'متوقف/کند' : 'فعال', stale ? 'danger' : 'ok'],
    ['ارسال پیام', recentErr ? 'بررسی شود' : 'فعال', recentErr ? 'warn' : 'ok'],
    ['پایگاه دانش', k.services ? nf.format(k.services) + ' سرویس' : 'فعال', 'ok'],
    ['اطلاعیه‌های فعال', activeAnn ? nf.format(activeAnn) + ' مورد' : 'ندارد', 'ok'],
    ['صف ارسال پیام', hl.outbox_pending ? nf.format(hl.outbox_pending) + ' پیام' : 'خالی', hl.outbox_pending ? 'warn' : 'ok'],
  ];
  for (const [label, value, state] of systemRows) sys.append(h('div', { class: 'system-row' }, h('span', { class: 'label' }, h('i', { class: 'status-dot ' + (state === 'ok' ? '' : state) }), label), h('span', { class: 'value', text: value })));

  const dl = clear($('#healthList'));
  const rows = [
    ['مدت فعالیت', ago(hl.uptime_seconds || 0)],
    ['آخرین دریافت', hl.last_poll_ok ? ago(Date.now() / 1000 - hl.last_poll_ok) + ' پیش' : '—'],
    ['پاسخ‌های در حافظه', nf.format(hl.cache_entries || 0)],
  ];
  for (const [a, b] of rows) dl.append(h('dt', { text: a }), h('dd', { text: b }));

  const tech = clear($('#technicalStats'));
  // زیر میله‌ها: نرخ «ربات پاسخ نداد» (فقط ارجاع‌هایی که خود ربات ایجاد کرده) و تعداد پاسخ‌های کارشناس جدا از فعالیت ربات
  bars.append(h('p', { class: 'meta', text: 'ربات پاسخ نداد: ' + nf.format(stats.bot_no_answer_pct || 0) + '٪ از پیام‌های کاربران · پاسخ‌های کارشناس (جدا از ربات): ' + nf.format(stats.staff_rows || 0) }));
  const technical = [
    ['میانگین توکن ورودی', nf.format(stats.avg_in || 0)],
    ['فراخوانی مدل', nf.format(stats.llm_calls || 0)],
    ['رفتن به کل مستندات', nf.format(stats.full_kb_pct || 0) + '٪'],
    ['پایگاه دانش', nf.format(k.chars || 0) + ' کاراکتر'],
    ['سرویس‌های دانش', nf.format(k.services || 0)],
    ['پاراگراف‌ها', nf.format(k.passages || 0)],
    ['پرسش‌های متداول', nf.format(st && st.faq_count || 0)],
    ['اعتبار مدل', '…'],
  ];
  for (const [label, value] of technical) tech.append(h('div', { class: 'technical-item', id: label === 'اعتبار مدل' ? 'creditStat' : null }, h('span', { text: label }), h('strong', { text: value })));
};

async function fillCredit() {
  const card = $('#creditStat');
  if (!card) return;
  const el = $('strong', card);
  const fail = (msg) => {
    el.textContent = '—';
    for (const old of card.querySelectorAll('small.hint')) old.remove();  // خطای قبلی جایگزین می‌شود، نه اضافه
    card.append(h('small', { class: 'hint', text: msg }));
  };
  for (const old of card.querySelectorAll('small.hint')) old.remove();
  try {
    const c = await api('GET', '/api/credit');
    const n = (v) => (v == null || v === '' || isNaN(Number(v)) ? null : Number(v));
    // باقیماندهٔ دلاری: ابتدا total_unit؛ اگر نبود، باقیماندهٔ تومان ÷ نرخ تبدیل
    let usd = n(c.total_unit);
    if (usd == null && n(c.remaining_irt) != null && n(c.exchange_rate)) usd = n(c.remaining_irt) / n(c.exchange_rate);
    if (usd == null) return fail('پاسخ AvalAI فیلد اعتبار نداشت.');
    el.textContent = nf.format(Math.floor(usd * 100) / 100);
  } catch (e) { fail(e && e.message ? e.message : 'دریافت اعتبار ممکن نشد.'); }
}
const _overview = loaders.overview;
loaders.overview = async () => { await _overview(); await fillCredit(); };
$('#statDays').addEventListener('change', () => guard(null, loaders.overview));

/* ---------- ری‌استارت ربات ---------- */
$('#restartBot').addEventListener('click', () => guard($('#restartBot'), async () => {
  if (!(await askConfirm('ربات ری‌استارت شود؟ ارتباط با ربات برای چند ثانیه قطع می‌شود و سپس پنل دوباره در دسترس خواهد بود.'))) return;
  $('#restartBot').title = 'در حال ری‌استارت…';
  await api('POST', '/api/restart', {});
  $('#health').className = 'pill warn';
  $('#health').textContent = '● در حال ری‌استارت';
  toast('ری‌استارت ربات آغاز شد.');
  setTimeout(() => location.reload(), 1800);
}));

$('#updateShortcut').addEventListener('click', () => guard($('#updateShortcut'), async () => {
  await showSection('overview');
  const card = $('#versionCard');
  if (card) card.hidden = false;
  const status = $('#updateStatus');
  status.textContent = 'در حال بررسی بروزرسانی…';
  const result = await api('GET', '/api/update/check');
  const message = result.supported
    ? (result.update_available ? 'نسخه ' + result.available_version + ' آماده دریافت است.' : 'نسخه برنامه به‌روز است.')
    : (result.message || 'بروزرسانی در دسترس نیست.');
  status.textContent = message;
  $('#updateInstall').hidden = !result.update_available;
  toast(message, result.supported || !result.message ? undefined : 'error');
  card?.scrollIntoView({ behavior: 'smooth', block: 'center' });
}));

$('#exitApp').addEventListener('click', () => guard($('#exitApp'), async () => {
  if (!(await askConfirm('برنامه و پنل بسته شود؟'))) return;
  try { await api('POST', '/api/exit', {}); } finally {
    document.title = 'برنامه بسته شد';
    try { window.open('', '_self'); } catch (_) {}
    window.close();
    setTimeout(() => { window.close(); location.replace('about:blank'); }, 250);
  }
}));

/* ---------- ارجاع‌ها: صندوق باز + آرشیو ---------- */
const tk = { tab: 'open', offset: 0, limit: 15, q: '', counts: { open: 0, answered: 0, dismissed: 0 }, suggestions: 0 };
const TAB_STATUS = { open: 'باز', answered: 'پاسخ‌داده‌شده', dismissed: 'بسته‌شده' };
const WHO = { user: 'کاربر', ai: 'تحلیل ربات', expert: 'کارشناس', note: 'یادداشت سیستم' };
const duration = (sec) => (sec < 60 ? 'کمتر از ۱ دقیقه' : ago(sec));

function renderTabs() {
  const defs = [['open', 'باز', tk.counts.open], ['answered', 'آرشیو پاسخ‌داده‌شده', tk.counts.answered], ['dismissed', 'بسته‌شده بدون پاسخ', tk.counts.dismissed], ['suggestions', 'پرسش‌های پیشنهادی', tk.suggestions]];
  const box = clear($('#ticketTabs'));
  for (const [id, label, n] of defs) {
    box.append(h('button', { type: 'button', role: 'tab', 'aria-selected': String(tk.tab === id), tabindex: tk.tab === id ? '0' : '-1', class: 'tab' + (tk.tab === id ? ' on' : ''), onclick: () => { tk.tab = id; tk.offset = 0; guard(null, loaders.referrals); } },
      label, ' ', h('span', { class: 'count ' + (id === 'open' && n ? 'hot' : 'soft'), text: nf.format(n) })));
  }
}

/* ناوبری کیبوردی تب‌ها (الگوی ARIA APG): فلش چپ/راست مطابق جهت راست‌به‌چپ، Home و End؛
   با roving tabindex فقط تب فعال در ترتیب تب (Tab) می‌آید و بقیه با کلیدهای جهت قابل دسترس‌اند. */
function tabKeyboardNav(tabsEl) {
  tabsEl.addEventListener('keydown', (e) => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return;
    const tabs = [...tabsEl.querySelectorAll('[role="tab"]')].filter((t) => !t.hidden);
    const i = tabs.indexOf(document.activeElement);
    if (i < 0) return;
    e.preventDefault();
    const next = e.key === 'Home' ? 0 : e.key === 'End' ? tabs.length - 1
      : e.key === 'ArrowLeft' ? (i + 1) % tabs.length : (i - 1 + tabs.length) % tabs.length;
    tabs[next].focus();
    tabs[next].click();  // فعال‌سازی خودکار تب مقصد
  });
}
tabKeyboardNav($('#ticketTabs'));
tabKeyboardNav($('#replyTabs'));

// گفتگوی یک ارجاع: پیام‌های کاربر، تحلیل ربات و پاسخ کارشناس
function ticketThread(t, hidden) {
  return h('div', { class: 'thread ticket-details', hidden }, t.thread.map((m) => h('div', { class: 'msg ' + m.who },
    h('small', { text: (WHO[m.who] || m.who) + (m.via ? ' (' + (m.via === 'panel' ? 'پنل' : 'چت بله') + ')' : '') + ' · ' + fmtTs(m.ts) }), h('div', { class: 'txt', text: m.text }))));
}

// فرم پاسخ کارشناس برای ارجاع باز؛ برای ارجاع بسته، دکمهٔ بازگرداندن
function ticketResponse(t) {
  if (t.status === 'open') {
    const reply = h('textarea', { rows: 3, 'aria-label': 'پاسخ برای ' + (t.user_name || 'کاربر'), placeholder: 'پاسخ کارشناس… (Ctrl+Enter برای ارسال؛ اگر فایل پیوست شود، این متن توضیح فایل می‌شود)' });
    const MAX_FILE = 15 * 1024 * 1024;
    const picker = h('input', { type: 'file', class: 'file-input', 'aria-label': 'پیوست فایل برای کاربر' });
    const fileInfo = h('span', { class: 'file-info', text: 'فایلی انتخاب نشده (حداکثر ' + nf.format(15) + ' مگابایت)' });
    const clearFile = h('button', { type: 'button', class: 'ghost small', text: 'حذف فایل', hidden: true, onclick: () => { picker.value = ''; picker.dispatchEvent(new Event('change')); } });
    picker.addEventListener('change', () => {
      const f = picker.files[0];
      fileInfo.textContent = f ? f.name + ' (' + nf.format(Math.max(1, Math.round(f.size / 1024))) + ' کیلوبایت)' : 'فایلی انتخاب نشده (حداکثر ' + nf.format(15) + ' مگابایت)';
      clearFile.hidden = !f;
    });
    const toBase64 = (file) => new Promise((resolve, reject) => {
      const r = new FileReader();
      r.onload = () => resolve(String(r.result).split(',')[1] || '');
      r.onerror = () => reject(new Error('خواندن فایل ممکن نشد.'));
      r.readAsDataURL(file);
    });
    const improve = h('button', { type: 'button', class: 'ghost', text: 'بهبود متن با مدل', onclick: () => guard(improve, async () => {
      if (!reply.value.trim()) throw new Error('ابتدا متن پیش‌نویس پاسخ را بنویسید.');
      const r = await api('POST', '/api/reply/improve', { text: reply.value, question: t.question || '' });
      reply.value = r.text; reply.focus();
      toast('متن بهبود یافت؛ قبل از ارسال بازبینی کنید.');
    }) });
    const send = h('button', { type: 'button', class: 'primary', text: 'ارسال پاسخ و بایگانی', onclick: () => guard(send, async () => {
      const file = picker.files[0];
      if (!file && !reply.value.trim()) throw new Error('متن پاسخ خالی است و فایلی هم انتخاب نشده است.');
      if (file) {
        if (file.size > MAX_FILE) throw new Error('حجم فایل بیش از ۱۵ مگابایت است.');
        await api('POST', '/api/tickets/' + t.id + '/reply-file', { filename: file.name, data: await toBase64(file), text: reply.value });
        toast('فایل برای کاربر ارسال و ارجاع بایگانی شد.');
      } else {
        await api('POST', '/api/tickets/' + t.id + '/reply', { text: reply.value });
        toast('پاسخ برای کاربر ارسال و ارجاع بایگانی شد.');
      }
      await loaders.referrals();
    }) });
    reply.addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); send.click(); } });
    const dismiss = h('button', { type: 'button', class: 'ghost', text: 'بستن بدون پاسخ', onclick: () => guard(dismiss, async () => {
      if (!(await askConfirm('این ارجاع بدون ارسال پاسخ به کاربر بسته و بایگانی شود؟', { danger: true, okText: 'بستن' }))) return;
      await api('POST', '/api/tickets/' + t.id + '/dismiss'); await loaders.referrals();
    }) });
    const responseBox = h('div', { class: 'ticket-response' }, h('label', { text: 'پاسخ کارشناس' }), reply, h('div', { class: 'file-row' }, picker, fileInfo, clearFile), h('div', { class: 'actions' }, improve, send, dismiss));
    return responseBox;
  } else {
    const reopen = h('button', { type: 'button', class: 'ghost small', text: 'بازگرداندن به صندوق باز', onclick: () => guard(reopen, async () => { await api('POST', '/api/tickets/' + t.id + '/reopen'); toast('ارجاع دوباره باز شد.'); await loaders.referrals(); }) });
    return h('div', { class: 'actions' }, reopen);
  }
}

function ticketCard(t, now) {
  const statusBadge = h('span', { class: 'badge ' + (t.status === 'open' ? 'warn' : t.status === 'answered' ? 'ok' : 'muted'), text: TAB_STATUS[t.status] || t.status });
  const timing = t.status === 'open'
    ? 'منتظر پاسخ: ' + duration(now - t.created)
    : (t.closed_at ? (t.status === 'answered' ? 'زمان پاسخ: ' : 'بسته‌شدن پس از: ') + duration(t.closed_at - t.created) : '');
  const via = t.closed_via ? ' · از ' + (t.closed_via === 'panel' ? 'پنل' : 'چت بله') : '';
  const firstUser = t.thread.find((m) => m.who === 'user') || t.thread[0];
  const preview = firstUser ? firstUser.text : 'بدون متن';
  const head = h('div', { class: 'ticket-head' },
    h('div', { class: 'ticket-title' }, h('strong', { text: '#' + nf.format(t.id) }), h('strong', { text: t.user_name || 'کاربر' }), statusBadge),
    h('div', { class: 'ticket-meta' }, t.username && h('span', { text: '@' + t.username }), h('span', { text: 'Chat ID: ' + t.chat_id }), timing && h('span', { text: timing + via }), h('span', { text: 'ایجاد: ' + fmtTs(t.created) }))
  );
  const previewBox = h('div', { class: 'ticket-preview', text: preview });
  const toggle = h('button', { type: 'button', class: 'ghost small ticket-toggle', text: 'مشاهده گفتگو' });
  const thread = ticketThread(t, true);
  toggle.addEventListener('click', () => { thread.hidden = !thread.hidden; toggle.textContent = thread.hidden ? 'مشاهده گفتگو' : 'بستن گفتگو'; });
  const card = h('article', { class: 'item ticket compact ' + t.status }, head, previewBox, h('div', { class: 'ticket-actions' }, toggle,
    h('button', { type: 'button', class: 'ghost small', text: 'سابقه کامل', onclick: () => openConversation(t.chat_id) })));
  card.append(thread, ticketResponse(t));
  return card;
}

// جزئیات یک ردیف ارجاع باز: گفتگوی کامل کنار فرم پاسخ
function referralDetail(t) {
  return h('div', { class: 'ref-detail' },
    h('section', { class: 'ref-col' },
      h('div', { class: 'ref-col-head' }, h('h3', { text: 'گفتگو' }), h('button', { type: 'button', class: 'ghost small', text: 'سابقه کامل', onclick: () => openConversation(t.chat_id) })),
      ticketThread(t, false)),
    h('section', { class: 'ref-col' }, ticketResponse(t)));
}

// عبارت‌های مشابهِ پیشنهادی هر پرسش یک بار از مدل گرفته می‌شود و در حافظهٔ صفحه نگه داشته می‌شود (بدون تکرار هزینه)
const aliasSuggestCache = new Map();
function suggestedAliasesFor(sg) {
  if (!aliasSuggestCache.has(sg.id)) {
    aliasSuggestCache.set(sg.id, api('POST', '/api/faqs/suggest-aliases', { question: sg.question, aliases: [] })
      .then((r) => (r.aliases || []).join('\n')).catch(() => ''));
  }
  return aliasSuggestCache.get(sg.id);
}
async function loadSuggestions() {
  const sugs = await api('GET', '/api/suggestions'); tk.suggestions = sugs.length; renderTabs();
  const sl = clear($('#suggestionList'));
  if (!sugs.length) sl.append(h('p', { class: 'empty', text: 'پرسش پیشنهادی در انتظار بازبینی نیست. بعد از هر پاسخ کارشناس، پرسش و پاسخ اینجا برای افزودن به پرسش‌های متداول می‌آید.' }));
  for (const sg of sugs) {
    const q = h('input', { type: 'text', value: sg.question, 'aria-label': 'پرسش' }), a = h('textarea', { rows: 3, value: sg.answer, 'aria-label': 'پاسخ' }), al = h('textarea', { rows: 2, placeholder: 'عبارت‌های مشابه (هر خط یکی، اختیاری؛ پیشنهاد مدل پیش‌پر می‌شود)', 'aria-label': 'عبارت‌های مشابه' });
    // پیشنهاد عبارت‌های مشابه فقط وقتی کارشناس این فیلد را باز می‌کند از مدل گرفته می‌شود (نه برای همهٔ ردیف‌ها هنگام باز شدن برگه)
    al.addEventListener('focus', () => { if (!al.value) suggestedAliasesFor(sg).then((txt) => { if (!al.value && txt) { al.value = txt; markClean(); } }); }, { once: true });
    const sameCount = sg.group_count || 1;
    const groupNote = sg.ready
      ? h('span', { class: 'count hot', text: 'آماده بازبینی · ' + nf.format(sameCount) + ' پرسش مشابه' })
      : (sameCount > 1 ? h('span', { class: 'count soft', text: nf.format(sameCount) + ' پرسش مشابه در صف' }) : null);
    const accept = h('button', { type: 'button', class: 'primary', text: 'افزودن به پرسش‌های متداول', onclick: () => guard(accept, async () => {
      await api('POST', '/api/suggestions/' + sg.id + '/accept', { question: q.value, answer: a.value, aliases: al.value.split('\n') }); toast('به پرسش‌های متداول اضافه شد.'); await loaders.referrals();
    }) });
    const reject = h('button', { type: 'button', class: 'ghost', text: 'رد', onclick: () => guard(reject, async () => { await api('POST', '/api/suggestions/' + sg.id + '/reject'); await loaders.referrals(); }) });
    sl.append(h('div', { class: 'item' }, h('div', { class: 'meta', text: 'ثبت‌شده: ' + fmtTs(sg.ts) }, groupNote), q, a, al, h('div', { class: 'actions' }, accept, reject)));
  }
}

// ارجاع‌های باز به‌صورت ردیف (مثل لاگ): شماره، کاربر، پیام‌های او و مدت انتظار؛ با کلیک، جزئیات و پاسخ باز می‌شود
function openReferralTable(items, now) {
  const rows = [];
  items.forEach((t, i) => {
    const users = t.thread.filter((m) => m.who === 'user');
    const detail = h('tr', { hidden: true, class: 'detail' }, h('td', { colspan: 4 }, referralDetail(t)));
    const toggle = () => { detail.hidden = !detail.hidden; row.setAttribute('aria-expanded', String(!detail.hidden)); };
    const row = h('tr', { class: 'row ref-row', tabindex: 0, 'aria-expanded': 'false', 'data-tid': String(t.id),
      onclick: (e) => { if (!/^(BUTTON|TEXTAREA|INPUT|SELECT|LABEL|A)$/.test(e.target.tagName)) toggle(); },
      onkeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggle(); } } },
      h('td', { class: 'num', text: nf.format(tk.offset + i + 1) }),
      h('td', {}, h('strong', { class: 'ref-name', text: t.user_name || 'کاربر' }),
        h('div', { class: 'meta ref-id', dir: 'ltr', text: t.username ? '@' + t.username : String(t.chat_id) })),
      h('td', {}, h('div', { class: 'ticket-preview ref-msgs', text: users.map((m) => m.text).join(' · ') || '—' }),
        h('div', { class: 'meta', text: nf.format(users.length) + ' پیام' })),
      h('td', {}, h('div', { class: 'ref-wait' },
        h('span', { class: 'badge warn', text: 'منتظر ' + duration(now - t.created) }),
        h('span', { class: 'meta', text: fmtTs(t.created) }))));
    rows.push(row, detail);
  });
  const head = h('thead', {}, h('tr', {}, [['#', 'num'], ['کاربر', ''], ['پیام‌های کاربر', ''], ['انتظار', '']].map(([text, cls]) => h('th', { scope: 'col', class: cls || null, text }))));
  return h('div', { class: 'table-wrap' }, h('table', { class: 'plain referrals' }, head, h('tbody', {}, rows)));
}

loaders.referrals = async () => {
  const isSug = tk.tab === 'suggestions';
  $('#ticketTools').hidden = isSug; $('#ticketList').hidden = isSug; $('#ticketPager').hidden = isSug; $('#suggestionBox').hidden = !isSug;
  $('#ticketHint').textContent = isSug ? 'بعد از بازبینی، هر مورد را به پرسش‌های متداول اضافه کنید تا دفعهٔ بعد بدون مدل پاسخ داده شود.'
    : tk.tab === 'open' ? 'هر ردیف یک ارجاع (یک کاربر) است و پیام‌های او کنار هم دیده می‌شوند. برای دیدن گفتگو و پاسخ دادن، ردیف را باز کنید؛ پاسخ شما مستقیم به کاربر می‌رسد و ارجاع بایگانی می‌شود.'
    : 'آرشیو ارجاع‌ها؛ جدیدترین بالاتر. می‌توانید در متن پرسش، پاسخ، نام یا Chat ID جست‌وجو و خروجی CSV بگیرید.';
  if (isSug) { await Promise.all([loadSuggestions(), refreshHealth()]); return; }
  const qs = new URLSearchParams({ status: tk.tab, q: tk.q, limit: tk.limit, offset: tk.offset });
  clear($('#ticketList')).append(h('p', { class: 'empty', text: 'در حال بارگذاری…' }));
  let d;
  try { d = (await Promise.all([api('GET', '/api/tickets?' + qs), refreshHealth()]))[0]; }
  catch (err) { clear($('#ticketList')).append(h('p', { class: 'empty error', text: 'بارگذاری ارجاع‌ها ناموفق بود؛ دوباره تلاش کنید.' })); throw err; }
  tk.counts = d.counts; renderTabs(); api('GET', '/api/suggestions').then((x) => { tk.suggestions = x.length; renderTabs(); }).catch(() => {});
  const list = clear($('#ticketList'));
  if (!d.items.length) list.append(h('p', { class: 'empty', text: tk.q ? 'موردی با این جست‌وجو پیدا نشد.' : tk.tab === 'open' ? '✔ ارجاع بازی وجود ندارد.' : 'هنوز موردی در این بخش نیست.' }));
  else if (tk.tab === 'open') list.append(openReferralTable(d.items, d.now));
  else for (const t of d.items) list.append(ticketCard(t, d.now));
  const from = d.total ? d.offset + 1 : 0, to = Math.min(d.total, d.offset + d.items.length);
  $('#ticketPage').textContent = nf.format(from) + ' تا ' + nf.format(to) + ' از ' + nf.format(d.total);
  $('#ticketPrev').disabled = d.offset <= 0; $('#ticketNext').disabled = d.offset + d.limit >= d.total;
  $('#ticketExport').hidden = tk.tab === 'open';
};
$('#ticketSearchForm').addEventListener('submit', (e) => { e.preventDefault(); tk.q = $('#ticketQ').value; tk.offset = 0; guard(null, loaders.referrals); });
$('#ticketPrev').addEventListener('click', () => { tk.offset = Math.max(0, tk.offset - tk.limit); guard(null, loaders.referrals); });
$('#ticketNext').addEventListener('click', () => { tk.offset += tk.limit; guard(null, loaders.referrals); });
$('#ticketExport').addEventListener('click', () => guard($('#ticketExport'), async () => {
  const res = await api('GET', '/api/tickets.csv?' + new URLSearchParams({ status: tk.tab, q: tk.q })), blob = await res.blob();
  const a = h('a', { href: URL.createObjectURL(blob), download: 'tickets.csv' }); document.body.append(a); a.click(); a.remove();
}));

/* ---------- آزمایش پیام ---------- */
// گزینه‌های پرسش متداول برای «اصلاح مسیر → پاسخ از FAQ» (هر بار از سرور؛ پرسش‌های تازه هم دیده می‌شوند)
// هر دو منبع پرسش متداول: پنل («p:<id>») و پایگاه دانش («k:<پرسش>»)؛ پایگاه دانش بیشتر پرسش‌ها را دارد
async function loadFaqOptions(sel, selected) {
  const panel = await api('GET', '/api/faqs').catch(() => []);
  const kb = await api('GET', '/api/faqs/kb').catch(() => []);
  sel.replaceChildren(h('option', { value: '', text: 'انتخاب پرسش متداول…' }));
  for (const f of panel) sel.append(h('option', { value: 'p:' + f.id, text: '#' + f.id + ' · ' + String(f.question).slice(0, 90) }));
  for (const f of kb) sel.append(h('option', { value: 'k:' + f.question, text: 'پایگاه دانش · ' + String(f.question).slice(0, 90) }));
  if (selected) sel.value = selected;
}
$('#testBtn').addEventListener('click', () => guard($('#testBtn'), async () => {
  const r = await api('POST', '/api/dryrun', { text: $('#testText').value, chat_active: $('#testActive').checked });
  const out = clear($('#testResult'));
  const routeCard = h('div', { class: 'card tester-flow-card' }, h('div', { class: 'section-head' },
    h('div', {}, h('h2', { text: 'مسیر پردازش پیام' }), h('p', { class: 'hint', text: 'نتیجهٔ هر مرحله بدون مصرف سهمیه مدل نمایش داده می‌شود.' })),
    h('span', { class: 'badge ' + statusClass(r.route, r.code), text: r.category || r.route || 'نتیجه' })));
  // پیام بدون FAQ و بدون پاسخ قطعی (مدل یا حافظه): می‌توان همان پیام را به‌عنوان پرسش متداول جدید آماده کرد
  const makeFaqBtn = (r.code === 'model.answer' || r.code === 'cache.hit') ? h('button', { type: 'button', class: 'primary small', text: 'ساخت پرسش متداول از این پیام',
    onclick: (e) => guard(e.currentTarget, async () => {
      const q = $('#testText').value.trim();
      if (!q) throw new Error('متن پیام خالی است.');
      await showSection('faqs');
      faqReset();
      $('#faqQ').value = q.slice(0, 500);

      $('#faqA').value = r.code === 'cache.hit' ? (r.answer || '') : '';
      toast(r.code === 'cache.hit' ? 'پاسخ پیشنهادی از حافظه در فرم قرار گرفت؛ قبل از ذخیره بازبینی کنید.' : 'پرسش در فرم قرار گرفت؛ پاسخ را خودتان بنویسید.');
      $('#faqA').focus();
    }) }) : null;
  const hit = r.steps.find((st) => st.hit);
  const sendNote = r.retrieval && r.retrieval.est_tokens ? ' · مستندات به مدل: حدود ' + nf.format(r.retrieval.est_tokens) + ' توکن ورودی' : '';
  const summaryNode = h('div', { class: 'test-summary' },
    h('p', {}, h('strong', { text: 'دسته: ' }), h('span', { text: r.category || 'دستور یا سیستم' }), h('span', { class: 'hint', text: sendNote })),
    hit ? h('p', {}, h('strong', { text: 'تصمیم در مرحلهٔ: ' }), h('span', { text: hit.name })) : h('p', { class: 'hint', text: 'هیچ مرحلهٔ پیش از مدل پاسخ نداد؛ پیام به مدل فرستاده شد.' }),
    hit && hit.detail ? h('p', { class: 'hint', text: hit.detail }) : null);
  routeCard.append(summaryNode);
  if (r.code) routeCard.append(h('div', { class: 'actions' }, makeFaqBtn, h('button', { type: 'button', class: 'ghost small', text: 'افزودن به ارزیابی با همین نتیجه',
    onclick: (e) => guard(e.currentTarget, async () => {
      // مسیر «پاسخ از مدل» ممکن است درست نباشد؛ پیش از ثبت به‌عنوان مسیر درست، تأیید گرفته می‌شود
      if (r.code === 'model.answer' && !(await askConfirm('این مسیر «پاسخ از مدل» است و ممکن است درست نباشد. با تأیید، همین مسیر به‌عنوان مسیر درست ثبت می‌شود. ادامه می‌دهید؟'))) return;
      await api('POST', '/api/eval/cases', { q: $('#testText').value, routes: [r.code] }); toast('به موردهای ارزیابی اضافه شد.');
    }) })));
  const flow = h('div', { class: 'test-flow' });
  for (const [i, st] of r.steps.entries()) {
    const node = h('div', { class: 'flow-node ' + (st.hit ? 'hit' : 'skip') },
      h('div', { class: 'flow-mark', text: st.hit ? '✓' : '·' }),
      h('div', { class: 'flow-content' }, h('strong', { text: st.name }), st.detail && h('span', { text: st.detail })));
    flow.append(node);
    if (i < r.steps.length - 1) flow.append(h('div', { class: 'flow-line' }));
  }
  routeCard.append(h('details', { class: 'test-details' }, h('summary', { text: 'جزئیات مراحل (' + r.steps.length + ' مرحله)' }), flow));
  if (r.route_fix) routeCard.append(h('div', { class: 'route-fix-note' },
    h('span', { text: r.route_fix_kind === 'faq'
      ? 'اصلاح دستی فعال است: این پیام همیشه با پرسش متداول «' + (r.route_fix_faq ? r.route_fix_faq.question.slice(0, 80) : '—') + '» پاسخ داده می‌شود.'
      : 'اصلاح دستی فعال است: این پیام همیشه با مدل و مستندات پاسخ داده می‌شود.' }),
    h('button', { type: 'button', class: 'ghost small', text: 'حذف اصلاح مسیر', onclick: (e) => guard(e.currentTarget, async () => {
      await api('POST', '/api/route-fixes/remove', { text: $('#testText').value });
      toast('اصلاح مسیر حذف شد؛ مسیر قبلی دوباره اعمال می‌شود.');
      $('#testBtn').click();
    }) })));
  const catSelect = h('select', { class: 'correct-select' });
  for (const c of (r.categories || [])) { const o = h('option', { value: c, text: c }); o.selected = c === r.category; catSelect.append(o); }
  const faqSel = h('select', { class: 'correct-select faq-pick', 'aria-label': 'پرسش متداول پاسخ‌دهنده', hidden: true });
  loadFaqOptions(faqSel, r.route_fix_faq ? (r.route_fix_faq.id ? 'p:' + r.route_fix_faq.id : 'k:' + r.route_fix_faq.question) : null);
  const shortcutBox = h('div', { class: 'actions' });
  const renderShortcut = () => {
    faqSel.hidden = catSelect.value !== 'پاسخ از FAQ';
    shortcutBox.replaceChildren();
    if (catSelect.value === 'پاسخ از FAQ') shortcutBox.append(h('button', { type: 'button', class: 'ghost small', text: 'ساخت پرسش متداول از این پیام',
      onclick: async () => {
        const q = $('#testText').value.trim();
        if (!q) return;
        await showSection('faqs'); faqReset();
        $('#faqQ').value = q.slice(0, 500); $('#faqA').focus();
      } }));
    if (catSelect.value === 'بی‌ربط') shortcutBox.append(h('button', { type: 'button', class: 'ghost small', text: 'افزودن به پایگاه بی‌ربط',
      onclick: async () => {
        const q = $('#testText').value.trim();
        if (!q) return;
        await showSection('irrelevant'); irrReset();
        $('#irrPhrase').value = q.slice(0, 80); $('#irrPhrase').focus();
      } }));
  };
  catSelect.addEventListener('change', renderShortcut);
  renderShortcut();
  routeCard.append(h('div', { class: 'correct-box' },
    h('strong', { text: 'اصلاح مسیر' }),
    h('p', { class: 'hint', text: 'اگر این پیام باید از مسیر دیگری پاسخ بگیرد، دستهٔ درست را انتخاب کنید. «پاسخ از FAQ» یعنی همان پاسخ پرسش متداولِ انتخابی داده شود. «پاسخ از مدل» یعنی این پیام از این به بعد همیشه با مدل و مستندات پاسخ داده شود (پاسخ آماده، FAQ مستقیم و حافظه کنار گذاشته می‌شوند). سایر دسته‌ها فقط به موردهای ارزیابی می‌روند.' }),
    h('div', { class: 'actions' }, catSelect, faqSel, h('button', { type: 'button', class: 'primary small', text: 'ثبت مسیر درست',
      onclick: (e) => guard(e.currentTarget, async () => {
        const payload = { text: $('#testText').value, category: catSelect.value };
        if (catSelect.value === 'پاسخ از FAQ') {
          if (!faqSel.value) throw new Error('یک پرسش متداول انتخاب کنید.');
          if (faqSel.value.startsWith('k:')) payload.faq_question = faqSel.value.slice(2);
          else payload.faq_id = Number(faqSel.value.slice(2));
        }
        const saved = await api('POST', '/api/dryrun/correct', payload);
        toast(saved.route_fix_kind === 'model' ? 'این پیام از این به بعد همیشه به مدل می‌رود.'
          : saved.route_fix_kind === 'faq' ? 'این پیام از این به بعد با همان پرسش متداول پاسخ داده می‌شود.'
          : 'مسیر درست «' + catSelect.value + '» به موردهای ارزیابی اضافه شد.');
        $('#testBtn').click();
      }) })),
    shortcutBox));
  if (r.if_active) routeCard.append(h('p', { class: 'hint', text: 'در گفتگوی فعال (پیام‌های پیاپی) همین پیام به «' + r.if_active + '» می‌رسد؛ برای دیدن آن، گزینهٔ «گفتگوی فعال» را روشن کنید.' }));
  routeCard.append(renderCorrectionForm(r));
  out.append(routeCard);
  if (r.answer) {
    out.append(h('div', { class: 'card' }, h('div', { class: 'section-head' }, h('div', {}, h('h2', { text: 'پاسخی که ربات می‌دهد' }), h('p', { class: 'hint', text: 'این متن بدون صدا زدن مدل و بدون مصرف سهمیه مشخص می‌شود.' }))),
      h('p', { class: 'test-answer', text: r.answer })));
  } else if (r.code === 'model.answer') {
    const aliasBtn = r.faq_match ? h('button', { type: 'button', class: 'primary small', text: 'افزودن این پیام به عبارت‌های مشابهِ «' + r.faq_match.question + '»',
      onclick: (e) => guard(e.currentTarget, async () => {
        const q = $('#testText').value.trim();
        if (!q) throw new Error('متن پیام خالی است.');
        if (q.length > 200) throw new Error('متن پیام بیشتر از ۲۰۰ کاراکتر است و به‌عنوان عبارت مشابه ذخیره نمی‌شود.');
        const kbSource = r.faq_match.source === 'kb';
        const item = kbSource ? (await api('GET', '/api/faqs/kb')).find((x) => x.question === r.faq_match.question) : (await api('GET', '/api/faqs')).find((x) => x.id === r.faq_match.id);
        if (!item) throw new Error('این پرسش متداول دیگر وجود ندارد؛ آزمایش را دوباره اجرا کنید.');
        const aliases = item.aliases || [];
        if (aliases.includes(q)) { toast('این عبارت قبلاً در عبارت‌های مشابه همین پرسش ثبت شده است.'); return; }
        if (aliases.length >= 20) throw new Error('سقف ۲۰ عبارت مشابه برای این پرسش پر است؛ یکی را حذف کنید.');
        if (kbSource) await api('PUT', '/api/faqs/kb', { original_question: item.question, original_answer: item.answer, question: item.question, answer: item.answer, aliases: [...aliases, q] });
        else await api('PUT', '/api/faqs/' + item.id, { question: item.question, answer: item.answer, aliases: [...aliases, q] });
        toast('به عبارت‌های مشابه پرسش متداول اضافه شد؛ آزمایش دوباره اجرا می‌شود.');
        $('#testBtn').click();
      }) }) : null;
    out.append(h('div', { class: 'card' }, h('div', { class: 'section-head' }, h('div', {}, h('h2', { text: 'پاسخ از مدل' }), h('p', { class: 'hint', text: 'این پیام به مدل فرستاده می‌شود. متن پاسخ نهایی فقط در ارسال واقعی ساخته می‌شود و این پیش‌نمایش مدل را صدا نمی‌زند.' }))),
      r.faq_context ? h('p', { class: 'hint', text: 'نزدیک‌ترین پرسش متداول (فقط به‌عنوان متن کمکی به مدل داده می‌شود و پاسخ مستقیم آن ارسال نمی‌شود): ' + r.faq_context }) : null,
      r.faq_match ? h('p', { class: 'hint', text: 'اگر این پیام باید پاسخ مستقیم همین پرسش متداول را بگیرد، عبارت آن را به پرسش متداول اضافه کنید. دفعه‌ی بعد تطابق قوی‌تر می‌شود و بدون مدل پاسخ داده می‌شود.' }) : null,
      aliasBtn ? h('div', { class: 'actions' }, aliasBtn) : null));
  }
  if (r.retrieval && r.retrieval.ranked) {
    const t = r.retrieval;
    const ranked = t.ranked;
    const legend = '✓ یعنی این بخش همراه پیام به مدل فرستاده می‌شود؛ ○ یعنی فرستاده نمی‌شود. ' + (t.cutoff_percent ? 'بخش‌هایی با امتیاز کمتر از ' + nf.format(t.cutoff_percent) + '٪ امتیاز بالاترین بخش کنار گذاشته می‌شوند. ' : '') + 'پرسش متداول اینجا فقط به‌عنوان متن کمکی برای مدل است و پاسخ مستقیم آن از این فهرست ارسال نمی‌شود.';
    const retrievalCard = h('div', { class: 'card' }, h('div', { class: 'section-head' },
      h('div', {}, h('h2', { text: 'منابعی که به مدل فرستاده می‌شوند' }), h('p', { class: 'hint', text: t.note || 'بخش‌های مرتبط با پیام' })),
      h('button', { type: 'button', class: 'ghost small', text: 'نمایش جزئیات فنی', onclick: (e) => { const panel = $('#retrievalTechnical'); panel.hidden = !panel.hidden; e.currentTarget.textContent = panel.hidden ? 'نمایش جزئیات فنی' : 'بستن جزئیات فنی'; } })),
      h('p', { class: 'hint', text: legend }), h('div', { class: 'retrieval-list' }));
    const list = $('.retrieval-list', retrievalCard);
    for (const item of ranked) {
      list.append(h('div', { class: 'retrieval-item ' + (item.picked ? 'picked' : '') },
        h('span', { class: 'retrieval-check', text: item.picked ? '✓' : '○' }),
        h('div', {}, h('strong', { text: item.title }), h('small', { text: 'ارتباط: ' + nf.format(item.score) + ' · حجم: ' + nf.format(item.chars) })),
        item.picked && h('span', { class: 'badge ok', text: 'ارسال شد' })));
    }
    const tb = h('tbody');
    for (const p of ranked) tb.append(h('tr', {}, h('td', { text: p.picked ? '✔' : '' }), h('td', { text: p.title }), h('td', { text: nf.format(p.score) }), h('td', { text: nf.format(p.chars) })));
    const technical = h('div', { id: 'retrievalTechnical', class: 'retrieval-technical', hidden: true },
      h('p', { class: 'hint', text: 'پرامپت: ' + nf.format(t.prompt_chars) + ' کاراکتر (حدود ' + nf.format(t.est_tokens) + ' توکن)' + (t.faq_context ? ' · با کمک نزدیک‌ترین پرسش متداول' : '') }),
      h('div', { class: 'table-wrap' }, h('table', {}, h('caption', { class: 'sr', text: 'بخش‌های مستندات و امتیاز بازیابی برای این پیام' }), h('thead', {}, h('tr', {}, h('th', { text: 'ارسال' }), h('th', { text: 'بخش' }), h('th', { text: 'امتیاز' }), h('th', { text: 'حجم' }))), tb)));
    retrievalCard.append(technical); out.append(retrievalCard);
  }
}));

/* ---------- سقف پیام‌ها ---------- */
const UNITS = [['ثانیه', 1], ['دقیقه', 60], ['ساعت', 3600], ['روز', 86400], ['ماه (۳۰ روز)', 2592000]];
const bestUnit = (sec) => { for (let i = UNITS.length - 1; i >= 0; i--) if (sec % UNITS[i][1] === 0) return [sec / UNITS[i][1], UNITS[i][1]]; return [sec, 1]; };
function collectLimits() {
  return [...document.querySelectorAll('#limitRows .limit-row')].map((row) => ({
    seconds: Math.round(Number(row.querySelector('.lv').value) * Number(row.querySelector('.lu').value)), count: Math.round(Number(row.querySelector('.lc').value)),
  }));
}
function renderLimitPreview() {
  const ul = clear($('#limitPreview'));
  const rows = collectLimits();
  if (!rows.length) { ul.append(h('li', { text: 'بدون محدودیت تعداد پیام.' })); return; }
  for (const row of document.querySelectorAll('#limitRows .limit-row')) {
    const unit = UNITS.find((u) => u[1] === Number(row.querySelector('.lu').value));
    ul.append(h('li', { text: 'حداکثر ' + nf.format(row.querySelector('.lc').value || 0) + ' پیام در هر ' + (row.querySelector('.lv').value > 1 ? nf.format(row.querySelector('.lv').value) + ' ' : '') + unit[0] }));
  }
}
function addLimitRow(seconds, count) {
  const [val, unit] = bestUnit(seconds);
  const idx = document.querySelectorAll('#limitRows .limit-row').length + 1;
  const row = h('div', { class: 'limit-row' },
    h('span', { text: 'حداکثر' }), h('input', { class: 'lc', type: 'number', min: 1, step: 1, value: count, 'aria-label': 'تعداد پیام در بازهٔ ' + idx, oninput: renderLimitPreview }),
    h('span', { text: 'پیام در هر' }), h('input', { class: 'lv', type: 'number', min: 1, step: 1, value: val, 'aria-label': 'مقدار بازهٔ ' + idx, oninput: renderLimitPreview }),
    h('select', { class: 'lu', 'aria-label': 'واحد بازهٔ ' + idx, onchange: renderLimitPreview }, UNITS.map((u) => h('option', { value: u[1], text: u[0], selected: u[1] === unit }))),
    h('button', { type: 'button', class: 'ghost small danger', text: 'حذف', onclick: () => { row.remove(); renderLimitPreview(); } }));
  $('#limitRows').append(row);
}
loaders.limits = async () => {
  const st = await api('GET', '/api/state');
  clear($('#limitRows')); st.rate_limits.forEach((l) => addLimitRow(l.seconds, l.count));
  $('#maxLen').value = st.max_user_message_length; renderLimitPreview();
};
$('#addLimit').addEventListener('click', () => { addLimitRow(3600, 10); renderLimitPreview(); });
$('#saveLimits').addEventListener('click', () => guard($('#saveLimits'), async () => {
  await api('PUT', '/api/settings', { rate_limits: collectLimits(), max_user_message_length: Number($('#maxLen').value) });
  toast('تنظیمات ذخیره و اعمال شد.'); await loaders.limits();
}));

/* ---------- اطلاعیه‌ها ---------- */
const HOURS = [['1', '۱ ساعت'], ['6', '۶ ساعت'], ['24', '۱ روز'], ['72', '۳ روز'], ['168', '۷ روز'], ['perm', 'بدون انقضا']];
let annEditing = null;
// «فقط اطلاعیه» فقط برای اطلاعیه‌های عمومی است؛ با کلیدواژه، اطلاعیه همیشه فقط برای پیام‌های مرتبط می‌آید
function annSyncExclusive() {
  const targeted = $('#annKeys').value.trim() !== '';
  $('#annExclusive').disabled = targeted;
  if (targeted) $('#annExclusive').checked = false;
}
$('#annKeys').addEventListener('input', annSyncExclusive);
function annReset() {
  annEditing = null; $('#annText').value = ''; $('#annKeys').value = ''; $('#annExclusive').checked = false; annSyncExclusive(); $('#annFormTitle').textContent = 'اطلاعیهٔ جدید'; $('#annCancel').hidden = true; $('#annSave').textContent = 'ثبت اطلاعیه';
  const sel = clear($('#annHours')); HOURS.forEach(([v, t]) => sel.append(h('option', { value: v, text: t, selected: v === '24' })));
}
loaders.announcements = async () => {
  if (!annEditing) annReset();
  const items = await api('GET', '/api/announcements'), list = clear($('#annList'));
  if (!items.length) list.append(h('p', { class: 'empty', text: 'اطلاعیهٔ فعالی وجود ندارد.' }));
  for (const a of items) list.append(h('div', { class: 'item' },
    h('div', { class: 'meta' }, h('span', { class: 'badge ' + (a.keywords.length ? 'info' : 'ok'), text: a.keywords.length ? 'هدفمند: ' + a.keywords.join('، ') : 'عمومی' }), a.exclusive ? h('span', { class: 'badge warn', text: 'فقط اطلاعیه' }) : null, h('span', { text: a.hours_left == null ? 'بدون انقضا' : 'باقی‌مانده: ' + ago(a.hours_left * 3600) })),
    h('pre', { text: a.text }),
    h('div', { class: 'actions' },
      h('button', { type: 'button', class: 'ghost small', text: 'ویرایش', onclick: () => {
        annEditing = a; $('#annText').value = a.text; $('#annKeys').value = a.keywords.join('، '); $('#annExclusive').checked = !!a.exclusive; annSyncExclusive(); $('#annFormTitle').textContent = 'ویرایش اطلاعیه'; $('#annCancel').hidden = false; $('#annSave').textContent = 'ذخیرهٔ تغییرات';
        const sel = $('#annHours'); sel.prepend(h('option', { value: 'keep', text: 'نگه‌داشتن مدت فعلی', selected: true })); $('#annText').focus();
      } }),
      h('button', { type: 'button', class: 'ghost small danger', text: 'حذف', onclick: () => guard(null, async () => { if (!(await askConfirm('این اطلاعیه حذف شود؟', { danger: true }))) return; await api('DELETE', '/api/announcements/' + a.id); await loaders.announcements(); }) }))));
};
$('#annCancel').addEventListener('click', () => { annReset(); });
$('#annSave').addEventListener('click', () => guard($('#annSave'), async () => {
  const v = $('#annHours').value;
  const hours = v === 'perm' ? null : v === 'keep' ? annEditing.hours_left : Number(v);
  const body = { text: $('#annText').value, keywords: $('#annKeys').value.split(/[,،]/), hours, exclusive: $('#annExclusive').checked && !$('#annExclusive').disabled };
  if (annEditing) await api('PUT', '/api/announcements/' + annEditing.id, body); else await api('POST', '/api/announcements', body);
  toast('اطلاعیه ذخیره شد.'); annReset(); await loaders.announcements();
}));

/* ---------- پرسش‌های متداول ---------- */
// نشانِ «در حال کار» روی دکمه‌ی درخواست به مدل: متن دکمه عوض می‌شود و یک پیام فوری نشان داده می‌شود
async function withBusy(button, busyText, fn) {
  const original = button.textContent;
  button.textContent = busyText;
  button.setAttribute('aria-busy', 'true');
  toast('درخواست به مدل فرستاده شد؛ معمولاً چند ثانیه طول می‌کشد.');
  try { return await fn(); }
  finally { button.textContent = original; button.removeAttribute('aria-busy'); }
}
let faqKnown = [];  // متن پرسش‌های موجود؛ برای هشدار تکراری بودن
let faqEditing = null;  // { kind: 'kb', question, answer } برای پرسش پایگاه دانش | { kind: 'panel', id } برای پرسش ثبت‌شده در پنل
function faqReset() { faqEditing = null; $('#faqQ').value = ''; $('#faqA').value = ''; $('#faqAliases').value = ''; $('#faqAliasBox').hidden = false; $('#faqFormTitle').textContent = 'پرسش متداول جدید'; $('#faqCancel').hidden = true; }
function faqEdit(f, kind) {
  faqEditing = kind === 'kb' ? { kind, question: f.question, answer: f.answer } : { kind, id: f.id };
  $('#faqQ').value = f.question; $('#faqA').value = f.answer;
  $('#faqAliases').value = (f.aliases || []).join('\n');
  $('#faqAliasBox').hidden = false;  // عبارت‌های پرسش‌های پایگاه دانش هم از faq_aliases.txt خوانده و همین‌جا ذخیره می‌شوند  // عبارت‌های مشابهِ پرسش‌های پایگاه دانش از فایل faq_aliases.txt می‌آید
  $('#faqFormTitle').textContent = 'ویرایش پرسش'; $('#faqCancel').hidden = false;
  window.scrollTo({ top: 0, behavior: 'smooth' }); $('#faqQ').focus();
}
loaders.faqs = async () => {
  const box = clear($('#kbFaqList'));
  box.append(h('p', { class: 'empty', text: 'در حال بارگذاری…' }));
  let items, kbItems;
  try { [items, kbItems] = await Promise.all([api('GET', '/api/faqs'), api('GET', '/api/faqs/kb')]); }
  catch (err) { box.replaceChildren(h('p', { class: 'empty error', text: 'بارگذاری پرسش‌های متداول ناموفق بود؛ دوباره تلاش کنید.' })); throw err; }
  box.replaceChildren();
  faqKnown = [...items, ...kbItems].map((f) => f.question.trim());
  $('#kbFaqCount').textContent = nf.format(items.length + kbItems.length);
  if (!items.length && !kbItems.length) box.append(h('p', { class: 'empty', text: 'هنوز پرسشی ثبت نشده است. با فرم بالا اضافه کنید.' }));
  for (const f of kbItems) box.append(h('details', { class: 'item' },
    h('summary', {}, h('span', { text: f.question + ' ' }), h('span', { class: 'badge muted', title: 'تعداد استفاده از این پرسش', text: hitsText(f.hits) })), h('pre', { text: f.answer }),
    h('div', { class: 'actions' },
      h('button', { type: 'button', class: 'ghost small', text: 'ویرایش', onclick: () => faqEdit(f, 'kb') }),
      h('button', { type: 'button', class: 'ghost small danger', text: 'حذف', onclick: () => guard(null, async () => { if (!(await askConfirm('این پرسش از متن پایگاه دانش حذف شود؟', { danger: true }))) return; await api('POST', '/api/faqs/kb/delete', { question: f.question, answer: f.answer }); if (faqEditing && faqEditing.kind === 'kb' && faqEditing.question === f.question) faqReset(); await loaders.faqs(); }) }))));
  for (const f of items) box.append(h('details', { class: 'item' },
    h('summary', { text: f.question }), h('pre', { text: f.answer }),
    f.aliases.length ? h('div', { class: 'meta', text: 'عبارت‌های مشابه: ' + f.aliases.join(' | ') }) : null,
    h('div', { class: 'actions' },
      h('button', { type: 'button', class: 'ghost small', text: 'ویرایش', onclick: () => faqEdit(f, 'panel') }),
      h('button', { type: 'button', class: 'ghost small danger', text: 'حذف', onclick: () => guard(null, async () => { if (!(await askConfirm('این پرسش حذف شود؟', { danger: true }))) return; await api('DELETE', '/api/faqs/' + f.id); if (faqEditing && faqEditing.kind === 'panel' && faqEditing.id === f.id) faqReset(); await loaders.faqs(); }) }))));
  filterFaqList();
  await loadColloquial();
};
function filterFaqList() {
  const q = ($('#faqSearch').value || '').trim().toLowerCase();
  const items = [...document.querySelectorAll('#kbFaqList > details')];
  let shown = 0;
  for (const item of items) {
    const hit = !q || item.textContent.toLowerCase().includes(q);
    item.hidden = !hit; if (hit) shown++;
  }
  $('#faqSearchCount').textContent = q ? nf.format(shown) + ' مورد مطابق' : nf.format(items.length) + ' مورد';
}
// پرسش یک خط است؛ کلید Enter خط جدید نمی‌سازد (فیلد پرسش به ارتفاع فیلد پاسخ بزرگ شده است)
$('#faqQ').addEventListener('keydown', (e) => { if (e.key === 'Enter') e.preventDefault(); });
$('#faqSearch').addEventListener('input', filterFaqList);
/* ---------- سوالات نامرتبط ---------- */
let irrEditing = null, irrItems = [];
const irrKey = (t) => (t || '').replace(/\u200c/g, '').replace(/ي/g, 'ی').replace(/ك/g, 'ک').toLowerCase().replace(/\s+/g, ' ').trim();
function irrReset() { irrEditing = null; $('#irrPhrase').value = ''; $('#irrFormTitle').textContent = 'واژه یا جملهٔ بی‌ربط جدید'; $('#irrSave').textContent = 'افزودن'; $('#irrCancel').hidden = true; }
function irrRender() {
  const q = irrKey($('#irrQ').value), box = clear($('#irrList'));
  const shown = irrItems.filter((it) => !q || irrKey(it.phrase).includes(q));
  $('#irrCount').textContent = nf.format(irrItems.length);
  if (!shown.length) box.append(h('p', { class: 'empty', text: irrItems.length ? 'موردی با این جست‌وجو پیدا نشد.' : 'هنوز واژه‌ای ثبت نشده است. با فرم بالا اضافه کنید.' }));
  for (const it of shown) box.append(h('div', { class: 'item' },
    h('div', { class: 'meta' }, h('strong', { text: it.phrase }), it.default ? h('span', { class: 'badge muted', text: 'پیش‌فرض' }) : null),
    h('div', { class: 'actions' },
      h('button', { type: 'button', class: 'ghost small', text: 'ویرایش', onclick: () => { irrEditing = it.id; $('#irrPhrase').value = it.phrase; $('#irrFormTitle').textContent = 'ویرایش عبارت'; $('#irrSave').textContent = 'ذخیره'; $('#irrCancel').hidden = false; window.scrollTo({ top: 0, behavior: 'smooth' }); $('#irrPhrase').focus(); } }),
      h('button', { type: 'button', class: 'ghost small danger', text: 'حذف', onclick: () => guard(null, async () => { if (!(await askConfirm('این عبارت حذف شود؟', { danger: true }))) return; await api('DELETE', '/api/irrelevant/' + it.id); if (irrEditing === it.id) irrReset(); await loaders.irrelevant(); }) }))));
}
function irrReplyShow(r) {
  $('#irrReplyText').value = r.text;
  $('#irrReplyState').textContent = r.custom ? 'متن سفارشی در حال استفاده است.' : 'متن پیش‌فرض در حال استفاده است.';
}
/* ---------- ارزیابی خودکار ---------- */
let evalTimer = null;
const evalTime = (ts) => new Intl.DateTimeFormat('fa-IR', { dateStyle: 'short', timeStyle: 'medium' }).format(new Date(ts * 1000));
// ── اصلاح دسته‌ای مسیر: پرسش‌های انتخاب‌شده (با کادر) به یک دسته می‌روند ──
const bulkSel = new Set();
let bulkCategory = '';
const bulkFaq = h('select', { id: 'bulkFaq', 'aria-label': 'پرسش متداول مقصد' });
function refreshSelection() {
  for (const cb of document.querySelectorAll('#evalFailures .bulk-check')) cb.checked = bulkSel.has(cb.dataset.q);
  bulkRender();
}
function bulkRender() {
  const box = $('#evalBulk');
  clear(box);
  box.hidden = bulkSel.size === 0;
  if (!bulkSel.size) return;
  const cats = [...new Set(ROUTE_LIST.map((r) => r.category))];
  const catSel = h('select', { 'aria-label': 'دستهٔ درست', onchange: (e) => {
    bulkCategory = e.target.value;
    if (bulkCategory === 'پاسخ از FAQ') loadFaqOptions(bulkFaq, null);
    bulkRender();
  } }, h('option', { value: '', text: 'انتخاب دستهٔ درست…' }), ...cats.map((c) => h('option', { value: c, text: c })));
  catSel.value = bulkCategory;
  const isFaq = bulkCategory === 'پاسخ از FAQ';
  bulkFaq.hidden = !isFaq;
  const apply = h('button', { type: 'button', class: 'primary small', text: 'ثبت مسیر درست برای ' + nf.format(bulkSel.size) + ' پرسش', onclick: (e) => guard(e.currentTarget, async () => {
    if (!bulkCategory) throw new Error('ابتدا دستهٔ درست را انتخاب کنید.');
    const body = { texts: [...bulkSel], category: bulkCategory };
    if (isFaq) {
      if (!bulkFaq.value) throw new Error('برای «پاسخ از FAQ» یک پرسش متداول انتخاب کنید.');
      if (bulkFaq.value.startsWith('k:')) body.faq_question = bulkFaq.value.slice(2); else body.faq_id = Number(bulkFaq.value.slice(2));
    }
    if (!(await askConfirm('این ' + nf.format(bulkSel.size) + ' پرسش به «' + bulkCategory + '» فرستاده شوند؟ نتیجهٔ مورد انتظارشان عوض می‌شود' + (bulkCategory === 'پاسخ از مدل' || isFaq ? ' و رفتار ربات برای همین متن‌ها هم تغییر می‌کند.' : '.')))) return;
    const r = await api('POST', '/api/eval/bulk-correct', body);
    bulkSel.clear(); bulkCategory = '';
    toast(nf.format(r.count) + ' پرسش اصلاح شد؛ آزمون دوباره اجرا می‌شود.');
    await loaders.eval();
  }) });
  const clearBtn = h('button', { type: 'button', class: 'ghost small', text: 'پاک کردن انتخاب', onclick: () => { bulkSel.clear(); refreshSelection(); } });
  box.append(h('strong', { text: nf.format(bulkSel.size) + ' پرسش انتخاب شده' }), catSel, bulkFaq, apply, clearBtn);
}
// نام فارسی یک مسیر (کد فنی فقط در تولتیپ)
const routeLabel = (code) => { const r = ROUTE_LIST.find((x) => x.code === code); return r ? r.label : code; };
// وضعیت بازیابی معنایی در لحظهٔ اجرای آزمون: تا معلوم شود امبدینگ واقعاً به کار رفته یا نه
function embeddingLine(rep) {
  const e = rep.embedding;
  if (!e) return 'وضعیت امبدینگ در این اجرا ثبت نشده؛ آزمون را یک بار دیگر اجرا کنید.';
  if (!e.enabled) return 'بازیابی معنایی خاموش است؛ این آزمون فقط با BM25 انجام شد.';
  if (e.passages < e.total) return 'بازیابی معنایی روشن است، اما امبدینگ مستندات هنوز آماده نشده (' + nf.format(e.passages) + ' از ' + nf.format(e.total) + ' پاراگراف). لاگ را بررسی کنید.';
  if (!e.semantic) return 'بازیابی معنایی روشن است و امبدینگ مستندات آماده است، ولی در این آزمون امبدینگ هیچ بخش اضافه‌ای نیاورد.';
  return 'بازیابی معنایی فعال بود: در ' + nf.format(e.semantic) + ' پرسش از ' + nf.format(rep.ret_n) + ' پرسش مدل‌دار، امبدینگ بخش اضافه‌ای پیدا کرد (بخش‌های BM25 حذف نشدند).';
}
// باز کردن پرسش متداولِ نزدیک در حالت ویرایش، با عبارت پرسش ناموفق در فیلد عبارت‌های مشابه
async function openFaqForAlias(question, phrase) {
  await showSection('faqs');
  const [panel, kb] = await Promise.all([api('GET', '/api/faqs'), api('GET', '/api/faqs/kb')]);
  const panelItem = panel.find((x) => x.question === question);
  const kbItem = panelItem ? null : kb.find((x) => x.question === question);
  if (!panelItem && !kbItem) { toast('این پرسش متداول پیدا نشد؛ شاید متنش تغییر کرده است.', 'error'); return; }
  faqEdit(panelItem || kbItem, panelItem ? 'panel' : 'kb');
  const box = $('#faqAliases');
  const phrases = box.value.split('\n').map((x) => x.trim()).filter(Boolean);
  if (!phrases.includes(phrase)) phrases.push(phrase);
  box.value = phrases.join('\n');
  box.focus();
  toast('عبارت به فرم اضافه شد؛ برای ثبت، «ذخیره» را بزنید.');
}

// کارت یک پرسش ناموفق: دلیل روشن، مقایسهٔ مسیر ربات با مسیر انتظاری، و اقدام مناسب با نوع خطا
function failureCard(f) {
  const expected = (f.expected || []).map(routeLabel);
  const reasons = (f.reasons && f.reasons.length ? f.reasons : [f.why]).slice();
  if (f.route_bad && f.got) reasons[0] = 'ربات این پرسش را به «' + routeLabel(f.got) + '» فرستاد؛ انتظار می‌رفت به «' + expected.join('» یا «') + '» برود.';
  const isAlias = f.kind === 'alias' && !!f.faq;  // عبارت مشابه یک پرسش متداول: راه‌حل معمولاً افزودن عبارت به همان FAQ است
  const actions = [];
  if (f.faq) actions.push(h('button', { type: 'button', class: isAlias ? 'primary small' : 'ghost small',
    text: isAlias ? 'افزودن به پرسش متداول' : 'نمایش پرسش متداول',
    onclick: isAlias ? () => guard(null, () => openFaqForAlias(f.faq, f.q))
      : () => { showSection('faqs'); const box = $('#faqSearch'); box.value = f.faq; box.dispatchEvent(new Event('input')); } }));
  actions.push(h('button', { type: 'button', class: 'ghost small', text: 'بررسی در آزمایش پیام',
    onclick: () => { $('#testText').value = f.q; showSection('tester'); } }));
  if (f.route_bad && f.got) actions.push(h('button', { type: 'button', class: 'ghost small', title: 'فقط اگر پاسخ مدل برای این پرسش قابل قبول است',
    text: 'پذیرفتن مسیر ربات', onclick: () => guard(null, async () => {
      if (!(await askConfirm('از این به بعد این پرسش به «' + routeLabel(f.got) + '» فرستاده شود و ناموفق حساب نشود؟'))) return;
      await api('POST', '/api/eval/accepted', { q: f.q, routes: [f.got] });
      toast('مسیر پذیرفته شد؛ آزمون دوباره اجرا می‌شود.');
      await loaders.eval();
    }) }));
  const pick = h('input', { type: 'checkbox', class: 'bulk-check', 'data-q': f.q, 'aria-label': 'انتخاب برای اصلاح دسته‌ای', checked: bulkSel.has(f.q),
    onchange: (e) => { if (e.target.checked) bulkSel.add(f.q); else bulkSel.delete(f.q); bulkRender(); } });
  return h('div', { class: 'item eval-fail' },
    h('div', { class: 'eval-fail-head' }, h('label', { class: 'eval-select' }, pick, h('strong', { text: f.q })), h('span', { class: 'badge muted', text: KIND_FA[f.kind] || f.kind })),
    h('div', { class: 'eval-reason' }, ...reasons.map((r) => h('p', { text: r }))),
    isAlias ? h('p', { class: 'hint eval-tip', text: 'راه‌حل معمول: این عبارت را در «عبارت‌های مشابه» همین پرسش متداول اضافه کنید.' }) : null,
    h('div', { class: 'eval-compare' },
      h('span', { class: 'eval-label', text: 'ربات انتخاب کرد' }), h('span', { class: 'chip got', text: routeLabel(f.got), title: f.got }),
      h('span', { class: 'eval-label', text: 'انتظار می‌رفت' }),
      h('span', { class: 'eval-chips' }, (f.expected || []).map((c) => h('span', { class: 'chip expect', text: routeLabel(c), title: c })))),
    h('div', { class: 'eval-fail-actions' }, actions));
}
// مسیرهایی که مدیر پذیرفته؛ هر کدام را می‌توان به مسیر اصلی برگرداند
function renderAccepted(items) {
  const box = clear($('#evalAccepted'));
  $('#evalAcceptedCount').textContent = items.length ? nf.format(items.length) : '';
  if (!items.length) box.append(h('p', { class: 'empty', text: 'هنوز مسیری را نپذیرفته‌اید.' }));
  for (const d of items) box.append(h('div', { class: 'item eval-accepted' },
    h('strong', { text: d.q }),
    h('div', { class: 'meta', text: 'مسیر پذیرفته‌شده: ' + routeLabel(d.routes[0]) }),
    h('div', { class: 'actions' }, h('button', { type: 'button', class: 'ghost small danger', text: 'برگرداندن به مسیر اصلی', onclick: () => guard(null, async () => {
      if (!(await askConfirm('این پرسش دوباره به مسیر اصلی خودش برگردد؟'))) return;
      await api('DELETE', '/api/eval/accepted/' + d.id);
      await loaders.eval();
    }) }))));
}
function evalRender(st, routes) {
  const rep = st.report, running = st.running || st.pending;
  const state = $('#evalState');
  state.textContent = running ? 'در حال اجرا…' : !rep ? 'هنوز اجرا نشده' : st.stale ? 'نتیجهٔ قدیمی؛ به‌زودی دوباره اجرا می‌شود' : 'به‌روز';
  state.className = 'badge ' + (running ? 'info' : !rep || st.stale ? 'warn' : 'ok');
  $('#evalAuto').checked = st.autorun;
  $('#evalRun').disabled = running;
  const summary = clear($('#evalSummary')), cards = clear($('#evalCards')), table = clear($('#evalTable')), fails = clear($('#evalFailures'));
  const badge = $('#evalBadge');
  if (!rep) {
    $('#evalMeta').textContent = 'هنوز آزمونی ثبت نشده؛ اولین اجرا خودکار شروع شده است.';
    badge.hidden = true;
    summary.className = 'eval-summary';
    summary.append(h('p', { text: 'نتیجه‌ای برای نمایش نیست.' }));
  } else {
    const noRoute = rep.total - rep.route_ok, noDoc = rep.ret_n - rep.hit, bad = noRoute + noDoc;
    badge.hidden = !bad; badge.textContent = nf.format(bad);
    badge.title = 'پرسش‌های نیازمند بررسی';
    $('#evalMeta').textContent = 'آخرین اجرا: ' + evalTime(rep.at) + ' · ' + nf.format(rep.total) + ' پرسش آزمایشی در ' + nf.format(rep.duration_ms) + ' میلی‌ثانیه'
      + (rep.no_401_cases ? ' · اطلاعات دسترسی عمومی خالی است؛ پرسش‌های پاسخ خودکار 401 ساخته نشد.' : '');
    summary.className = 'eval-summary ' + (bad ? 'warn' : 'ok');
    summary.append(h('strong', { text: bad ? nf.format(bad) + ' پرسش نیاز به بررسی دارد' : 'همهٔ پرسش‌های آزمایشی درست‌اند' }));
    let line = nf.format(rep.route_ok) + ' از ' + nf.format(rep.total) + ' پرسش به مسیر درست رفته است.';
    if (rep.ret_n) line += ' از ' + nf.format(rep.ret_n) + ' پرسشی که به مدل رسیده، ' + nf.format(rep.hit) + ' مورد بخش مستندات مربوط را همراه داشته است.';
    summary.append(h('p', { text: line }));
    summary.append(h('p', { class: 'hint', text: embeddingLine(rep) }));
    if (bad) summary.append(h('p', { class: 'hint', text: 'پرسش‌های ناموفق را پایین صفحه ببینید. معمولاً با اصلاح یک پرسش متداول، عبارت مشابه یا بخش مستندات، مورد برطرف می‌شود.' }));
    for (const [label, value, note] of [
      ['به مسیر درست رفت', rep.total ? nf.format(rep.route_ok) + ' از ' + nf.format(rep.total) : '—', noRoute ? nf.format(noRoute) + ' پرسش ناموفق' : 'همه درست'],
      ['مستند مربوط همراه بود', rep.ret_n ? nf.format(rep.hit) + ' از ' + nf.format(rep.ret_n) : '—', 'فقط برای پرسش‌هایی که به مدل فرستاده شدند'],
      ['حجم متن ارسالی به مدل', nf.format(rep.avg_chars) + ' نویسه', rep.full_len ? 'حدود ' + Math.round(100 * rep.avg_chars / rep.full_len) + '٪ کل مستندات؛ هرچه کمتر، هزینه کمتر' : ''],
      ['به مدل فرستاده شد', nf.format(rep.model_cases) + ' از ' + nf.format(rep.total), 'بقیه از FAQ، قوانین یا حافظه جواب گرفتند'],
    ]) cards.append(h('div', { class: 'stat' }, h('span', { text: label }), h('strong', { text: value }), h('small', { text: note })));
    const pct = (a, b) => (b ? nf.format(a) + '/' + nf.format(b) : '—');
    table.append(h('table', {}, h('caption', { class: 'sr', text: 'نتیجهٔ آزمون به تفکیک نوع پرسش' }), h('thead', {}, h('tr', {}, ...['نوع پرسش', 'تعداد', 'به مسیر درست', 'جواب FAQ درست', 'مستند درست', 'حجم متن'].map((t) => h('th', { text: t })))),
      h('tbody', {}, rep.kinds.map((a) => h('tr', {}, h('td', { text: a.title }), h('td', { text: nf.format(a.n) }), h('td', { text: pct(a.route_ok, a.n) }),
        h('td', { text: pct(a.faq_ok, a.faq_n) }), h('td', { text: pct(a.hit, a.ret_n) }), h('td', { text: a.ret_n ? nf.format(a.avg_chars) : '—' }))))));
    $('#evalFailCount').textContent = nf.format(rep.failures.length) + (rep.failures_total > rep.failures.length ? '+' : '');
    if (!rep.failures.length) fails.append(h('p', { class: 'empty', text: '✔ همهٔ پرسش‌ها درست‌اند.' }));
    if (rep.groups) {
      // هر گروه یک علت: جداگانه با توضیح و راه‌حل؛ گروه‌های بزرگ بسته باشند تا صفحه شلوغ نشود
      const byGroup = {};
      for (const f of rep.failures) (byGroup[f.group || 'other_route'] = byGroup[f.group || 'other_route'] || []).push(f);
      for (const g of rep.groups) {
        const items = byGroup[g.key] || [];
        fails.append(h('details', { class: 'eval-group', open: items.length <= 4 ? true : null },
          h('summary', {}, h('strong', { text: g.title }), h('span', { class: 'count soft', text: nf.format(g.count) })),
          h('p', { class: 'hint', text: g.hint }),
          items.length > 1 ? h('div', { class: 'eval-group-tools' }, h('button', { type: 'button', class: 'ghost small', text: 'انتخاب همهٔ این گروه (' + nf.format(items.length) + ')',
            onclick: () => { const all = items.every((f) => bulkSel.has(f.q)); for (const f of items) (all ? bulkSel.delete(f.q) : bulkSel.add(f.q)); refreshSelection(); } })) : null,
          h('div', { class: 'stack' }, items.map((f) => failureCard(f)))));
      }
      if (rep.failures_total > rep.failures.length) fails.append(h('p', { class: 'hint', text: 'نمایش ' + nf.format(rep.failures.length) + ' پرسش از ' + nf.format(rep.failures_total) + '؛ بقیه پس از رفع همین علت‌ها دیده می‌شوند.' }));
    } else {
      for (const f of rep.failures) fails.append(failureCard(f));  // نتیجهٔ قدیمی بدون گروه (تا ساخت دوباره)
    }
  }
  renderAccepted(st.accepted || []);
  const sel = $('#evalRoutes');
  if (!sel.options.length) for (const r of routes) sel.append(h('option', { value: r.code, text: r.label, title: r.code }));
  const list = clear($('#evalCases'));
  $('#evalCasesCount').textContent = st.cases.length ? nf.format(st.cases.length) : '';
  const labelOf = (code) => { const r = ROUTE_LIST.find((x) => x.code === code); return r ? r.label : code; };
  const results = (rep && rep.case_results) || {};
  const statusOf = (c) => (String(c.id) in results ? (results[String(c.id)] ? 'ok' : 'bad') : 'none');
  const caseCard = (c) => {
    const status = statusOf(c);
    return h('div', { class: 'item eval-case' + (c.active ? '' : ' inactive') },
      h('div', { class: 'eval-case-head' }, h('strong', { text: c.q }),
        h('span', { class: 'eval-status-chips' },
          h('span', { class: 'badge ' + (status === 'ok' ? 'ok' : status === 'bad' ? 'warn' : 'muted'),
            text: status === 'ok' ? 'درست' : status === 'bad' ? 'ناموفق' : 'بررسی نشده' }),
          c.active ? null : h('span', { class: 'badge muted', text: 'غیرفعال' }))),
      h('div', { class: 'meta', text: 'باید به این مسیر برود: ' + c.routes.map(labelOf).join('، ') + (c.must ? ' · باید در متن مدل باشد: «' + c.must + '»' : '') }),
      h('div', { class: 'actions' },
        h('button', { type: 'button', class: 'ghost small', text: c.active ? 'غیرفعال کردن' : 'فعال کردن', onclick: () => guard(null, async () => { await api('PUT', '/api/eval/cases/' + c.id, { active: !c.active }); await loaders.eval(); }) }),
        h('button', { type: 'button', class: 'ghost small danger', text: 'حذف', onclick: () => guard(null, async () => { if (!(await askConfirm('این پرسش حذف شود؟', { danger: true }))) return; await api('DELETE', '/api/eval/cases/' + c.id); await loaders.eval(); }) })));
  };
  if (!st.cases.length) list.append(h('p', { class: 'empty', text: 'هنوز پرسشی ثبت نشده است. از بخش ۱ یک پرسش اضافه کنید.' }));
  // پرسش‌های ناموفق یا تازه‌اضافه‌شده در بالا؛ پرسش‌های درستِ آخرین اجرا زیر یک بخش جمع‌شده (همچنان آزمایش می‌شوند)
  for (const c of st.cases) if (statusOf(c) !== 'ok') list.append(caseCard(c));
  const passed = st.cases.filter((c) => statusOf(c) === 'ok');
  if (passed.length) {
    const done = h('details', { class: 'eval-done' },
      h('summary', { text: 'درست در آخرین اجرا (' + nf.format(passed.length) + ')' }),
      h('p', { class: 'hint', text: 'این پرسش‌ها همچنان در هر آزمون بررسی می‌شوند؛ اگر تغییری آن‌ها را خراب کند، به بالا برمی‌گردند.' }));
    for (const c of passed) done.append(caseCard(c));
    list.append(done);
  }
  for (const q of [...bulkSel]) if (!rep || !rep.failures.some((f) => f.q === q)) bulkSel.delete(q);  // پرسش‌هایی که دیگر ناموفق نیستند از انتخاب بیرون می‌روند
  refreshSelection();
  clearTimeout(evalTimer);
  if (running && !$('#sec-eval').hidden) evalTimer = setTimeout(() => guard(null, loaders.eval), 2500);  // تا پایان اجرا نتیجه را تازه می‌کند
}
const KIND_FA = { faq: 'FAQ', alias: 'عبارت مشابه', paraphrase: 'بازنویسی', service: 'سرویس', field: 'فیلد', general: 'بخش عمومی', routing: 'مسیریابی', custom: 'مورد من' };
loaders.eval = async () => {
  const [st, routes] = await Promise.all([api('GET', '/api/eval'), ROUTE_LIST.length ? ROUTE_LIST : api('GET', '/api/routes')]);
  if (!ROUTE_LIST.length) ROUTE_LIST.push(...routes);
  evalRender(st, ROUTE_LIST);
};
const ROUTE_LIST = [];
$('#evalRun').addEventListener('click', () => guard($('#evalRun'), async () => { evalRender(await api('POST', '/api/eval/run'), ROUTE_LIST); }));
$('#evalAuto').addEventListener('change', (e) => guard(null, async () => { await api('PUT', '/api/eval/autorun', { enabled: e.target.checked }); toast(e.target.checked ? 'اجرای خودکار فعال شد.' : 'اجرای خودکار خاموش شد.'); }));
$('#evalAdd').addEventListener('click', () => guard($('#evalAdd'), async () => {
  const routes = [...$('#evalRoutes').selectedOptions].map((o) => o.value);
  await api('POST', '/api/eval/cases', { q: $('#evalQ').value, routes, must: $('#evalMust').value });
  $('#evalQ').value = ''; $('#evalMust').value = ''; toast('مورد اضافه شد؛ ارزیابی دوباره اجرا می‌شود.');
  await loaders.eval();
}));

/* ---------- پاسخ‌های پیش‌فرض ---------- */
let replyTab = 'all';   // «all» یا نام یک دسته
const REPLY_KW_SPLIT = /[,،]/;
// هر کارت در حالت خواندنی شروع می‌شود؛ «ویرایش» آن را باز می‌کند و «ذخیره/انصراف» به حالت خواندنی برمی‌گردد.
// پاسخ‌های سفارشی (user) علاوه بر متن، عنوان و کلیدواژه‌ها هم قابل ویرایش‌اند و دکمهٔ «حذف» دارند.
function replyCard(r) {
  const isUser = !!r.user;
  const area = h('textarea', { class: 'reply-text', readonly: true, maxlength: String(r.max), 'aria-label': r.title, rows: 4 });
  const titleIn = h('input', { type: 'text', maxlength: String(80), 'aria-label': 'عنوان پاسخ' });
  const kwIn = h('input', { type: 'text', maxlength: String(400), 'aria-label': 'کلیدواژه‌ها', placeholder: 'مثلاً: خطای 502، قطع سرویس' });
  const fields = h('div', { class: 'reply-fields', hidden: true },
    h('label', { text: 'عنوان' }), titleIn,
    h('label', { text: 'کلیدواژه‌ها (با ویرگول جدا کنید)' }), kwIn);
  const badge = h('span', { class: 'badge' });
  const head = h('strong', { text: r.title });
  const where = h('p', { class: 'reply-where' });
  const state = h('p', { class: 'reply-state', role: 'status', 'aria-live': 'polite' });
  const edit = h('button', { type: 'button', class: 'primary small', text: 'ویرایش' });
  const save = h('button', { type: 'button', class: 'primary small', text: 'ذخیره', hidden: true });
  const cancel = h('button', { type: 'button', class: 'ghost small', text: 'انصراف', hidden: true });
  const reset = h('button', { type: 'button', class: 'ghost small', text: 'بازگشت به پیش‌فرض', hidden: isUser });
  const remove = h('button', { type: 'button', class: 'ghost small danger', text: 'حذف' });
  const card = h('article', { class: 'reply-card' },
    h('div', { class: 'reply-head' }, head, badge),
    where, fields, area, state,
    h('div', { class: 'reply-actions' }, edit, save, cancel, reset, remove));
  let saved = null;
  for (const f of [titleIn, kwIn, area]) f.addEventListener('input', () => clearFieldError(f));
  const setEditing = (on) => {
    area.readOnly = !on;
    card.classList.toggle('editing', on);
    fields.hidden = !(on && isUser);
    edit.hidden = on; save.hidden = !on; cancel.hidden = !on; reset.hidden = on || isUser; remove.hidden = on;
    if (on) { (isUser ? titleIn : area).focus(); }
  };
  const show = (x) => {
    saved = { text: x.text, title: x.title, keywords: (x.keywords || []).join('، ') };
    area.value = x.text;
    titleIn.value = x.title;
    kwIn.value = saved.keywords;
    head.textContent = x.title;
    where.textContent = 'زمان ارسال: ' + x.where;
    card.dataset.search = [x.title, x.where, x.group].join(' ');
    badge.textContent = x.deleted ? 'حذف‌شده' : x.user ? 'افزوده‌شده' : x.custom ? 'سفارشی' : 'پیش‌فرض';
    badge.className = 'badge ' + (x.deleted ? 'danger' : x.user ? 'info' : x.custom ? 'warn' : 'muted');
    reset.disabled = !(x.custom || x.deleted);
    const holders = x.placeholders && x.placeholders.length ? 'جانشین‌های مجاز: ' + x.placeholders.map((p) => '{' + p + '}').join('، ') : '';
    state.textContent = x.deleted
      ? 'این پاسخ حذف شده و برای کاربر فرستاده نمی‌شود؛ مرحلهٔ مربوط بی‌صدا ادامه می‌یابد. «بازگشت به پیش‌فرض» آن را برمی‌گرداند.'
      : holders;
  };
  edit.addEventListener('click', () => setEditing(true));
  cancel.addEventListener('click', () => { area.value = saved.text; titleIn.value = saved.title; kwIn.value = saved.keywords; setEditing(false); });
  area.addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); save.click(); } });
  save.addEventListener('click', () => guard(save, async () => {
    const body = isUser
      ? { title: titleIn.value, keywords: kwIn.value.split(REPLY_KW_SPLIT), text: area.value }
      : { text: area.value };
    try { show(await api('PUT', '/api/replies/' + r.key, body)); }
    catch (err) {
      const f = /عنوان/.test(err.message) ? titleIn : /کلیدواژه/.test(err.message) ? kwIn : area;
      return setFieldError(f, err.message);
    }
    setEditing(false);
    toast('پاسخ ذخیره شد و بلافاصله اعمال می‌شود.');
  }));
  reset.addEventListener('click', () => guard(reset, async () => {
    if (!(await askConfirm('این پاسخ به متن پیش‌فرض برگردد؟'))) return;
    show(await api('POST', '/api/replies/' + r.key + '/reset', {}));
    setEditing(false);
    toast('متن پیش‌فرض بازگردانده شد.');
  }));
  remove.addEventListener('click', () => guard(remove, async () => {
    if (isUser) {
      if (!(await askConfirm('این پاسخ سفارشی حذف شود؟', { danger: true }))) return;
      await api('DELETE', '/api/replies/' + r.key);
      card.remove();
      replyApplyFilter();
      toast('پاسخ حذف شد.');
      return;
    }
    if (!(await askConfirm('این پاسخ داخلی حذف شود؟ ربات دیگر آن را نمی‌فرستد؛ با «بازگشت به پیش‌فرض» برمی‌گردد.', { danger: true }))) return;
    show(await api('DELETE', '/api/replies/' + r.key));
    setEditing(false);
    toast('پاسخ حذف شد.');
  }));
  show(r);
  setEditing(false);
  return card;
}
// فرم افزودن پاسخ سفارشی زیر هر دسته؛ پاسخ جدید به انتهای همان دسته اضافه می‌شود
function replyAddForm(group, grid) {
  const titleIn = h('input', { type: 'text', maxlength: String(80), 'aria-label': 'عنوان پاسخ جدید' });
  const kwIn = h('input', { type: 'text', maxlength: String(400), 'aria-label': 'کلیدواژه‌ها', placeholder: 'مثلاً: خطای 502، قطع سرویس' });
  const textIn = h('textarea', { rows: 4, maxlength: String(3500), 'aria-label': 'متن پاسخ جدید' });
  const msg = h('p', { class: 'reply-state', role: 'status', 'aria-live': 'polite' });
  for (const f of [titleIn, kwIn, textIn]) f.addEventListener('input', () => clearFieldError(f));
  const ok = h('button', { type: 'button', class: 'primary small', text: 'افزودن پاسخ' });
  const cancel = h('button', { type: 'button', class: 'ghost small', text: 'انصراف' });
  const box = h('div', { class: 'reply-add', hidden: true },
    h('h3', { text: 'پاسخ تازه در دستهٔ «' + group + '»' }),
    h('label', { text: 'عنوان' }), titleIn,
    h('label', { text: 'کلیدواژه‌ها (با ویرگول جدا کنید). وقتی پیام کاربر یکی از این‌ها را داشته باشد، همین پاسخ بدون مدل فرستاده می‌شود.' }), kwIn,
    h('label', { text: 'متن پاسخ' }), textIn,
    msg,
    h('div', { class: 'reply-actions' }, ok, cancel));
  const close = () => { box.hidden = true; titleIn.value = ''; kwIn.value = ''; textIn.value = ''; msg.textContent = ''; };
  cancel.addEventListener('click', close);
  ok.addEventListener('click', () => guard(ok, async () => {
    let item;
    try { item = await api('POST', '/api/replies/custom', { group, title: titleIn.value, keywords: kwIn.value.split(REPLY_KW_SPLIT), text: textIn.value }); }
    catch (err) {
      const f = /عنوان/.test(err.message) ? titleIn : /کلیدواژه/.test(err.message) ? kwIn : textIn;
      return setFieldError(f, err.message);
    }
    grid.append(replyCard(item));
    close();
    replyApplyFilter();
    toast('پاسخ تازه اضافه شد و بلافاصله اعمال می‌شود.');
  }));
  return box;
}
// جستجو و تب‌ها: کارت‌ها ساخته می‌شوند و فقط نمایششان تغییر می‌کند، تا متن‌های ویرایش‌نشده از بین نروند
const replyNorm = (x) => String(x).replace(/\u200c/g, ' ').replace(/ي/g, 'ی').replace(/ك/g, 'ک').toLowerCase();
function replyApplyFilter() {
  const q = replyNorm($('#replySearch').value).trim();
  const counts = {};
  let total = 0, visible = 0;
  for (const group of $('#replyList').children) {
    const name = group.dataset.group;
    let n = 0;
    for (const card of group.querySelectorAll('.reply-card')) {
      const area = card.querySelector('textarea');
      const ok = !q || replyNorm(card.dataset.search + ' ' + area.value).includes(q);
      card.hidden = !ok;
      if (ok) n++;
    }
    counts[name] = n; total += n;
    const inTab = replyTab === 'all' || replyTab === name;
    group.hidden = n === 0 || !inTab;
    if (inTab) visible += n;
    group.querySelector('.reply-group-count').textContent = nf.format(n);
  }
  for (const b of $('#replyTabs').children) {
    const key = b.dataset.tab, on = key === replyTab;
    b.classList.toggle('on', on);
    b.setAttribute('aria-selected', String(on));
    b.tabIndex = on ? 0 : -1;
    b.querySelector('.count').textContent = nf.format(key === 'all' ? total : counts[key] || 0);
  }
  $('#replyCount').textContent = nf.format(visible) + ' پاسخ';
  $('#replyNone').hidden = visible > 0;
}
$('#replySearch').addEventListener('input', replyApplyFilter);
// ── اصلاح پاسخ توسط کارشناس: پاسخ درست و رفتار ممنوع برای این پرسش (و پرسش‌های مشابه) ──
function renderCorrectionForm(r) {
  const ans = h('textarea', { rows: 4, maxlength: '4000', placeholder: 'پاسخ درستی که ربات باید بدهد…', 'aria-label': 'پاسخ درست' });
  const forbid = h('input', { type: 'text', maxlength: '600', 'aria-label': 'رفتار ممنوع', placeholder: 'مثلاً: درخواست تماس با پشتیبانی' });
  forbid.value = String(r.answer || '').slice(0, 300);
  return h('div', { class: 'correct-box corr-form' },
    h('p', { class: 'hint', text: 'اگر پاسخ ربات اشتباه است، پاسخ درست را بنویسید. این پاسخ برای همین پیام و پرسش‌های مشابه داده می‌شود؛ رفتار ممنوع به مدل گفته می‌شود و ارجاع اشتباه جای آن را نمی‌گیرد.' }),
    h('label', { text: 'پاسخ درست' }), ans,
    h('label', { text: 'رفتار ممنوع (پاسخ اشتباه یا ارجاع؛ اختیاری)' }), forbid,
    h('div', { class: 'actions' }, h('button', { type: 'button', class: 'primary small', text: 'ثبت اصلاح پاسخ',
      onclick: (e) => guard(e.currentTarget, async () => {
        const answer = ans.value.trim();
        if (!answer) throw new Error('پاسخ درست را بنویسید.');
        await api('POST', '/api/corrections', { question: $('#testText').value, answer, forbid: forbid.value.trim() });
        toast('اصلاح پاسخ ثبت شد؛ از این به بعد همین پاسخ داده می‌شود.');
        await loadCorrections();
        $('#testBtn').click();
      }) })));
}
async function loadCorrections() {
  const list = clear($('#corrList'));
  let items = [];
  try { items = (await api('GET', '/api/corrections')).items || []; } catch (_) { items = []; }
  $('#corrNone').hidden = items.length > 0;
  for (const it of items) {
    list.append(h('div', { class: 'item corr-item' },
      h('div', { class: 'meta', text: 'پرسش: ' + String(it.question).slice(0, 160) }),
      h('div', { class: 'corr-answer', text: 'پاسخ درست: ' + String(it.answer).slice(0, 300) }),
      it.forbid ? h('div', { class: 'meta', text: 'رفتار ممنوع: ' + String(it.forbid).slice(0, 200) }) : null,
      h('div', { class: 'actions' }, h('button', { type: 'button', class: 'ghost small', text: 'حذف اصلاح',
        onclick: (e) => guard(e.currentTarget, async () => {
          await api('POST', '/api/corrections/remove', { id: it.id });
          toast('اصلاح حذف شد؛ پاسخ قبلی دوباره اعمال می‌شود.');
          await loadCorrections();
        }) }))));
  }
}
loaders.tester = loadCorrections;
loaders.replies = async () => {
  const items = (await api('GET', '/api/replies')).items;
  const groups = [...new Set(items.map((i) => i.group))];
  if (replyTab !== 'all' && !groups.includes(replyTab)) replyTab = 'all';
  const tabs = clear($('#replyTabs'));
  for (const key of ['all', ...groups]) {
    tabs.append(h('button', { type: 'button', role: 'tab', class: 'tab reply-tab', 'data-tab': key, 'aria-selected': String(key === replyTab), tabindex: key === replyTab ? '0' : '-1', onclick: () => { replyTab = key; replyApplyFilter(); } },
      h('span', { text: key === 'all' ? 'همه' : key }), h('span', { class: 'count soft' })));
  }
  const box = clear($('#replyList'));
  for (const g of groups) {
    const grid = h('div', { class: 'reply-grid' }, items.filter((i) => i.group === g).map(replyCard));
    const add = replyAddForm(g, grid);
    const addBtn = h('button', { type: 'button', class: 'ghost small reply-add-open', text: '+ افزودن پاسخ', onclick: () => { add.hidden = !add.hidden; if (!add.hidden) add.querySelector('input').focus(); } });
    box.append(h('section', { class: 'reply-group', 'data-group': g },
      h('div', { class: 'reply-group-head' }, h('h2', { text: g }), h('span', { class: 'count soft reply-group-count' }), addBtn),
      add, grid));
  }
  replyApplyFilter();
};
/* پیام‌های مبهم: متن درخواست جزئیات (پاسخ ثابت «model.clarify») */
async function clarLoad() {
  const items = (await api('GET', '/api/replies')).items || [];
  const it = items.find((i) => i.key === 'model.clarify');
  $('#clarText').value = it ? it.text : '';
}
$('#clarSave').addEventListener('click', () => guard($('#clarSave'), async () => {
  try { await api('PUT', '/api/replies/model.clarify', { text: $('#clarText').value }); }
  catch (err) { return setFieldError($('#clarText'), err.message); }
  toast('متن درخواست جزئیات ذخیره شد.');
}));
$('#clarReset').addEventListener('click', () => guard($('#clarReset'), async () => {
  if (!(await askConfirm('این متن به پیش‌فرض برگردد؟'))) return;
  await api('POST', '/api/replies/model.clarify/reset', {});
  await clarLoad();
  toast('متن پیش‌فرض بازگردانده شد.');
}));
loaders.irrelevant = async () => {
  clarLoad().catch(() => {});
  irrReplyShow(await api('GET', '/api/irrelevant/reply'));
  const r = await api('GET', '/api/irrelevant');
  irrItems = r.items; $('#irrRestore').hidden = !r.missing_defaults;
  $('#irrRestore').textContent = 'بازگرداندن پیش‌فرض‌های حذف‌شده (' + nf.format(r.missing_defaults) + ')';
  irrRender();
};
$('#irrReplySave').addEventListener('click', () => guard($('#irrReplySave'), async () => {
  clearFieldError($('#irrReplyText'));
  let r;
  try { r = await api('PUT', '/api/irrelevant/reply', { text: $('#irrReplyText').value }); }
  catch (err) { return setFieldError($('#irrReplyText'), err.message); }
  irrReplyShow(r);
  toast('پاسخ ذخیره شد و بلافاصله اعمال می‌شود.');
}));
$('#irrReplyReset').addEventListener('click', () => guard($('#irrReplyReset'), async () => {
  if (!(await askConfirm('پاسخ به متن پیش‌فرض برگردد؟'))) return;
  irrReplyShow(await api('POST', '/api/irrelevant/reply/reset', {}));
  toast('متن پیش‌فرض بازگردانده شد.');
}));
$('#irrQ').addEventListener('input', irrRender);
$('#irrCancel').addEventListener('click', irrReset);
$('#irrPhrase').addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); $('#irrSave').click(); } });
$('#irrSave').addEventListener('click', () => guard($('#irrSave'), async () => {
  clearFieldError($('#irrPhrase'));
  const body = { phrase: $('#irrPhrase').value };
  if (!body.phrase.trim()) return setFieldError($('#irrPhrase'), 'عبارت یا جملهٔ بی‌ربط را وارد کنید.');
  let r;
  try { r = irrEditing ? await api('PUT', '/api/irrelevant/' + irrEditing, body) : await api('POST', '/api/irrelevant', body); }
  catch (err) { return setFieldError($('#irrPhrase'), err.message); }
  toast(irrEditing ? 'ذخیره شد و بلافاصله اعمال می‌شود.' : 'اضافه شد و بلافاصله اعمال می‌شود.');
  if (r && r.warning) toast(r.warning, 'error');
  irrReset(); await loaders.irrelevant();
}));
$('#irrRestore').addEventListener('click', () => guard($('#irrRestore'), async () => {
  const r = await api('POST', '/api/irrelevant/restore', {});
  toast(nf.format(r.added) + ' عبارت پیش‌فرض بازگردانده شد.'); await loaders.irrelevant();
}));
$('#irrTestForm').addEventListener('submit', (e) => { e.preventDefault(); guard(null, async () => {
  const r = await api('POST', '/api/irrelevant/test', { text: $('#irrTest').value });
  $('#irrTestOut').textContent = r.off_topic ? '🚫 بی‌ربط: ' + r.reason + '.' : '✅ بی‌ربط حساب نمی‌شود و به مرحله‌های بعدی می‌رود.';
}); });

$('#faqCancel').addEventListener('click', faqReset);
$('#faqSuggest').addEventListener('click', () => guard($('#faqSuggest'), async () => {
  const question = $('#faqQ').value.trim();
  if (!question) throw new Error('ابتدا متن پرسش را وارد کنید.');
  const existing = $('#faqAliases').value.split('\n').map((x) => x.trim()).filter(Boolean);
  const r = await withBusy($('#faqSuggest'), 'در حال پیشنهاد…', () => api('POST', '/api/faqs/suggest-aliases', { question, aliases: existing }));
  if (!r.aliases.length) { toast('عبارت تازه‌ای پیشنهاد نشد.'); return; }
  $('#faqAliases').value = [...existing, ...r.aliases].join('\n');
  toast(nf.format(r.aliases.length) + ' عبارت پیشنهاد شد؛ قبل از ذخیره بازبینی کنید.');
}));
// خطای کنار فیلد: پیام زیر خود فیلد می‌آید و با ویرایش فیلد پاک می‌شود
function setFieldError(input, msg) {
  clearFieldError(input);
  input.setAttribute('aria-invalid', 'true');
  input.after(h('p', { class: 'field-error', role: 'alert', text: msg }));
  input.focus();
}
function clearFieldError(input) {
  input.removeAttribute('aria-invalid');
  const next = input.nextElementSibling;
  if (next && next.classList.contains('field-error')) next.remove();
}
for (const sel of ['#faqQ', '#faqA', '#supportChatId', '#supportName', '#suChatId', '#suName', '#verNumber', '#verDate', '#irrPhrase', '#irrReplyText', '#colSrc', '#colDst']) {
  $(sel).addEventListener('input', () => clearFieldError($(sel)));
}
$('#faqSave').addEventListener('click', () => guard($('#faqSave'), async () => {
  const question = $('#faqQ').value, answer = $('#faqA').value;
  clearFieldError($('#faqQ')); clearFieldError($('#faqA'));
  if (!question.trim()) return setFieldError($('#faqQ'), 'پرسش را وارد کنید.');
  if (!answer.trim()) return setFieldError($('#faqA'), 'پاسخ را وارد کنید.');
  if (!faqEditing && faqKnown.includes(question.trim()) && !(await askConfirm('پرسشی با همین متن از قبل وجود دارد. باز هم پرسش جدید ساخته شود؟ (برای تغییر آن، از «ویرایش» همان پرسش استفاده کنید.)'))) return;
  try {
    if (faqEditing && faqEditing.kind === 'kb') {
      await api('PUT', '/api/faqs/kb', { original_question: faqEditing.question, original_answer: faqEditing.answer, question, answer, aliases: $('#faqAliases').value.split('\n') });
      toast('در پایگاه دانش ذخیره شد و بلافاصله اعمال می‌شود.');
    } else {
      const body = { question, answer, aliases: $('#faqAliases').value.split('\n') };
      if (faqEditing) await api('PUT', '/api/faqs/' + faqEditing.id, body); else await api('POST', '/api/faqs', body);
      toast('ذخیره شد و بلافاصله اعمال می‌شود.');
    }
  } catch (err) {
    if (/از قبل|پرسش/.test(err.message)) return setFieldError($('#faqQ'), err.message);
    throw err;
  }
  faqReset(); await loaders.faqs();
}));

/* ---------- فعل‌های محاوره‌ای ---------- */
let colPairs = {}, colDefaults = {};
function colRender(info) {
  colPairs = info.pairs; colDefaults = info.defaults || {};
  $('#colCustom').textContent = info.custom ? 'سفارشی' : 'پیش‌فرض';
  $('#colCustom').className = 'badge ' + (info.custom ? 'warn' : 'muted');
  const box = clear($('#colRows'));
  const entries = Object.entries(colPairs).sort((x, y) => x[0].localeCompare(y[0], 'fa'));
  if (!entries.length) { box.append(h('p', { class: 'empty', text: 'نگاشتی تعریف نشده است.' })); return; }
  const tbody = h('tbody');
  for (const [src, dst] of entries) {
    const isDefault = colDefaults[src] === dst;
    tbody.append(h('tr', {},
      h('td', { text: src }), h('td', { text: dst }),
      h('td', {}, h('span', { class: 'badge ' + (isDefault ? 'muted' : 'warn'), text: isDefault ? 'پیش‌فرض' : 'سفارشی' })),
      h('td', {}, h('button', { type: 'button', class: 'ghost small danger', text: 'حذف', onclick: () => colSave((() => { const n = { ...colPairs }; delete n[src]; return n; })()) }))));
  }
  box.append(h('div', { class: 'table-wrap' }, h('table', {},
    h('caption', { class: 'sr', text: 'نگاشت فعل‌های محاوره‌ای به واژه‌های مستندات' }),
    h('thead', {}, h('tr', {}, h('th', { scope: 'col', text: 'فعل محاوره‌ای' }), h('th', { scope: 'col', text: 'واژهٔ مستندات' }), h('th', { scope: 'col', text: 'نوع' }), h('th', { scope: 'col', text: 'عملیات' }))),
    tbody)));
}
const colSave = (pairs) => guard(null, async () => { colRender(await api('PUT', '/api/colloquial', { pairs })); toast('ذخیره شد و بلافاصله اعمال می‌شود.'); });
async function loadColloquial() { colRender(await api('GET', '/api/colloquial')); }
$('#colAdd').addEventListener('click', async () => {
  const src = $('#colSrc').value.trim(), dst = $('#colDst').value.trim();
  clearFieldError($('#colSrc')); clearFieldError($('#colDst'));
  if (!src) return setFieldError($('#colSrc'), 'فعل محاوره‌ای را وارد کنید.');
  if (!dst) return setFieldError($('#colDst'), 'معادل رسمی را وارد کنید.');
  try { colRender(await api('PUT', '/api/colloquial', { pairs: { ...colPairs, [src]: dst } })); }
  catch (err) { return setFieldError($('#colSrc'), err.message); }
  toast('ذخیره شد و بلافاصله اعمال می‌شود.');
  $('#colSrc').value = ''; $('#colDst').value = ''; clear($('#colSuggestions'));
});
$('#colSuggest').addEventListener('click', () => guard($('#colSuggest'), async () => {
  const src = $('#colSrc').value.trim();
  if (!src) throw new Error('ابتدا فعل محاوره‌ای را بنویسید.');
  const r = await withBusy($('#colSuggest'), 'در حال پیشنهاد…', () => api('POST', '/api/colloquial/suggest', { src }));
  const box = clear($('#colSuggestions'));
  if (!r.words.length) { toast('واژهٔ مناسبی در مستندات پیدا نشد؛ خودتان وارد کنید.'); return; }
  $('#colDst').value = r.words[0];
  for (const w of r.words) box.append(h('button', { type: 'button', class: 'ghost small', text: w, onclick: () => { $('#colDst').value = w; } }));
  toast('پیشنهاد مدل در فیلد واژهٔ مستندات قرار گرفت؛ قبل از افزودن بازبینی کنید.');
}));
$('#colMerge').addEventListener('click', async () => {
  const missing = Object.fromEntries(Object.entries(colDefaults).filter(([k]) => !(k in colPairs)));
  if (!Object.keys(missing).length) { toast('همهٔ پیش‌فرض‌ها در فهرست هستند.'); return; }
  if (!(await askConfirm('پیش‌فرض‌های جدیدی که در فهرست نیستند اضافه شوند؟ (واژه‌هایی که خودتان حذف کرده‌اید دوباره اضافه می‌شوند.)'))) return;
  colSave({ ...missing, ...colPairs });
});
$('#colReset').addEventListener('click', () => guard($('#colReset'), async () => {
  if (!(await askConfirm('نگاشت به پیش‌فرض برگردد؟', { danger: true }))) return;
  colRender(await api('POST', '/api/colloquial/reset', {})); toast('پیش‌فرض بازگردانده شد.');
}));

/* ---------- پایگاه دانش ---------- */
const kb = { version: null, dirty: false };
const kbText = $('#kbText');
/* فهرست ساختار پایگاه دانش: بخش عمومی، سرویس‌ها و پرسش‌های متداولِ داخل متن؛ با فیلتر چیپسی و پرش به همان محل در ویرایشگر */
let kbIndexFilter = 'all';
const KB_INDEX_LABELS = { common: 'بخش عمومی', service: 'سرویس', faq: 'پرسش متداول' };
function parseKbIndex(text) {
  const items = [];
  let pos = 0, firstService = -1;
  for (const line of text.split('\n')) {
    if (/^# سرویس/.test(line)) {
      if (firstService < 0) firstService = pos;
      items.push({ type: 'service', title: line.replace(/^#\s*/, '').trim(), pos });
    } else if (/^پرسش متداول:/.test(line)) {
      items.push({ type: 'faq', title: line.replace(/^پرسش متداول:\s*/, '').trim(), pos });
    }
    pos += line.length + 1;
  }
  const preamble = text.slice(0, firstService < 0 ? text.length : firstService).trim();
  if (preamble) items.unshift({ type: 'common', title: 'بخش عمومی (قبل از همه‌ی سرویس‌ها)', pos: 0 });
  return items;
}
function kbJump(pos) {
  kbText.focus();
  kbText.setSelectionRange(pos, pos);
  const line = kbText.value.slice(0, pos).split('\n').length - 1;
  const lh = parseFloat(getComputedStyle(kbText).lineHeight) || 20;
  kbText.scrollIntoView({ block: 'nearest' });
  kbText.scrollTop = Math.max(0, line * lh - 24);
}
function renderKbIndex() {
  const items = parseKbIndex(kbText.value);
  const counts = { all: items.length, service: 0, common: 0, faq: 0 };
  for (const i of items) counts[i.type]++;
  for (const k of Object.keys(counts)) $('#kbCnt' + k[0].toUpperCase() + k.slice(1)).textContent = nf.format(counts[k]);
  for (const b of document.querySelectorAll('[data-kb-filter]')) b.setAttribute('aria-pressed', String(b.dataset.kbFilter === kbIndexFilter));
  const list = clear($('#kbIndexList'));
  const shown = items.filter((i) => kbIndexFilter === 'all' || i.type === kbIndexFilter);
  if (!shown.length) { list.append(h('li', { class: 'empty', text: 'موردی در این فیلتر نیست.' })); return; }
  for (const it of shown) {
    list.append(h('li', {}, h('button', { type: 'button', class: 'kb-index-item', title: it.title, onclick: () => kbJump(it.pos) },
      h('span', { class: 'kb-tag ' + it.type, text: KB_INDEX_LABELS[it.type] }), h('span', { class: 'kb-title', text: it.title }))));
  }
}
for (const b of document.querySelectorAll('[data-kb-filter]')) b.addEventListener('click', () => { kbIndexFilter = b.dataset.kbFilter; renderKbIndex(); });
function setDirty(v) { kb.dirty = v; $('#kbDirty').hidden = !v; }
function kbCounter() { const n = kbText.value.length; $('#kbCounter').textContent = nf.format(n) + ' کاراکتر (حدود ' + nf.format(Math.round(n / 3)) + ' توکن در صورت ارسال کامل)';  renderKbIndex(); }
function renderReport(r) {
  const box = clear($('#kbReport')); box.className = 'report';
  box.append(h('p', { text: nf.format(r.services) + ' سرویس، ' + nf.format(r.faqs) + ' پرسش متداول، بخش عمومی ' + nf.format(r.common_chars) + ' کاراکتر.' }));
  if (r.errors.length) box.append(h('ul', { class: 'err' }, r.errors.map((e) => h('li', { text: e }))));
  if (r.warnings.length) box.append(h('ul', { class: 'wrn' }, r.warnings.map((e) => h('li', { text: e }))));
  if (!r.errors.length && !r.warnings.length) box.append(h('p', { text: '✔ مشکلی در ساختار پیدا نشد.' }));
  return r;
}
async function loadKb(force) {
  if (kb.dirty && !force) return;
  const d = await api('GET', '/api/knowledge');
  kb.version = d.version; kbText.value = d.text; setDirty(false); kbCounter(); renderReport(d.report); await loadKbTargets(); await loadKbVersions();
}
loaders.knowledge = () => loadKb(false);
kbText.addEventListener('input', () => { setDirty(true); kbCounter(); });
window.addEventListener('beforeunload', (e) => { if (kb.dirty) { e.preventDefault(); e.returnValue = ''; } });
$('#kbValidate').addEventListener('click', () => guard($('#kbValidate'), async () => { renderReport(await api('POST', '/api/knowledge/validate', { text: kbText.value })); }));
$('#kbUpload').addEventListener('click', () => $('#kbFile').click());
$('#kbFile').addEventListener('change', (e) => {
  const input = e.target, file = input.files && input.files[0];
  input.value = '';  // انتخاب دوبارهٔ همان فایل هم کار کند
  if (!file) return;
  guard($('#kbUpload'), async () => {
    if (!/\.(md|markdown|txt)$/i.test(file.name)) throw new Error('فقط فایل Markdown (‎.md ‎/‎ .markdown) یا متنی (‎.txt) پذیرفته می‌شود.');
    if (file.size > 6_000_000) throw new Error('حجم فایل بیش از حد مجاز است.');
    let text;
    try { text = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer()); }
    catch (_) { throw new Error('فایل با کدگذاری UTF-8 ذخیره نشده است؛ آن را به‌صورت UTF-8 ذخیره کنید.'); }
    text = text.replace(/^\uFEFF/, '').replace(/\r\n?/g, '\n');
    if (!text.trim()) throw new Error('فایل خالی است.');
    if (text.length > 2_000_000) throw new Error('متن فایل بیش از ۲ میلیون کاراکتر است.');
    if (kbText.value.trim() && !(await askConfirm('متن فعلی ویرایشگر با محتوای «' + file.name + '» جایگزین شود؟ (تا ذخیره نکنید روی ربات اعمال نمی‌شود.)'))) return;
    kbText.value = text; setDirty(true); kbCounter();
    renderReport(await api('POST', '/api/knowledge/validate', { text }));
    toast('فایل «' + file.name + '» در ویرایشگر بارگذاری شد؛ برای اعمال، ذخیره کنید.');
  });
});
$('#kbReload').addEventListener('click', () => guard($('#kbReload'), async () => { if (kb.dirty && !(await askConfirm('تغییرات ذخیره‌نشده کنار گذاشته شود؟', { danger: true }))) return; await loadKb(true); }));
$('#kbSave').addEventListener('click', () => guard($('#kbSave'), async () => {
  const rep = await api('POST', '/api/knowledge/validate', { text: kbText.value }); renderReport(rep);
  if (rep.warnings.length && !(await askConfirm('هشدارهای ساختاری وجود دارد (در بخش گزارش). با این حال ذخیره شود؟'))) return;
  try {
    const res = await api('PUT', '/api/knowledge', { text: kbText.value, base_version: kb.version });
    kb.version = res.version; setDirty(false); toast('پایگاه دانش ذخیره و اعمال شد.'); await loadKbVersions();
  } catch (e) { if (e.status === 409) throw new Error(e.message + ' (متن شما در ویرایشگر حفظ شده است؛ از «بارگذاری دوباره» استفاده نکنید تا ابتدا آن را کپی کنید.)'); throw e; }
}));
/* ---------- افزودن مطلب ساختاریافته ---------- */
async function loadKbTargets() {
  const sel = $('#kbAddTarget'), current = sel.value;
  const r = await api('GET', '/api/knowledge/targets');
  sel.replaceChildren(h('option', { value: 'general', text: 'بخش عمومی (قبل از همه‌ی سرویس‌ها)' }), ...r.services.map((s) => h('option', { value: s, text: 'سرویس: ' + s })));
  if (current) sel.value = current;
}
function kbAddSync() {
  const t = $('#kbAddType').value;
  $('#kbAddTitleLabel').textContent = t === 'service' ? 'نام سرویس' : 'عنوان بخش';
  $('#kbAddTitleBox').hidden = t === 'faq';
  $('#kbAddBodyBox').hidden = t === 'faq';
  for (const id of ['#kbAddTargetBox', '#kbAddQBox', '#kbAddABox', '#kbAddAliasBox']) $(id).hidden = t !== 'faq';
  $('#kbImportBox').hidden = t !== 'doc';
}
function kbAddPayload(preview) {
  const type = $('#kbAddType').value;
  if (type === 'doc') return { type: 'section', preview, title: $('#kbAddTitle').value.trim(), body: $('#kbAddBody').value, target_service: kbImportTarget || '' };
  if (type === 'faq') return { type, preview, question: $('#kbAddQ').value, answer: $('#kbAddA').value, target: $('#kbAddTarget').value,
    aliases: $('#kbAddAliases').value.split('\n').map((x) => x.trim()).filter(Boolean) };
  return { type, preview, title: $('#kbAddTitle').value.trim(), body: $('#kbAddBody').value };
}
function kbAddReset() {
  for (const id of ['#kbAddTitle', '#kbAddQ', '#kbAddA', '#kbAddAliases', '#kbAddBody', '#kbImportRaw']) $(id).value = '';
  $('#kbImportNote').textContent = ''; kbImportTarget = '';
  $('#kbAddOut').hidden = true; $('#kbAddOut').textContent = '';
}
$('#kbAddType').addEventListener('change', kbAddSync);
kbAddSync();
$('#kbAddPreview').addEventListener('click', () => guard($('#kbAddPreview'), async () => {
  const r = await api('POST', '/api/knowledge/add', kbAddPayload(true));
  renderReport(r.report);
  const out = $('#kbAddOut'); out.hidden = false; out.textContent = r.snippet;
  toast('پیش‌نمایش آماده است. با «افزودن به پایگاه دانش» ذخیره می‌شود.');
}));
$('#kbAddApply').addEventListener('click', () => guard($('#kbAddApply'), async () => {
  if (kb.dirty && !(await askConfirm('متن ذخیره‌نشده‌ی ویرایشگر با افزودن این مطلب بازنویسی می‌شود. ادامه می‌دهید؟'))) return;
  await api('POST', '/api/knowledge/add', kbAddPayload(false));
  toast('مطلب به پایگاه دانش اضافه و ذخیره شد.');
  kbAddReset();
  await loadKb(true);
}));

// از متن خام: پیشنهاد عنوان، جای قرارگیری و پیش‌نویس؛ کارشناس بازبینی و سپس پیش‌نمایش/افزودن می‌کند
let kbImportTarget = '';
function kbFileBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || '').split(',', 2)[1] || '');
    reader.onerror = () => reject(new Error('خواندن فایل Word ممکن نشد.'));
    reader.readAsDataURL(file);
  });
}
$('#kbImportSuggest').addEventListener('click', () => guard($('#kbImportSuggest'), async () => {
  const file = $('#kbImportFile').files[0];
  if (file && file.size > 6_000_000) throw new Error('حجم فایل بیش از ۶ مگابایت است.');
  const isDocx = file && /\.docx$/i.test(file.name);
  const raw = file && !isDocx ? await file.text() : $('#kbImportRaw').value;
  if (!file && !raw.trim()) throw new Error('فایل یا متن خام را وارد کنید.');
  if (file && isDocx) {
    const r = await api('POST', '/api/knowledge/import/suggest', { filename: file.name, data: await kbFileBase64(file) });
    $('#kbAddTitle').value = r.title;
    $('#kbAddBody').value = r.draft;
    kbImportTarget = r.target.kind === 'service' ? r.target.title : '';
    const where = kbImportTarget ? 'داخل سرویس «' + kbImportTarget + '»' : 'به‌عنوان بخش جدید';
    const warn = r.masked_count ? ' · ' + nf.format(r.masked_count) + ' مقدار حساس یا شخصی ماسک شد (' + r.findings.join('، ') + ')' : '';
    $('#kbImportNote').textContent = 'فایل Word خوانده شد · ' + where + ' · اطمینان تطبیق: ' + (r.level || 'نامشخص') + warn + '. پیش‌نویس را بازبینی کنید و سپس «پیش‌نمایش» را بزنید.';
    return;
  }
  const r = await api('POST', '/api/knowledge/import/suggest', { text: raw, filename: file ? file.name : '' });
  $('#kbAddTitle').value = r.title;
  $('#kbAddBody').value = r.draft;
  kbImportTarget = r.target.kind === 'service' ? r.target.title : '';
  const where = kbImportTarget ? 'داخل سرویس «' + kbImportTarget + '»' : 'به‌عنوان بخش جدید';
  const warn = r.masked_count ? ' · ' + nf.format(r.masked_count) + ' مقدار حساس یا شخصی ماسک شد (' + r.findings.join('، ') + ')' : '';
  $('#kbImportNote').textContent = 'پیشنهاد: ' + where + ' · اطمینان تطبیق: ' + (r.level || 'نامشخص') + warn + '. پیش‌نمایش را ببینید و متن را بازبینی کنید.';
}));

async function loadKbVersions() {
  const vs = await api('GET', '/api/knowledge/versions'), box = clear($('#kbVersions'));
  if (!vs.length) box.append(h('p', { class: 'empty', text: 'هنوز نسخه‌ای ذخیره نشده است.' }));
  for (const v of vs) {
    const diffBox = h('pre', { class: 'diff kb-version-diff', hidden: true });
    box.append(h('div', { class: 'item' }, h('div', { class: 'meta' }, h('strong', { text: fmtTs(v.ts) }), h('span', { text: nf.format(v.chars) + ' کاراکتر' }), v.note && h('span', { text: v.note })),
    h('div', { class: 'actions' },
      h('button', { type: 'button', class: 'ghost small', text: 'مشاهدهٔ تفاوت با نسخهٔ فعلی', onclick: () => guard(null, async () => {
        if (!diffBox.hidden) { diffBox.hidden = true; return; }  // کلیک دوباره: بستن
        const d = await api('GET', '/api/knowledge/versions/' + v.id + '/diff'), pre = clear(diffBox); pre.hidden = false;
        if (!d.diff.length) pre.append('این نسخه با نسخهٔ فعلی یکسان است.');
        for (const line of d.diff) pre.append(h('div', { class: line.startsWith('+') ? 'add' : line.startsWith('-') ? 'del' : line.startsWith('@@') ? 'hunk' : '', text: line || ' ' }));
        if (d.truncated) pre.append(h('div', { text: '… (ادامهٔ تفاوت نمایش داده نشد)' }));
      }) }),
      h('button', { type: 'button', class: 'ghost small', text: 'بارگذاری در ویرایشگر', onclick: () => guard(null, async () => {
        if (kb.dirty && !(await askConfirm('تغییرات ذخیره‌نشدهٔ فعلی جایگزین شود؟'))) return;
        const d = await api('GET', '/api/knowledge/versions/' + v.id); kbText.value = d.text; setDirty(true); kbCounter(); toast('نسخه در ویرایشگر بارگذاری شد؛ برای اعمال، ذخیره کنید.'); window.scrollTo({ top: 0, behavior: 'smooth' });
      }) })),
    diffBox));
  }
}

/* ---------- پشتیبان ربات ---------- */
function supportRow(it, total) {
  return h('div', { class: 'row-item' },
    h('strong', { text: it.name }), h('span', { dir: 'ltr', text: it.chat_id }),
    h('button', { type: 'button', class: 'ghost small danger', text: 'حذف', ...(total <= 1 ? { disabled: true } : {}),
      onclick: () => guard(null, async () => {
        if (!(await askConfirm('این پشتیبان از فهرست حذف شود؟', { danger: true }))) return;
        await api('DELETE', '/api/support/staff/' + it.chat_id);
        toast('پشتیبان حذف شد.'); await loaders.expert();
      }) }));
}
async function loadSupportUsers() {
  const d = await api('GET', '/api/support/users');
  $('#supportAuto').checked = !!d.auto_after_referral;
  const box = clear($('#supportUsersList'));
  if (!d.items.length) { box.append(h('p', { class: 'hint', text: 'هیچ کاربری در حالت پشتیبان نیست.' })); return; }
  for (const it of d.items) {
    box.append(h('div', { class: 'row-item' },
      h('strong', { text: it.name || 'کاربر' }), h('span', { dir: 'ltr', text: it.chat_id }),
      h('span', { class: 'hint', text: it.source === 'manual' ? 'دستی' : 'خودکار (پس از ارجاع)' }),
      h('button', { type: 'button', class: 'ghost small danger', text: 'خروج از حالت پشتیبان',
        onclick: () => guard(null, async () => {
          if (!(await askConfirm('این کاربر از حالت پشتیبان خارج شود؟ پیام‌هایش دوباره پاسخ خودکار می‌گیرد.'))) return;
          await api('DELETE', '/api/support/users/' + it.chat_id); toast('کاربر خارج شد.'); await loadSupportUsers();
        }) })));
  }
}
$('#supportAuto').addEventListener('change', () => guard($('#supportAuto'), async () => {
  await api('PUT', '/api/support/auto', { enabled: $('#supportAuto').checked });
  toast($('#supportAuto').checked ? 'ورود خودکار پس از ارجاع روشن شد.' : 'ورود خودکار پس از ارجاع خاموش شد.');
}));
$('#suAdd').addEventListener('click', () => guard($('#suAdd'), async () => {
  const chat_id = $('#suChatId').value.trim(), name = $('#suName').value.trim();
  if (!/^-?\d{3,20}$/.test(chat_id)) return setFieldError($('#suChatId'), 'شناسهٔ چت کاربر باید عدد باشد.');
  await api('POST', '/api/support/users', { chat_id, name });
  $('#suChatId').value = ''; $('#suName').value = '';
  toast('کاربر به حالت پشتیبان رفت.'); await loadSupportUsers();
}));
loaders.expert = async () => {
  const d = await api('GET', '/api/support/staff');
  $('#supportCount').textContent = nf.format(d.items.length) + ' از ' + nf.format(d.limit);
  const box = clear($('#supportList'));
  for (const it of d.items) box.append(supportRow(it, d.items.length));
  await loadSupportUsers();
};
$('#supportAdd').addEventListener('click', () => guard($('#supportAdd'), async () => {
  const chat_id = $('#supportChatId').value.trim(), name = $('#supportName').value.trim();
  if (!/^-?\d{3,20}$/.test(chat_id)) return setFieldError($('#supportChatId'), 'شناسهٔ چت باید عدد باشد (مثلاً 564087714؛ برای گروه با علامت منفی).');
  if (!name) return setFieldError($('#supportName'), 'نام نمایشی را وارد کنید.');
  if (!(await askConfirm('این چت به فهرست پشتیبان‌ها اضافه شود؟ ارجاع‌ها از این به بعد به آن هم فرستاده می‌شوند.'))) return;
  await api('POST', '/api/support/staff', { chat_id, name });
  $('#supportChatId').value = ''; $('#supportName').value = '';
  toast('پشتیبان اضافه شد.'); await loaders.expert();
}));
$('#supportTest').addEventListener('click', () => guard($('#supportTest'), async () => {
  const r = await api('POST', '/api/support/test', {});
  toast('پیام آزمایشی به ' + nf.format(r.sent.length) + ' پشتیبان فرستاده شد' + (r.failed.length ? ' (' + nf.format(r.failed.length) + ' ناموفق)' : '') + '.');
}));

/* ---------- حافظهٔ پاسخ‌ها ---------- */
const memState = { offset: 0, limit: 30 };
let memSearchTimer = null;
function renderMemoryStats(s) {
  const file = String(s.file || '');
  clear($('#memStats')).append(
    h('span', { class: 'pill', text: 'پاسخ‌های فعال: ' + nf.format(s.entries) + ' از ' + nf.format(s.max_entries) }),
    h('span', { class: 'pill', text: 'مدت نگهداری: ' + (s.ttl > 0 ? nf.format(Math.round(s.ttl / 3600)) + ' ساعت' : 'خاموش') }),
    h('span', { class: 'pill', text: 'حجم فایل: ' + nf.format(Math.round((s.file_bytes || 0) / 1024)) + ' کیلوبایت' }),
    h('span', { class: 'pill', title: file, text: 'فایل: ' + (file.split(/[\\/]/).pop() || '—') }));
}
function memoryItem(it) {
  const scopeText = it.scope === 'global' ? 'سراسری' : 'گفتگوی ' + it.chat_id;
  return h('div', { class: 'item' },
    h('div', { class: 'meta' }, h('strong', { text: fmtTs(it.ts) }), h('span', { class: 'pill', text: scopeText }), h('span', { text: 'انقضا: ' + fmtTs(it.expires) })),
    h('strong', { text: it.question || '—' }),
    h('pre', { class: 'mem-answer', text: it.answer || '—' }),
    h('div', { class: 'actions' },
      it.scope === 'user' && h('button', { type: 'button', class: 'ghost small', text: 'نمایش گفتگوی این کاربر', onclick: () => openConversation(it.chat_id) }),
      h('button', { type: 'button', class: 'ghost small danger', text: 'حذف', onclick: (e) => guard(e.currentTarget, async () => {
        if (!(await askConfirm('این پاسخ از حافظه حذف شود؟', { danger: true }))) return;
        await api('DELETE', '/api/answer-memory/' + encodeURIComponent(it.id));
        toast('پاسخ از حافظه حذف شد.');
        await loadMemory();
      }) })));
}
async function loadMemory() {
  const qs = new URLSearchParams({ q: $('#memSearch').value, scope: $('#memScope').value, limit: memState.limit, offset: memState.offset });
  const d = await api('GET', '/api/answer-memory?' + qs);
  renderMemoryStats(d.stats);
  const box = clear($('#memList'));
  if (!d.items.length) box.append(h('p', { class: 'empty', text: 'موردی پیدا نشد.' }));
  for (const it of d.items) box.append(memoryItem(it));
  const from = d.total ? d.offset + 1 : 0, to = Math.min(d.total, d.offset + d.items.length);
  $('#memSummary').textContent = nf.format(d.total) + ' پاسخ مطابق فیلتر';
  $('#memPage').textContent = nf.format(from) + ' تا ' + nf.format(to) + ' از ' + nf.format(d.total);
  $('#memPrev').disabled = d.offset <= 0;
  $('#memNext').disabled = d.offset + d.limit >= d.total;
}
loaders.memory = async () => { memState.offset = 0; await loadMemory(); };
$('#memPrev').addEventListener('click', () => { memState.offset = Math.max(0, memState.offset - memState.limit); guard(null, loadMemory); });
$('#memNext').addEventListener('click', () => { memState.offset += memState.limit; guard(null, loadMemory); });
$('#memSearch').addEventListener('input', () => { clearTimeout(memSearchTimer); memSearchTimer = setTimeout(() => { memState.offset = 0; guard(null, loadMemory); }, 300); });
$('#memScope').addEventListener('change', () => { memState.offset = 0; guard(null, loadMemory); });
$('#memRefresh').addEventListener('click', (e) => guard(e.currentTarget, loadMemory));
$('#memExport').addEventListener('click', (e) => guard(e.currentTarget, async () => {
  await api('POST', '/api/answer-memory/export', {});
  toast('فایل نمود متنی از روی پایگاه داده نوشته شد.');
  await loadMemory();
}));
$('#memClear').addEventListener('click', (e) => guard(e.currentTarget, async () => {
  if (!(await askConfirm('کل حافظهٔ پاسخ‌ها پاک شود؟ پاسخ‌ها دوباره با مدل ساخته می‌شوند و هزینه دارند.', { danger: true, okText: 'پاک کردن' }))) return;
  const r = await api('POST', '/api/answer-memory/clear', {});
  toast(nf.format(r.cleared) + ' پاسخ از حافظه پاک شد.');
  memState.offset = 0; await loadMemory();
}));

/* ---------- گفتگوها (فهرست گفتگوها + ترد پیام‌ها + پروفایل، ادغام لاگ پیام‌ها و فهرست کاربران) ---------- */
const chatState = { offset: 0, limit: 30, total: 0, totalMessages: 0, items: [], blockMap: {}, selected: null };
const filtersQS = () => new URLSearchParams({ q: $('#fq').value, status: $('#fstatus').value, date_from: $('#ffrom').value, date_to: $('#fto').value, support_only: $('#fsupport').getAttribute('aria-pressed') === 'true' ? '1' : '' });
// رنگ ثابت برای هر کاربر (بر پایهٔ شناسه‌اش)؛ همان کاربر همیشه همان رنگ را دارد
const userHue = (id) => { let x = 0; for (const ch of String(id || '')) x = (x * 31 + ch.charCodeAt(0)) % 360; return x; };
const userLabel = (u) => u.user_name || (u.username ? '\u2066@' + u.username + '\u2069' : u.chat_id);
// آیکون‌های گفتگوها (مسیر SVG همان سبک بقیهٔ پنل: خط‌چین ۲۴×۲۴)
const CHAT_ICON = {
  support: 'M4 13v-2a8 8 0 0 1 16 0v2M4 13h3v5H4v-5Zm16 0h-3v5h3v-5Zm-7 5v1a2 2 0 0 1-2 2h-1',
  bot: 'M8 9V7a4 4 0 0 1 8 0v2M6 9h12v9H6V9Zm3 4h.01M15 13h.01M10 17h4',
  shield: 'M12 3 5 6v6c0 4.5 3 7.5 7 9 4-1.5 7-4.5 7-9V6l-7-3Z',
  ban: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18Zm-6.4-3.6 12.8-12.8',
};
function svgIcon(d) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  path.setAttribute('d', d);
  svg.append(path);
  return svg;
}
// کارت «حالت پشتیبان» برای یک کاربر: وضعیت را از فهرست پشتیبان‌ها می‌خواند و با کلید، کاربر را اضافه/حذف می‌کند.
// opts.compact: نمای کوچک برای سربرگ دیالوگ؛ در پروفایل کارتی با توضیح وضعیت و کلید سوئیچ نمایش داده می‌شود.
function makeSupportToggle(chatId, items, opts = {}) {
  const box = h('input', { type: 'checkbox', class: opts.compact ? null : 'switch', 'aria-label': 'حالت پشتیبان برای این کاربر' });
  const note = h('span', { class: opts.compact ? 'hint' : 'support-card-sub' });
  let inList = false;
  const apply = async (list) => {
    const found = (list || (await api('GET', '/api/support/users')).items).find((x) => x.chat_id === String(chatId));
    inList = !!found; box.checked = inList;
    if (typeof opts.onChange === 'function') opts.onChange(inList);  // تگ «با ربات / در دست اپراتور» پروفایل هم‌زمان به‌روز شود
    const src = found ? (found.source === 'manual' ? 'دستی' : 'خودکار پس از ارجاع') : '';
    if (opts.compact) note.textContent = found ? '(' + src + ')' : '';
    else note.textContent = found ? 'پاسخ‌ها توسط کارشناس · ' + src : 'پاسخ خودکار ربات';
  };
  box.addEventListener('change', () => guard(box, async () => {
    if (box.checked && !inList) await api('POST', '/api/support/users', { chat_id: String(chatId), name: '' });
    if (!box.checked && inList) await api('DELETE', '/api/support/users/' + encodeURIComponent(String(chatId)));
    toast(box.checked ? 'حالت پشتیبان فعال شد؛ پیام‌های این کاربر به پشتیبان می‌رود.' : 'حالت پشتیبان خاموش شد.');
    await apply();
    loadChatList(true).catch(() => {});  // فهرست گفتگوها (نشان کارشناس) همان لحظه به‌روز شود
  }));
  apply(items).catch(() => {});
  if (opts.compact) return h('label', { class: 'check support-toggle' }, box, ' حالت پشتیبان ', note);
  return h('label', { class: 'support-card' },
    h('span', { class: 'support-card-icon' }, svgIcon(CHAT_ICON.support)),
    h('span', { class: 'support-card-body' }, h('span', { class: 'support-card-title', text: 'حالت پشتیبان' }), note),
    box);
}
// برچسب شمارندهٔ استفاده از یک پرسش متداول: کل، و تفکیک مستقیم/با مدل
function hitsText(hits) {
  const d = (hits && hits.direct) || 0, m = (hits && hits.model) || 0;
  return 'استفاده: ' + nf.format(d + m) + (d + m ? ' (مستقیم ' + nf.format(d) + ' · با مدل ' + nf.format(m) + ')' : '');
}
// وضعیت فهرست گفتگوها: «در حال بارگذاری» یا خطا به‌جای فهرست خالیِ بی‌توضیح
function showListState(text, kind) {
  clear($('#chatListBody')).append(h('p', { class: 'empty list-state ' + (kind || ''), text }));
}
// فهرست راست: گفتگوها (کاربران) بر پایهٔ آخرین پیام، با همان فیلترهای صفحه
async function loadChatList(keepSelection) {
  const qs = filtersQS(); qs.set('limit', chatState.limit); qs.set('offset', chatState.offset);
  showListState('در حال بارگذاری…');
  let d;
  try { d = await api('GET', '/api/users?' + qs); } catch (err) { showListState('بارگذاری ناموفق بود؛ دوباره تلاش کنید.', 'error'); throw err; }
  chatState.total = d.total; chatState.totalMessages = d.total_messages; chatState.items = d.items;
  chatState.blockMap = Object.fromEntries((await api('GET', '/api/users/blocks')).items.map((b) => [b.chat_id, b]));
  const box = clear($('#chatListBody'));
  if (!d.items.length) box.append(h('p', { class: 'empty', text: 'گفتگویی پیدا نشد.' }));
  let stillThere = false;
  for (const u of d.items) {
    if (chatState.selected === u.chat_id) stillThere = true;
    const isActive = chatState.selected === u.chat_id;
    const row = h('button', { type: 'button', class: 'chat-row' + (isActive ? ' active' : ''), 'data-chat-id': u.chat_id, 'aria-current': isActive ? 'true' : null, onclick: () => switchChat(u.chat_id) },
      h('span', { class: 'chat-row-meta' }, h('strong', { text: userLabel(u) }), h('span', { class: 'preview', text: u.last_question || u.last_answer || '—' })),
      h('span', { class: 'chat-row-end' },
        h('span', { class: 'chat-row-when', text: u.last_ts ? agoChat(Math.max(0, (Date.now() - new Date(u.last_ts).getTime()) / 1000)) : '' }),
        u.in_support ? h('span', { class: 'row-support', title: 'در دست کارشناس', 'aria-label': 'در دست کارشناس' }, svgIcon(CHAT_ICON.support)) : null));
    row.style.setProperty('--u', String(userHue(u.chat_id)));
    box.append(row);
  }
  const from = d.total ? d.offset + 1 : 0, to = Math.min(d.total, d.offset + d.items.length);
  $('#inboxMessages').textContent = nf.format(chatState.totalMessages);
  $('#inboxUsers').textContent = nf.format(chatState.total);
  syncRangeButtons();
  $('#logPage').textContent = nf.format(from) + ' تا ' + nf.format(to) + ' از ' + nf.format(d.total);
  $('#logPrev').disabled = d.offset <= 0; $('#logNext').disabled = d.offset + d.limit >= d.total;
  if (keepSelection && stillThere) { await renderChatProfile(); return; }
  await selectChat(d.items.length ? d.items[0].chat_id : null);
}
loaders.logs = async () => {
  const sel = $('#fstatus'), keep = sel.value, statuses = await api('GET', '/api/logs/statuses');
  clear(sel).append(h('option', { value: '', text: 'همه وضعیت‌ها' }), ...statuses.map((s) => h('option', { value: s, text: s })));
  sel.value = keep; await loadChatList(false);
};
// ── حالت پیمایش ترد: اگر اپراتور به بالای ترد رفته باشد، پیام تازه او را جابه‌جا نمی‌کند ──
const threadView = { stick: true, busy: false };  // stick: کاربر پایین ترد است (اسکرول خودکار روشن)؛ busy: تازه‌سازی پس‌زمینه در جریان است
const isNearBottom = (el) => el.scrollHeight - el.scrollTop - el.clientHeight < 40;
$('#chatThreadBody').addEventListener('scroll', (e) => { threadView.stick = isNearBottom(e.currentTarget); });
// فرستندهٔ هر ردیف: کاربر، ربات (خودکار) یا اپراتور (پاسخ دستی یا پاسخ به ارجاع)
const OPERATOR_ROUTES = ['referral.expert_reply', 'referral.expert_file'];
const clockOf = (d) => toFa(pad(d.getHours()) + ':' + pad(d.getMinutes()));
function userBubble(r, chatId) {
  const image = r.media_src ? h('img', {
    class: 'chat-user-image', src: r.media_src,
    alt: 'تصویر ارسال‌شده توسط کاربر', loading: 'lazy'
  }) : null;
  const caption = r.question && r.question !== '[تصویر]' ? h('div', { class: 'chat-user-caption', text: r.question }) : null;
  const imageAction = r.media_src ? h('div', { class: 'bubble-actions' },
    h('button', {
      type: 'button', class: 'ghost small', text: 'مشاهده تصویر',
      title: 'باز کردن تصویر در تب جدید',
      onclick: () => window.open(r.media_src, '_blank', 'noopener,noreferrer')
    })) : null;
  const b = h('div', { class: 'bubble user' }, image, caption || (!image ? r.question : null), imageAction);
  b.style.setProperty('--u', String(userHue(chatId)));
  return b;
}
function answerBubble(r, who) {
  const extra = r.tok_in != null ? [h('span', { class: 'hint', text: 'توکن: ' + nf.format(r.tok_in) + ' / ' + nf.format(r.tok_out || 0) })] : [];
  const acts = logActions(r, who);
  const head = who === 'operator'
    ? h('small', {}, h('span', { class: 'badge ok', text: 'کارشناس' }), r.answered_by ? ' · ' + r.answered_by : '')
    : h('small', {}, h('span', { class: 'badge ' + statusClass(r.status, r.route), text: (r.status || '').split(' | ')[0] }), r.answered_by ? ' · ' + r.answered_by : '');
  return h('div', { class: 'bubble ' + who }, head, r.answer, (acts.length || extra.length) ? h('div', { class: 'bubble-actions' }, ...acts, ...extra) : null);
}
// هر ردیف گفتگو به‌صورت آیتم‌های «پرسش کاربر» و «پاسخ» تبدیل می‌شود؛ گروه‌بندی جداگانه انجام می‌شود
function threadItems(rows, chatId) {
  const items = [];
  for (const r of rows) {
    if (r.question) items.push({ who: 'user', ts: r.ts, node: userBubble(r, chatId) });
    if (r.answer) {
      const who = OPERATOR_ROUTES.includes(r.route) ? 'operator' : 'bot';
      items.push({ who, ts: r.ts, node: answerBubble(r, who) });
    }
  }
  return items;
}
// نمایش ترد: جداکنندهٔ روز شمسی؛ پیام‌های پیاپی از یک فرستنده در یک گروه و فقط با یک ساعت (ساعت پیام اول گروه)
function renderThreadItems(body, items) {
  let day = null, group = null;
  for (const it of items) {
    const d = it.ts ? new Date(it.ts) : null, valid = !!d && !isNaN(d);
    const dayKey = valid ? d.toDateString() : '';
    if (dayKey !== day) {
      day = dayKey; group = null;
      if (valid) body.append(h('div', { class: 'thread-day', text: fmtTs(d.getTime() / 1000, false) }));
    }
    if (!group || group.who !== it.who) {
      group = { who: it.who, el: h('div', { class: 'msg-group ' + it.who }, valid ? h('time', { class: 'msg-time', datetime: it.ts, text: clockOf(d) }) : null) };
      body.append(group.el);
    }
    group.el.append(it.node);
  }
}
// انتخاب یک گفتگو از فهرست: هایلایت ردیف + ترد پیام‌ها (به آخرین پیام) + پروفایل؛ با opts.focus فرم پاسخ فوکوس می‌گیرد
async function selectChat(chatId, opts = {}) {
  chatState.selected = chatId;
  for (const row of $('#chatListBody').querySelectorAll('.chat-row')) {
    const on = row.dataset.chatId === chatId;
    row.classList.toggle('active', on);
    if (on) row.setAttribute('aria-current', 'true'); else row.removeAttribute('aria-current');
  }
  if (!chatId) {
    clear($('#chatThreadBody')).append(h('p', { class: 'empty chat-empty', text: 'گفتگویی برای نمایش نیست.' }));
    $('#chatReplyForm').hidden = true;
    clear($('#chatProfile'));
    return;
  }
  threadView.stick = true;
  await Promise.all([renderChatThread(chatId, { toBottom: true }), renderChatProfile()]);
  if (opts.focus && !$('#chatReplyForm').hidden) $('#chatReplyText').focus({ preventScroll: true });
}
// کلیک روی یک گفتگوی دیگر: اگر یادداشت این کاربر ذخیره نشده، پیش از جابه‌جایی تأیید گرفته می‌شود
const noteDirty = () => { const t = document.querySelector('#chatProfile .chat-note-text'); return !!t && t.value !== t.dataset.saved; };
async function switchChat(chatId) {
  if (chatId !== chatState.selected && noteDirty() && !(await askConfirm('یادداشت ذخیره‌نشدهٔ این کاربر کنار گذاشته شود؟', { danger: true, okText: 'کنار گذاشتن' }))) return;
  await selectChat(chatId, { focus: true });
}
// ستون وسط: سربرگ وضعیت + ترد پیام‌ها + فرم پاسخ.
// opts.silent: تازه‌سازی پس‌زمینه (بی‌صدا؛ خطا نشان داده نمی‌شود و فرم دست‌نخورده می‌ماند)
// opts.toBottom: به آخرین پیام برو (پس از انتخاب گفتگو یا ارسال)؛ opts.resetForm: پاک‌کردن متن فرم (پیش‌فرض: بله)
let lastThreadChatId = null, lastThreadSig = null;
const threadRowsSig = (rows) => JSON.stringify(rows.map((r) => [r.ts, r.question, r.answer, r.route, r.status, r.answered_by, r.media_file_id]));
let threadImageUrls = [];
async function loadThreadImages(rows, chatId) {
  const imageRows = rows.filter((r) => r.media_file_id);
  const loaded = await Promise.all(imageRows.map(async (r) => {
    try {
      const response = await api('GET', '/api/conversation/' + encodeURIComponent(chatId) + '/image/' + encodeURIComponent(r.id));
      r.media_src = URL.createObjectURL(await response.blob());
      return r.media_src;
    } catch (_) {
      return null;
    }
  }));
  return loaded.filter(Boolean);
}
async function renderChatThread(chatId, opts = {}) {
  const run = async () => {
    const rows = await api('GET', '/api/conversation/' + encodeURIComponent(chatId));
    if (chatState.selected !== chatId) return;  // در این فاصله گفتگوی دیگری انتخاب شده است
    const sig = threadRowsSig(rows);
    if (opts.silent && chatId === lastThreadChatId && sig === lastThreadSig) return;  // تازه‌سازی پس‌زمینه و بدون تغییر: ترد بازسازی نمی‌شود
    lastThreadChatId = chatId; lastThreadSig = sig;
    const body = $('#chatThreadBody');
    const keepTop = body.scrollTop;
    const toBottom = !!opts.toBottom || threadView.stick;
    for (const url of threadImageUrls) URL.revokeObjectURL(url);
    threadImageUrls = await loadThreadImages(rows, chatId);
    clear(body);
    if (!rows.length) body.append(h('p', { class: 'empty', text: 'پیامی ثبت نشده است.' }));
    else renderThreadItems(body, threadItems(rows, chatId));
    body.scrollTop = toBottom ? body.scrollHeight : keepTop;
    threadView.stick = isNearBottom(body);
    const numeric = /^\d+$/.test(String(chatId));
    $('#chatReplyForm').hidden = !numeric;
    $('#chatReplyForm').dataset.chatId = String(chatId);
    if (opts.resetForm !== false) { $('#chatReplyText').value = ''; clearFieldError($('#chatReplyText')); }
  };
  if (!opts.silent) return guard(null, run);
  if (threadView.busy) return;
  threadView.busy = true;
  try { await run(); } catch (_) { /* خطای گذرای شبکه در تازه‌سازی پس‌زمینه پیام مزاحم نمی‌دهد */ }
  finally { threadView.busy = false; }
}
// ترتیب نمایش دسته‌های آمار پاسخ در پنل پروفایل؛ دسته‌های ناشناخته (در آینده) انتهای نمودار می‌آیند
const STATS_CATEGORY_ORDER = ['پاسخ از مدل', 'پاسخ از FAQ', 'پاسخ از حافظه', 'ارجاع به کارشناس', 'پاسخ از کارشناس', 'بی‌ربط', 'محدودیت نرخ'];
const statsRank = (k) => { const i = STATS_CATEGORY_ORDER.indexOf(k); return i < 0 ? STATS_CATEGORY_ORDER.length : i; };
// نمودار میله‌ای سبک (بدون کتابخانه): هر دسته یک ردیف با برچسب، میلهٔ پرشونده نسبت به بیشینه، و عدد
function miniBarChart(byCategory) {
  const entries = Object.entries(byCategory).sort((a, b) => statsRank(a[0]) - statsRank(b[0]) || b[1] - a[1]);
  if (!entries.length) return h('p', { class: 'hint', text: 'هنوز پیامی ثبت نشده است.' });
  const max = Math.max(...entries.map((e) => e[1]));
  return h('div', { class: 'stats-chart' }, ...entries.map(([name, n]) => {
    const fill = h('span', { class: 'stats-bar-fill' });
    fill.style.width = Math.round((n / max) * 100) + '%';  // CSP (style-src 'self') اجازهٔ style درون‌خطی نمی‌دهد؛ از CSSOM استفاده می‌شود
    return h('div', { class: 'stats-row' },
      h('span', { class: 'stats-label', text: name }),
      h('span', { class: 'stats-bar-track' }, fill),
      h('span', { class: 'stats-count', text: nf.format(n) }));
  }));
}
// یادداشت داخلی پشتیبان دربارهٔ این کاربر: فقط در ستون پروفایل (سمت چپ) دیده می‌شود و به کاربر فرستاده نمی‌شود
function noteSection(chatId, note) {
  const wrap = h('div', { class: 'chat-profile-note' }, h('h4', { text: 'یادداشت پشتیبان' }));
  if (note === undefined) {
    wrap.append(h('p', { class: 'hint', text: 'بارگذاری یادداشت ناموفق بود؛ صفحه را دوباره باز کنید.' }));
    return wrap;  // بدون فرم، تا یادداشت موجود با یک متن خالی بازنویسی نشود
  }
  const ta = h('textarea', { class: 'chat-note-text', rows: 4, maxlength: 2000, 'aria-label': 'یادداشت پشتیبان برای این کاربر', placeholder: 'یادداشت داخلی برای پشتیبان‌ها…' });
  ta.value = note.note || '';
  ta.dataset.saved = ta.value;
  const meta = h('p', { class: 'hint note-meta' });
  const setMeta = (updated) => { meta.textContent = updated ? 'آخرین ویرایش: ' + fmtIso(updated) : 'هنوز یادداشتی ثبت نشده است.'; };
  setMeta(note.updated);
  const save = h('button', { type: 'button', class: 'ghost small', text: 'ذخیرهٔ یادداشت' });
  save.addEventListener('click', () => guard(save, async () => {
    const r = await api('PUT', '/api/users/' + encodeURIComponent(chatId) + '/note', { text: ta.value });
    ta.value = r.note; ta.dataset.saved = r.note; setMeta(r.updated);
    toast(r.note ? 'یادداشت ذخیره شد.' : 'یادداشت حذف شد.');
  }));
  wrap.append(ta, meta, h('div', { class: 'actions' }, save));
  return wrap;
}
// ستون چپ: پروفایل کاربرِ گفتگوی انتخاب‌شده. وضعیت‌ها به‌صورت نشان، مشخصات به‌صورت ردیف‌های خاکستری،
// سپس آمار پاسخ‌ها، یادداشت داخلی، کارت حالت پشتیبان و بلاک/رفع بلاک.
const kvRow = (label, value, ltr) => h('div', { class: 'chat-kv-row' }, h('dt', { text: label }), h('dd', { dir: ltr ? 'ltr' : null, text: String(value) }));
async function renderChatProfile() {
  const item = chatState.items.find((u) => u.chat_id === chatState.selected);
  const box = clear($('#chatProfile'));
  if (!item) return;
  const bl = chatState.blockMap[item.chat_id];
  const numericId = /^-?\d+$/.test(String(item.chat_id));
  const [supportItems, userStats, note] = await Promise.all([
    api('GET', '/api/support/users').then((d) => d.items).catch(() => []),
    api('GET', '/api/users/' + encodeURIComponent(item.chat_id) + '/stats').catch(() => ({ by_category: {}, satisfaction: null })),
    numericId ? api('GET', '/api/users/' + encodeURIComponent(item.chat_id) + '/note').catch(() => undefined) : Promise.resolve(null),
  ]);
  const support = supportItems.find((x) => x.chat_id === item.chat_id) || null;
  const statusChip = bl
    ? h('span', { class: 'badge danger', text: bl.permanent ? 'بلاک دائم' : 'بلاک تا ' + bl.until })
    : h('span', { class: 'badge ok', text: 'فعال' });
  const replyChip = support
    ? h('span', { class: 'badge reply-staff' }, svgIcon(CHAT_ICON.support), ' در دست کارشناس')
    : h('span', { class: 'badge reply-bot' }, svgIcon(CHAT_ICON.bot), ' با ربات');
  const staffChip = item.is_staff ? h('span', { class: 'badge ok', text: 'حساب کارشناس' }) : null;
  // کلید «حالت پشتیبان» همین تگ را هم زنده به‌روز می‌کند (بدون رندر دوبارهٔ کل ستون)
  const setReplyChip = (on) => { replyChip.className = on ? 'badge reply-staff' : 'badge reply-bot'; replyChip.replaceChildren(svgIcon(on ? CHAT_ICON.support : CHAT_ICON.bot), document.createTextNode(on ? ' در دست کارشناس' : ' با ربات')); };
  box.append(...[  // filter(Boolean): append(null) در DOM متنِ «null» می‌نویسد؛ المان‌های ناموجود باید حذف شوند
    h('h3', { class: 'chat-profile-name', text: item.user_name || 'کاربر' }),
    item.username ? h('p', { class: 'hint chat-profile-username', text: '\u2066@' + item.username + '\u2069' }) : null,
    h('div', { class: 'chat-chips' }, statusChip, replyChip, staffChip),
    h('dl', { class: 'chat-profile-kv' },
      h('div', { class: 'chat-kv-pair' },
        h('div', { class: 'chat-kv-row' }, h('dt', { text: 'تعداد پیام‌ها' }), h('dd', { text: nf.format(item.conversations) })),
        h('div', { class: 'chat-kv-row' }, h('dt', { text: 'توکن مصرفی' }), h('dd', { text: nf.format(item.tokens) })))),
    h('div', { class: 'chat-profile-stats' }, h('h4', { text: 'آمار پاسخ‌ها' }), miniBarChart(userStats.by_category || {})),
    ratingCard(userStats.satisfaction),
    numericId ? noteSection(item.chat_id, note) : null,
    /^\d+$/.test(item.chat_id) ? makeSupportToggle(item.chat_id, supportItems, { onChange: setReplyChip }) : null,
    blockSection(item, bl)].filter(Boolean));
}

// کارت امتیاز کاربر به ربات (دستور /rate، فقط یک‌بار برای هر کاربر)
const RATING_LABELS = ['خیلی ضعیف', 'ضعیف', 'متوسط', 'خوب', 'عالی'];
function ratingCard(given) {
  const head = h('h4', { text: 'امتیاز کاربر به ربات' });
  if (!given) return h('div', { class: 'chat-rating empty-rating' }, head, h('p', { class: 'hint', text: 'این کاربر هنوز امتیازی ثبت نکرده است (با دستور /rate امتیاز می‌دهد).' }));
  const r = Math.max(1, Math.min(5, Number(given.rating) || 1));
  const tone = r >= 4 ? 'good' : r === 3 ? 'mid' : 'low';
  return h('div', { class: 'chat-rating rating-' + tone },
    head,
    h('div', { class: 'rating-row' },
      h('span', { class: 'rating-stars', role: 'img', 'aria-label': nf.format(r) + ' از ۵', text: '★'.repeat(r) + '☆'.repeat(5 - r) }),
      h('strong', { class: 'rating-num', text: nf.format(r) + ' از ۵' })),
    h('p', { class: 'hint', text: RATING_LABELS[r - 1] + ' · ثبت‌شده در ' + new Date(given.ts * 1000).toLocaleDateString('fa-IR') }));
}

// بلاک/رفع بلاک کاربر. بلاک کردن با کارت تأیید درون‌ستون انجام می‌شود (مدت و دلیل اختیاری همان‌جا)،
// نه با پنجرهٔ پرسش جداگانه؛ رفع بلاک مستقیم است.
function blockSection(item, bl) {
  const wrap = h('div', { class: 'block-box' });
  const showTrigger = () => {
    clear(wrap);
    if (bl) {
      wrap.append(h('button', { type: 'button', class: 'block-btn ghost', onclick: (e) => guard(e.currentTarget, async () => {
        await api('DELETE', '/api/users/' + encodeURIComponent(item.chat_id) + '/block');
        toast('بلاک کاربر برداشته شد.'); await loadChatList(true);
      }) }, svgIcon(CHAT_ICON.shield), ' رفع بلاک کاربر'));
    } else {
      wrap.append(h('button', { type: 'button', class: 'block-btn danger', onclick: () => showConfirm() }, svgIcon(CHAT_ICON.ban), ' بلاک کردن کاربر'));
    }
  };
  const showConfirm = () => { clear(wrap).append(blockConfirmCard(item, showTrigger)); };
  showTrigger();
  return wrap;
}
// کارت تأیید بلاک: مدت (پیش‌فرض ۲۴ ساعت یا دائم) و دلیل اختیاری؛ با «انصراف» به دکمهٔ اصلی برمی‌گردد
const BLOCK_DURATIONS = [['60', '۱ ساعت'], ['1440', '۲۴ ساعت'], ['10080', '۷ روز'], ['perm', 'دائم']];
function blockConfirmCard(item, onCancel) {
  const sel = h('select', { id: 'blockDuration', 'aria-label': 'مدت بلاک' }, ...BLOCK_DURATIONS.map(([v, t]) => h('option', { value: v, text: t })));
  sel.value = '1440';
  const reason = h('input', { id: 'blockReason', type: 'text', maxlength: '200', placeholder: 'مثلاً: ارسال پیام‌های تکراری', autocomplete: 'off' });
  const ok = h('button', { type: 'button', class: 'danger-fill small', text: 'بله، بلاک شود' });
  const cancel = h('button', { type: 'button', class: 'ghost small', text: 'انصراف', onclick: onCancel });
  ok.addEventListener('click', () => guard(ok, async () => {
    const body = sel.value === 'perm' ? { mode: 'perm' } : { mode: 'temp', minutes: Number(sel.value) };
    body.reason = reason.value.trim();
    await api('POST', '/api/users/' + encodeURIComponent(item.chat_id) + '/block', body);
    toast(sel.value === 'perm' ? 'کاربر بلاک دائم شد.' : 'کاربر برای مدت انتخابی بلاک شد.');
    await loadChatList(true);
  }));
  return h('div', { class: 'block-confirm', role: 'group', 'aria-label': 'تأیید بلاک کاربر' },
    h('p', {}, 'کاربر ', h('b', { text: item.user_name || item.chat_id }), ' دیگر نمی‌تواند به ربات پیام دهد. ادامه می‌دهید؟'),
    h('label', { for: 'blockDuration' }, 'مدت بلاک'), sel,
    h('label', { for: 'blockReason' }, 'دلیل (اختیاری؛ همین متن برای کاربر نمایش داده می‌شود)'), reason,
    h('div', { class: 'actions' }, cancel, ok));
}

/* ---------- تقویم جلالی برای فیلدهای تاریخ ---------- */
const J_MONTHS = ['فروردین', 'اردیبهشت', 'خرداد', 'تیر', 'مرداد', 'شهریور', 'مهر', 'آبان', 'آذر', 'دی', 'بهمن', 'اسفند'];
const J_WEEK = ['ش', 'ی', 'د', 'س', 'چ', 'پ', 'ج'];
function jMonthLength(jy, jm) {
  if (jm <= 6) return 31;
  if (jm <= 11) return 30;
  const [gy, gm, gd] = toGregorian(jy, 12, 30), back = toJalali(gy, gm, gd);
  return back[0] === jy && back[1] === 12 && back[2] === 30 ? 30 : 29;
}
function parseJalali(text) {
  const m = /^\s*(\d{4})\s*[\/\-.]\s*(\d{1,2})\s*[\/\-.]\s*(\d{1,2})\s*$/.exec(toEn(text || ''));
  if (!m) return null;
  const y = +m[1], mo = +m[2], d = +m[3];
  return mo >= 1 && mo <= 12 && d >= 1 && d <= jMonthLength(y, mo) ? [y, mo, d] : null;
}
const fmtJalali = (y, m, d) => toFa(y + '/' + pad(m) + '/' + pad(d));
const openCals = new Set();
function attachJalaliPicker(input) {
  const wrap = input.parentElement, pop = h('div', { class: 'jcal', hidden: true, role: 'dialog', 'aria-label': 'تقویم شمسی' });
  wrap.append(pop);
  let view = [0, 0];
  const today = () => { const n = new Date(); return toJalali(n.getFullYear(), n.getMonth() + 1, n.getDate()); };
  const close = () => { pop.hidden = true; openCals.delete(close); };
  const choose = (y, m, d) => { input.value = fmtJalali(y, m, d); input.dispatchEvent(new Event('change', { bubbles: true })); close(); };
  const shift = (delta) => { let y = view[0], m = view[1] + delta; while (m > 12) { m -= 12; y++; } while (m < 1) { m += 12; y--; } view = [y, m]; render(); };
  function render() {
    const [vy, vm] = view, sel = parseJalali(input.value), now = today(), len = jMonthLength(vy, vm);
    const [gy, gm, gd] = toGregorian(vy, vm, 1), offset = (new Date(gy, gm - 1, gd).getDay() + 1) % 7;  // شنبه = ۰
    clear(pop);
    pop.append(h('div', { class: 'jcal-head' },
      h('button', { type: 'button', class: 'ghost small', 'aria-label': 'سال قبل', text: '«', onclick: () => shift(-12) }),
      h('button', { type: 'button', class: 'ghost small', 'aria-label': 'ماه قبل', text: '‹', onclick: () => shift(-1) }),
      h('strong', { text: J_MONTHS[vm - 1] + ' ' + toFa(vy) }),
      h('button', { type: 'button', class: 'ghost small', 'aria-label': 'ماه بعد', text: '›', onclick: () => shift(1) }),
      h('button', { type: 'button', class: 'ghost small', 'aria-label': 'سال بعد', text: '»', onclick: () => shift(12) })));
    const grid = h('div', { class: 'jcal-grid' }, J_WEEK.map((w) => h('span', { class: 'jcal-wd', text: w })));
    for (let i = 0; i < offset; i++) grid.append(h('span'));
    for (let d = 1; d <= len; d++) {
      const isSel = sel && sel[0] === vy && sel[1] === vm && sel[2] === d, isToday = now[0] === vy && now[1] === vm && now[2] === d;
      grid.append(h('button', { type: 'button', class: 'jcal-day' + (isSel ? ' sel' : '') + (isToday ? ' today' : ''), 'aria-pressed': isSel ? 'true' : 'false', text: toFa(d), onclick: () => choose(vy, vm, d) }));
    }
    pop.append(grid, h('div', { class: 'jcal-foot' },
      h('button', { type: 'button', class: 'ghost small', text: 'امروز', onclick: () => choose(now[0], now[1], now[2]) }),
      h('button', { type: 'button', class: 'ghost small', text: 'پاک‌کردن', onclick: () => { input.value = ''; input.dispatchEvent(new Event('change', { bubbles: true })); close(); } })));
  }
  const open = () => {
    for (const c of [...openCals]) if (c !== close) c();
    const base = parseJalali(input.value) || today(); view = [base[0], base[1]];
    render(); pop.hidden = false; openCals.add(close);
  };
  input.addEventListener('focus', open);
  input.addEventListener('click', () => { if (pop.hidden) open(); });
  input.addEventListener('input', () => { if (!pop.hidden && parseJalali(input.value)) { const p = parseJalali(input.value); view = [p[0], p[1]]; render(); } });
  input.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(); });
  document.addEventListener('mousedown', (e) => { if (!pop.hidden && !wrap.contains(e.target)) close(); });
  wrap.addEventListener('focusout', (e) => { if (!pop.hidden && e.relatedTarget && !wrap.contains(e.relatedTarget)) close(); });
}
attachJalaliPicker($('#ffrom')); attachJalaliPicker($('#fto'));
// فیلترهای فهرست گفتگوها: هر تغییر فهرست را از ابتدا می‌خواند؛ جست‌وجوی متنی کمی صبر می‌کند تا هر حرف درخواست نفرستد
let rangeCustomOn = false;
// فیلدهای تاریخ فقط وقتی «بازه دلخواه» فعال است دیده می‌شوند؛ در بازه‌های آماده مقدار در پس‌زمینه ست می‌شود
function setCustomDateVisible(on) { $('#ffromWrap').hidden = !on; $('#ftoWrap').hidden = !on; $('#dateSep').hidden = !on; }
const applyChatFilters = () => { chatState.offset = 0; chatState.selected = null; return guard(null, () => loadChatList(false)); };
// دکمه‌های بازه: اگر تاریخ‌ها با یک بازهٔ آماده برابر باشند همان دکمه فعال نشان داده می‌شود
function syncRangeButtons() {
  const cur = toEn($('#ffrom').value).trim() + '|' + toEn($('#fto').value).trim();
  const today = toEn(todayJalali()), week = toEn(todayJalali(-6));
  const on = { rangeToday: cur === today + '|' + today, range7: cur === week + '|' + today, rangeCustom: rangeCustomOn || (cur !== '|' && cur !== today + '|' + today && cur !== week + '|' + today) };
  for (const id of Object.keys(on)) $('#' + id).setAttribute('aria-pressed', on[id] ? 'true' : 'false');
  setCustomDateVisible(on.rangeCustom);
}
let chatSearchTimer = null;
$('#logFilters').addEventListener('submit', (e) => { e.preventDefault(); clearTimeout(chatSearchTimer); applyChatFilters(); });
$('#fq').addEventListener('input', () => { clearTimeout(chatSearchTimer); chatSearchTimer = setTimeout(applyChatFilters, 350); });
$('#fstatus').addEventListener('change', applyChatFilters);
$('#fsupport').addEventListener('click', () => { const on = $('#fsupport').getAttribute('aria-pressed') === 'true'; $('#fsupport').setAttribute('aria-pressed', on ? 'false' : 'true'); applyChatFilters(); });
$('#ffrom').addEventListener('change', () => { rangeCustomOn = false; applyChatFilters(); });
$('#fto').addEventListener('change', () => { rangeCustomOn = false; applyChatFilters(); });
$('#rangeToday').addEventListener('click', () => {
  rangeCustomOn = false;
  const wasOn = $('#rangeToday').getAttribute('aria-pressed') === 'true';  // کلیک دوباره = خاموش‌کردن فیلتر و جست‌وجو بدون تاریخ
  $('#ffrom').value = wasOn ? '' : todayJalali();
  $('#fto').value = wasOn ? '' : todayJalali();
  applyChatFilters();
});
$('#range7').addEventListener('click', () => {
  rangeCustomOn = false;
  const wasOn = $('#range7').getAttribute('aria-pressed') === 'true';  // کلیک دوباره = خاموش‌کردن فیلتر و جست‌وجو بدون تاریخ
  $('#ffrom').value = wasOn ? '' : todayJalali(-6);
  $('#fto').value = wasOn ? '' : todayJalali();
  applyChatFilters();
});
$('#rangeCustom').addEventListener('click', () => { rangeCustomOn = true; syncRangeButtons(); $('#ffrom').focus(); });  // فوکوس، تقویم شمسی را باز می‌کند
$('#logRefresh').addEventListener('click', (e) => guard(e.currentTarget, () => loadChatList(true)));
$('#logPrev').addEventListener('click', () => { chatState.offset = Math.max(0, chatState.offset - chatState.limit); chatState.selected = null; guard(null, () => loadChatList(false)); });
$('#logNext').addEventListener('click', () => { chatState.offset += chatState.limit; chatState.selected = null; guard(null, () => loadChatList(false)); });
$('#chatReplyForm').addEventListener('submit', (e) => {
  e.preventDefault();
  guard($('#chatReplySend'), async () => {
    const chat = $('#chatReplyForm').dataset.chatId;
    clearFieldError($('#chatReplyText'));
    const text = $('#chatReplyText').value.trim();
    if (!text) return setFieldError($('#chatReplyText'), 'متن پاسخ را وارد کنید.');
    const sent = await api('POST', '/api/users/' + encodeURIComponent(chat) + '/message', { text });
    toast(sent.released ? 'پیام ارسال شد؛ کاربر به حالت پاسخ خودکار ربات برگشت.' : 'پیام به کاربر ارسال شد.');
    refreshHealth();  // شمارندهٔ منتظر کارشناس منو و داشبورد همان لحظه به‌روز شود (پیش از بازسازی صفحه، تا خطای نمایش جلویش را نگیرد)
    await renderChatThread(chat, { toBottom: true });
    await loadChatList(true);
  });
});
// ارسال فایل برای کاربر از صفحه گفتگوها؛ متن کادر پیام (اگر باشد) به‌عنوان توضیح فایل می‌رود
const FILE_UI_MAX = 15 * 1024 * 1024;
function readFileBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(',')[1] || '');
    reader.onerror = () => reject(new Error('خواندن فایل ناموفق بود.'));
    reader.readAsDataURL(file);
  });
}
$('#chatAttach').addEventListener('click', () => $('#chatFileInput').click());
$('#chatFileInput').addEventListener('change', (e) => {
  const input = e.currentTarget;
  const file = input.files && input.files[0];
  input.value = '';
  if (!file) return;
  const chat = chatState.selected;
  if (!chat) { toast('ابتدا یک گفتگو را انتخاب کنید.'); return; }
  if (file.size > FILE_UI_MAX) { toast('حجم فایل بیش از ۱۵ مگابایت است.'); return; }
  guard($('#chatAttach'), async () => {
    const data = await readFileBase64(file);
    const text = $('#chatReplyText').value.trim();
    const sentFile = await api('POST', '/api/users/' + encodeURIComponent(chat) + '/file', { filename: file.name, data, text });
    $('#chatReplyText').value = '';
    toast(sentFile.released ? 'فایل ارسال شد؛ کاربر به حالت پاسخ خودکار ربات برگشت.' : 'فایل برای کاربر ارسال شد.');
    refreshHealth();
    await renderChatThread(chat, { toBottom: true });
    await loadChatList(true);
  });
});

$('#chatReplyImprove').addEventListener('click', () => {
  clearFieldError($('#chatReplyText'));
  if (!$('#chatReplyText').value.trim()) return setFieldError($('#chatReplyText'), 'ابتدا متن پاسخ را بنویسید.');
  const btn = $('#chatReplyImprove');
  guard(btn, () => withBusy(btn, 'در حال بهبود…', async () => {
    const r = await api('POST', '/api/reply/improve', { text: $('#chatReplyText').value });
    $('#chatReplyText').value = r.text;
    toast('متن بهبود یافت؛ قبل از ارسال بازبینی کنید.');
  }));
});
$('#logExport').addEventListener('click', () => guard($('#logExport'), async () => {
  const res = await api('GET', '/api/logs.csv?' + filtersQS()), blob = await res.blob();
  const a = h('a', { href: URL.createObjectURL(blob), download: 'chat_history.csv' }); document.body.append(a); a.click(); a.remove();
}));

/* ---------- میانبرهای اصلاح در لاگ ---------- */
const logRouteName = (code) => (ROUTE_META[code] && ROUTE_META[code].label) || code;  // برچسب از رجیستری مسیرها (بی‌نیاز از بخش آزمون)
// هر پاسخ گفتگو: «ساخت پرسش متداول» از همان پرسش و پاسخ؛ برای پاسخ‌های FAQ و پاسخ آماده، میانبر ویرایش همان مورد.
function logActions(r, who) {
  const out = [];
  if (r.question) out.push(h('button', { type: 'button', class: 'ghost small', text: 'ساخت پرسش متداول', onclick: (e) => guard(e.currentTarget, () => openFaqFromExchange(r.question, r.answer)) }));
  if (r.route === 'faq.direct') out.push(h('button', { type: 'button', class: 'ghost small', text: 'اصلاح پرسش متداول این پاسخ', onclick: (e) => guard(e.currentTarget, () => fixLoggedFaq(r)) }));
  if (r.route === 'faq.custom') out.push(h('button', { type: 'button', class: 'ghost small', text: 'اصلاح پاسخ آماده این پاسخ', onclick: (e) => guard(e.currentTarget, () => fixLoggedCustom(r)) }));
  if (who === 'bot' && r.question) out.push(h('button', { type: 'button', class: 'ghost small', text: 'اصلاح مسیر', title: 'این پیام را در «آزمایش پیام» باز می‌کند تا مسیر درست را ثبت کنید', onclick: (e) => guard(e.currentTarget, () => openRouteFixFromExchange(r.question)) }));
  return out;
}
// پرسش کاربر و پاسخ همین گفتگو در فرم «پرسش متداول» جدید قرار می‌گیرد؛ قبل از ذخیره بازبینی می‌شود
// همین پیام کاربر را در «آزمایش پیام» باز و بلافاصله بررسی می‌کند تا مسیر درست از همان‌جا ثبت شود
async function openRouteFixFromExchange(question) {
  await showSection('tester');
  $('#testText').value = String(question || '').slice(0, 1000);
  $('#testBtn').click();
}
async function openFaqFromExchange(question, answer) {
  await showSection('faqs');
  faqReset();
  $('#faqQ').value = String(question).slice(0, 500);
  $('#faqA').value = String(answer || '').slice(0, 4000);
  toast('پرسش و پاسخ این گفتگو در فرم قرار گرفت؛ قبل از ذخیره بازبینی کنید.');
  $('#faqA').focus();
}
// پرسش متداولِ امروزیِ این پیام را پیدا می‌کند (با آزمایش بدون اثر)؛ اگر تغییر کرده باشد، با متن پاسخ ثبت‌شده تطبیق می‌دهد
async function fixLoggedFaq(r) {
  const [panel, kb] = await Promise.all([api('GET', '/api/faqs'), api('GET', '/api/faqs/kb')]);
  const all = [...panel.map((f) => ({ f, kind: 'panel' })), ...kb.map((f) => ({ f, kind: 'kb' }))];
  let target = null, drift = '';
  if (r.question) {
    const now = await api('POST', '/api/dryrun', { text: r.question, chat_active: false });
    if (now.code === 'faq.direct' && now.faq) target = all.find((x) => x.f.question === now.faq) || null;
    else if (now.code) drift = logRouteName(now.code);
  }
  if (!target) target = all.find((x) => (x.f.answer || '').trim() === (r.answer || '').trim()) || null;
  if (!target) throw new Error('پرسش متداولی با همین پاسخ پیدا نشد؛ شاید متن آن بعد از این پاسخ تغییر کرده است. با «بررسی در آزمایش پیام» مسیر فعلی را ببینید.');
  if (drift) toast('این پیام الان به مسیر «' + drift + '» می‌رود؛ پرسش متداولی که پاسخ ثبت‌شده را داده بود باز شد.');
  await showSection('faqs');
  faqEdit(target.f, target.kind);
}
// پاسخ آمادهٔ سفارشیِ این پیام را در پنل «پاسخ‌های پیش‌فرض» پیدا و مستقیم در حالت ویرایش باز می‌کند
async function fixLoggedCustom(r) {
  let text = (r.answer || '').trim(), drift = '';
  if (r.question) {
    const now = await api('POST', '/api/dryrun', { text: r.question, chat_active: false });
    if (now.code === 'faq.custom' && now.answer) text = now.answer.trim();
    else if (now.code) drift = logRouteName(now.code);
  }
  await showSection('replies');
  replyTab = 'all'; $('#replySearch').value = ''; replyApplyFilter();
  const isUserCard = (c) => [...c.querySelectorAll('.reply-actions button')].some((b) => b.textContent.trim() === 'حذف' && !b.hidden);
  const card = [...document.querySelectorAll('#replyList .reply-card')].find((c) => c.querySelector('textarea').value.trim() === text && isUserCard(c));
  if (!card) throw new Error('این پاسخ آماده دیگر پیدا نشد؛ شاید حذف شده یا متنش تغییر کرده است.');
  if (drift) toast('این پیام الان به مسیر «' + drift + '» می‌رود؛ پاسخ آمادهٔ ثبت‌شده باز شد.');
  card.scrollIntoView({ behavior: 'smooth', block: 'center' });
  [...card.querySelectorAll('.reply-actions button')].find((b) => b.textContent.trim() === 'ویرایش').click();
}

/* ---------- نمایش گفتگو ---------- */
async function openConversation(chatId) {
  await guard(null, async () => {
    const rows = await api('GET', '/api/conversation/' + encodeURIComponent(chatId)), body = clear($('#convBody'));
    $('#convTitle').textContent = 'گفتگوی ' + chatId;
    const slot = clear($('#convSupportSlot'));
    if (/^\d+$/.test(String(chatId))) slot.append(makeSupportToggle(chatId, undefined, { compact: true }));
    if (!rows.length) body.append(h('p', { class: 'empty', text: 'پیامی ثبت نشده است.' }));
    for (const r of rows) {
      if (r.question) { const b = h('div', { class: 'bubble user' }, h('small', { text: fmtIso(r.ts) }), r.question); b.style.setProperty('--u', String(userHue(chatId))); body.append(b); }
      if (r.answer) body.append(h('div', { class: 'bubble bot' }, h('small', { text: r.status }), r.answer));
    }
    $('#convDialog').showModal(); body.scrollTop = body.scrollHeight;
  });
}
$('#convClose').addEventListener('click', () => $('#convDialog').close());

/* ---------- پوسته ---------- */
const root = document.documentElement;
/* تم پیش از رندر توسط theme-boot.js انتخاب شده است؛ این‌جا فقط تم ذخیره‌شدهٔ کاربر (در صورت وجود) اعمال می‌شود */
try { const saved = localStorage.getItem('admin-theme'); if (saved === 'light' || saved === 'dark') root.dataset.theme = saved; } catch (_) { /* theme-boot انتخاب کرده است */ }
$('#themeBtn').addEventListener('click', () => { root.dataset.theme = root.dataset.theme === 'light' ? 'dark' : 'light'; try { localStorage.setItem('admin-theme', root.dataset.theme); } catch (_) { /* نادیده */ } });

/* ---------- میان‌بر جست‌وجو (Ctrl+K یا Ctrl+/) ----------
   فیلد جست‌وجوی بخش فعال را فوکوس می‌کند؛ جست‌وجو در موبایل و برای کاربر کیبورد هم در دسترس کامل است. */
const SEARCH_FIELDS = { referrals: '#ticketQ', faqs: '#faqSearch', replies: '#replySearch', memory: '#memSearch', logs: '#fq', irrelevant: '#irrQ' };
for (const sel of Object.values(SEARCH_FIELDS)) { const el = $(sel); if (el) el.title = 'جست‌وجو — میان‌بر: Ctrl+K'; }
window.addEventListener('keydown', (e) => {
  if (!(e.ctrlKey || e.metaKey) || e.altKey || e.shiftKey) return;
  if (e.key !== 'k' && e.key !== 'K' && e.key !== '/') return;
  const sel = SEARCH_FIELDS[current];
  if (!sel) return;
  const sec = $('#sec-' + current), input = $(sel);
  if (!input || !sec || sec.hidden || input.disabled || input.closest('[hidden]')) return;
  e.preventDefault();
  input.focus(); input.select();
});

/* ---------- شروع ---------- */
/* ---------- بلاک کاربر (از پنل پروفایل در صفحهٔ گفتگوها) ---------- */
loaders.send = async () => {
  const d = await api('GET', '/api/users?limit=1');
  $('#bcRecipients').textContent = 'گیرندگان: ' + nf.format(d.total) + ' کاربر';
};
$('#bcSend').addEventListener('click', (e) => guard(e.currentTarget, async () => {
  const text = $('#bcText').value.trim();
  if (!text) throw new Error('متن پیام نباید خالی باشد.');
  const first = await api('POST', '/api/send/broadcast', { text });
  if (!(await askConfirm('این پیام برای ' + nf.format(first.recipients) + ' کاربر ارسال می‌شود و قابل بازگشت نیست.\n\n«' + text.slice(0, 160) + (text.length > 160 ? '…' : '') + '»\n\nادامه می‌دهید؟', { title: 'ارسال همگانی', danger: true, okText: 'ارسال' }))) return;
  const typed = toEn((await askPrompt('برای تأیید نهایی، تعداد گیرندگان را دقیقاً بنویسید (' + nf.format(first.recipients) + '):', { title: 'ارسال همگانی', label: 'تعداد گیرندگان', okText: 'تأیید' })) || '').trim();
  if (typed !== String(first.recipients)) throw new Error('تعداد وارد‌شده با تعداد گیرندگان یکی نیست؛ ارسال انجام نشد.');
  const r = await api('POST', '/api/send/broadcast', { text, confirm_token: first.token });
  $('#bcText').value = '';
  toast('پیام برای ' + nf.format(r.recipients) + ' کاربر در صف ارسال قرار گرفت.');
}));
$('#pvSend').addEventListener('click', (e) => guard(e.currentTarget, async () => {
  const chat_id = toEn($('#pvChat').value.trim()), text = $('#pvText').value.trim();
  if (!/^\d{1,20}$/.test(chat_id)) throw new Error('چت آی‌دی باید فقط عدد باشد.');
  if (!text) throw new Error('متن پیام نباید خالی باشد.');
  await api('POST', '/api/send/private', { chat_id, text });
  $('#pvText').value = '';
  toast('پیام ارسال شد.');
}));


/* ---------- پرسش‌های بی‌پاسخ ---------- */
const UN_KINDS = { low_confidence: ['جزئیات بیشتر خواسته شد', 'warn'], referral: ['ارجاع به کارشناس', 'danger'], model_low: ['پاسخ مدل با اطمینان پایین', 'info'] };
loaders.unanswered = async () => {
  const d = await api('GET', '/api/unanswered?days=' + $('#unDays').value + ($('#unRef').checked ? '&referrals=1' : ''));
  const list = clear($('#unList'));
  $('#unSummary').textContent = d.total ? nf.format(d.total) + ' گروه پرسش مشابه' + (d.total > d.items.length ? ' (نمایش ' + nf.format(d.items.length) + ' مورد پرتکرارتر)' : '') : '';
  if (!d.items.length) { list.append(h('p', { class: 'empty', text: 'خلأ دانشی در این بازه نیست. 🎉' })); return; }
  for (const g of d.items) {
    const q = h('input', { type: 'text', value: g.question.split('\n')[0].slice(0, 300), 'aria-label': 'پرسش' });
    const a = h('textarea', { rows: 4, placeholder: 'پاسخ قطعی و کوتاه', 'aria-label': 'پاسخ' });
    const al = h('textarea', { rows: 2, placeholder: 'عبارت‌های مشابه برای FAQ (هر خط یکی، اختیاری)', 'aria-label': 'عبارت‌های مشابه' });
    const need = () => { if (!q.value.trim() || !a.value.trim()) throw new Error('پرسش و پاسخ را کامل کنید.'); };
    const send = h('button', { type: 'button', class: 'primary', text: g.users > 1 ? 'ارسال پاسخ به کاربران (' + nf.format(g.users) + ')' : 'ارسال پاسخ به کاربر', onclick: () => guard(send, async () => {
      if (!a.value.trim()) throw new Error('متن پاسخ را بنویسید.');
      if (!(await askConfirm('این پاسخ برای ' + nf.format(g.users) + ' کاربر ارسال می‌شود و ارجاع باز آن‌ها بسته می‌شود. ادامه می‌دهید؟', { danger: true, okText: 'ارسال' }))) return;
      const r = await api('POST', '/api/unanswered/send', { key: g.key, text: a.value, days: Number($('#unDays').value), referrals: $('#unRef').checked });
      toast('پاسخ برای ' + nf.format(r.sent) + ' کاربر ارسال شد' + (r.failed ? ' (' + nf.format(r.failed) + ' ناموفق)' : '') + '. برای پاسخ خودکار دفعهٔ بعد، آن را به FAQ هم اضافه کنید.');
    }) });
    const toFaq = h('button', { type: 'button', class: 'ghost', text: 'تبدیل به FAQ', onclick: () => guard(toFaq, async () => {
      need(); await api('POST', '/api/unanswered/faq', { key: g.key, question: q.value, answer: a.value, aliases: al.value.split('\n') });
      toast('به پرسش‌های متداول اضافه شد.'); await loaders.unanswered();
    }) });
    const form = h('div', { class: 'un-form', hidden: true }, q, a, al, h('div', { class: 'actions' }, send, toFaq));
    const open = h('button', { type: 'button', class: 'ghost small', text: 'پاسخ‌دادن', onclick: () => { form.hidden = !form.hidden; if (!form.hidden) a.focus(); } });
    const skip = h('button', { type: 'button', class: 'ghost small', text: 'نادیده‌گرفتن', onclick: () => guard(skip, async () => { await api('POST', '/api/unanswered/dismiss', { key: g.key }); await loaders.unanswered(); }) });
    const kinds = h('div', { class: 'kinds' }, Object.entries(g.kinds).map(([k, n]) => h('span', { class: 'badge ' + UN_KINDS[k][1], text: UN_KINDS[k][0] + ' ×' + nf.format(n) })));
    list.append(h('div', { class: 'item un-item' },
      h('div', { class: 'meta', text: nf.format(g.count) + ' بار · ' + nf.format(g.users) + ' کاربر · آخرین: ' + fmtIso(g.last) }),
      h('div', { class: 'q', text: g.question }), kinds, h('div', { class: 'actions' }, open, skip), form));
  }
};
$('#unDays').addEventListener('change', () => guard(null, loaders.unanswered));
$('#unRef').addEventListener('change', () => guard(null, loaders.unanswered));

/* ---------- هزینه و مصرف ---------- */
const LEVEL_LABELS = { high: 'بالا', medium: 'متوسط', low: 'پایین', full: 'کل مستندات', unknown: 'نامشخص (لاگ قدیمی)' };
const nf4 = new Intl.NumberFormat('fa-IR', { maximumFractionDigits: 4 });
loaders.cost = async () => {
  const c = await api('GET', '/api/cost?days=' + $('#costDays').value);
  const money = (v) => (v == null ? '—' : nf4.format(v) + ' ' + c.unit);
  const t = c.totals;
  const cards = clear($('#costCards'));
  for (const [label, value, note] of [
    ['فراخوانی مدل', nf.format(t.calls), 'در بازهٔ انتخابی'],
    ['توکن ورودی', nf.format(t.tok_in), 'میانگین: ' + nf.format(t.calls ? Math.round(t.tok_in / t.calls) : 0)],
    ['توکن خروجی', nf.format(t.tok_out), 'میانگین: ' + nf.format(t.calls ? Math.round(t.tok_out / t.calls) : 0)],
    ['هزینهٔ تخمینی', money(t.cost), c.priced ? 'هر فراخوانی: ' + money(t.cost_per_call) : ''],
  ]) cards.append(h('div', { class: 'stat' }, h('span', { text: label }), h('strong', { text: value }), h('small', { text: note })));
  $('#costNote').textContent = c.priced ? '' : 'قیمت مدل ثبت نشده است؛ برای دیدن هزینه، در «بازیابی و مدل» قیمت هر یک میلیون توکن را وارد کنید.';

  const bars = clear($('#costDayBars'));
  if (!c.by_day.length) bars.append(h('p', { class: 'empty', text: 'دادهٔ مصرفی در این بازه نیست.' }));
  const max = Math.max(1, ...c.by_day.map((d) => d.tok_in + d.tok_out));
  for (const d of c.by_day) {
    const fill = h('div', { class: 'fill' }); fill.style.width = Math.max(2, Math.round(100 * (d.tok_in + d.tok_out) / max)) + '%';
    bars.append(h('div', { class: 'bar', title: 'ورودی ' + nf.format(d.tok_in) + ' · خروجی ' + nf.format(d.tok_out) + (d.cost != null ? ' · ' + money(d.cost) : '') },
      h('span', { text: fmtTs(new Date(d.key + 'T12:00:00').getTime() / 1000, false) }), h('div', { class: 'track' }, fill), h('span', { text: nf.format(d.tok_in + d.tok_out) })));
  }
  const fill = (tbl, rows) => { const tb = clear($('#' + tbl + ' tbody')); rows.forEach((r) => tb.append(h('tr', {}, r.map((x, i) => h('td', { class: i ? 'num' : '', text: x }))))); if (!rows.length) tb.append(h('tr', {}, h('td', { colspan: 4, class: 'empty', text: 'داده‌ای نیست.' }))); };
  fill('costRouteTable', c.by_route.map((r) => [GROUP_LABELS[r.key] || r.key, nf.format(r.messages), nf.format(r.calls), money(r.cost)]));
  fill('costLevelTable', c.by_level.map((r) => [LEVEL_LABELS[r.level] || r.level, nf.format(r.calls), nf.format(r.avg_in), money(r.cost)]));

  const sv = c.savings, box = clear($('#costSavings'));
  for (const [label, value, note] of [
    ['اگر کل مستندات ارسال می‌شد', '≈ ' + nf.format(sv.full_prompt_tokens) + ' توکن', 'ورودی هر درخواست'],
    ['میانگین ورودی واقعی', nf.format(sv.avg_prompt_tokens) + ' توکن', 'با ارسال بخش مرتبط'],
    ['صرفهٔ ارسال بخش مرتبط', nf.format(sv.context_tokens) + ' توکن', c.priced ? 'حدود ' + money(sv.context_cost) : ''],
    ['پاسخ بدون مدل (FAQ و حافظه)', nf.format(sv.free_answers) + ' پیام', c.priced ? 'حدود ' + money(sv.free_cost) + ' صرفه' : ''],
  ]) box.append(h('div', { class: 'technical-item' }, h('span', { text: label }), h('strong', { text: value }), note ? h('small', { class: 'hint', text: note }) : null));
};
$('#costDays').addEventListener('change', () => guard(null, loaders.cost));

/* ---------- تنظیمات بازیابی و مدل ---------- */
const TUNE_GROUPS = [
  ['بازیابی مستندات', [
    ['chunk_min_score', 'حداقل امتیاز بازیابی', 'number', 0, 100, 0.1, 'کمتر از این = اطمینان پایین (فقط بخش عمومی؛ کل مستندات هرگز ارسال نمی‌شود).'],
    ['chunk_high_score', 'امتیاز اطمینان بالا', 'number', 0, 100, 0.1, 'بین دو آستانه = اطمینان متوسط (یک چانک بیشتر).'],
    ['chunk_top_k', 'حداکثر چانک', 'number', 1, 10, 1, 'تعداد بخش‌های مرتبط در پرامپت.'],
    ['chunk_rel_cutoff', 'برش نسبی چانک‌ها', 'number', 0, 1, 0.05, 'چانک‌های ضعیف‌تر از این نسبت به بهترین حذف می‌شوند.'],
    ['intro_max', 'حداکثر «معرفی سرویس»', 'number', 0, 5, 1, 'آدرس و نام متدها کنار چانک‌ها.'],
    ['passage_chars', 'طول پاراگراف (کاراکتر)', 'number', 300, 6000, 50, 'با تغییر آن، پاراگراف‌ها دوباره ساخته می‌شوند.'],
    ['common_max_section_chars', 'سقف بخش عمومیِ همیشه‌ارسالی (کاراکتر)', 'number', 0, 20000, 100, 'بخش‌های «## …» قسمت عمومی مستندات که بلندتر از این‌اند، فقط وقتی مرتبط‌اند به مدل می‌روند (کم‌کردن حجم و هزینهٔ هر پیام). ۰ = همهٔ بخش عمومی همیشه ارسال شود.'],
  ]],
  ['مدل‌ها', [
    ['llm_model', 'مدل پاسخ', 'model:chat', 0, 120, 0, 'مدلی که پاسخ کاربران را می‌سازد (مثلاً gpt-4o-mini). نام را بنویسید یا با «دریافت فهرست مدل‌ها» از فهرست سرویس انتخاب کنید. مدل باید با آدرس سرویس و توکن فعال سازگار باشد.'],
    ['embed_model', 'مدل امبدینگ', 'model:embedding', 0, 120, 0, 'مدل بازیابی معنایی (مثلاً cohere.embed-multilingual-v3). با تغییر آن، بردار مستندات در پس‌زمینه دوباره ساخته می‌شود (در صورت روشن‌بودن امبدینگ).'],
  ]],
  ['بازیابی معنایی (امبدینگ)', [
    ['embed_enabled', 'ترکیب BM25 با بازیابی معنایی', 'checkbox', 0, 0, 0, 'بخش‌های هم‌معنا را هم پیدا می‌کند (با «مدل امبدینگ» بالا). نیاز به توکن فعال دارد؛ اگر سرویس خطا بدهد یا کند باشد، خودکار به BM25 برمی‌گردد.'],
  ]],
  ['گفتگو و خروجی مدل', [
    ['max_history', 'پیام‌های قبلی گفتگو', 'number', 1, 20, 1, '۴ = دو رفت‌وبرگشت.'],
    ['history_message_chars', 'سقف طول پیام قدیمی', 'number', 0, 5000, 50, '۰ = بدون سقف.'],
    ['llm_max_tokens', 'سقف توکن خروجی', 'number', 0, 8000, 50, 'اگر در لاگ هشدار قطع‌شدن دیدید بالا ببرید. ۰ = بدون سقف.'],
    ['llm_temperature', 'دمای مدل', 'number', 0, 2, 0.05, 'پایین‌تر (مثلاً ۰٫۲) = پاسخ‌های ثابت‌تر و قابل‌پیش‌بینی؛ بالاتر = متنوع‌تر. برای پشتیبانی فنی پایین نگه دارید.'],
  ]],
  ['حافظه و مسیرها', [
    ['cache_ttl_seconds', 'مدت حافظهٔ پاسخ (ثانیه)', 'number', 0, 2592000, 60, '۰ = حافظه خاموش.'],
    ['low_confidence_ask', 'درخواست جزئیات هنگام اطمینان پایین', 'checkbox', 0, 0, 0, 'بدون مدل و فقط برای اولین پیام گفتگو.'],
      ['relevance_precheck', 'پیش‌بررسی ارتباط پیش از مستندات', 'checkbox', 0, 0, 0, 'اگر پیام به موضوع ربات مربوط نباشد، با یک پرسش کوتاه (حدود ۱۵۰ توکن) جلوی مصرف مستندات و مدل گرفته می‌شود.'],
    ['faq_direct', 'پاسخ مستقیم FAQ', 'checkbox', 0, 0, 0, 'پاسخ پرسش‌های بسیار نزدیک به FAQ بدون مدل.'],
    ['typing_indicator', 'نشانگر «در حال تایپ» هنگام پاسخ', 'checkbox', 0, 0, 0, 'تا آمدن پاسخ در پس‌زمینه تکرار می‌شود.'],
    ['processing_message', 'پیام «در حال پردازش» پیش از پاسخ مدل', 'checkbox', 0, 0, 0, 'یک پیام متنی می‌فرستد (متنش در «پاسخ‌های پیش‌فرض» قابل‌ویرایش است)؛ می‌تواند همراه نشانگر تایپ هم روشن باشد.'],
  ]],
  ['قیمت مدل (برای محاسبهٔ هزینه)', [
    ['price_in_per_m', 'قیمت هر ۱ میلیون توکن ورودی', 'number', 0, 100000, 0.01, '۰ = نامشخص.'],
    ['price_out_per_m', 'قیمت هر ۱ میلیون توکن خروجی', 'number', 0, 100000, 0.01, ''],
    ['price_unit', 'واحد پول', 'text', 0, 12, 0, 'مثلاً $ یا تومان.'],
  ]],
];
let tuneInputs = {}, tuneDefaults = {};
const tuneFmt = (v) => (typeof v === 'boolean' ? (v ? 'روشن' : 'خاموش') : String(v));
function tuneRender(values) {
  closePick();
  const root = clear($('#tuneForm')); tuneInputs = {};
  for (const [title, fields] of TUNE_GROUPS) {
    const grid = h('div', { class: 'tune-grid' });
    for (const [key, label, type, min, max, step, hint] of fields) {
      const id = 'tune_' + key;
      const isModel = type.startsWith('model:');
      const picker = isModel ? modelPicker(id, values[key], max) : null;
      const input = picker ? picker.input : type === 'checkbox'
        ? h('input', { type: 'checkbox', id, checked: !!values[key] })
        : h('input', { type: type === 'text' ? 'text' : 'number', id, value: values[key], min: type === 'number' ? min : null, max: type === 'number' ? max : null, step: type === 'number' ? step : null, maxlength: type === 'text' ? max : null, inputmode: type === 'number' ? 'decimal' : null });
      tuneInputs[key] = [input, type];
      grid.append(h('div', { class: 'tune-field' }, h('label', { for: id, text: label }), picker ? picker.wrap : input, h('small', { text: (hint ? hint + ' ' : '') + 'پیش‌فرض: ' + tuneFmt(tuneDefaults[key]) })));
    }
    const group = h('div', { class: 'tune-group' }, h('h3', { text: title }), grid);
    if (title === 'مدل‌ها') {
      group.append(
        h('div', { class: 'actions' }, h('button', { type: 'button', class: 'ghost small', id: 'modelsFetch', text: 'دریافت فهرست مدل‌ها از سرویس', onclick: (e) => guard(e.currentTarget, modelsFetch) }), h('span', { class: 'hint', id: 'modelsInfo' })));
      if (modelLists) modelsFill();
    }
    root.append(group);
  }
}
let modelLists = null;
// ── انتخاب مدل: فیلد + فهرست با فیلتر دسته و برچسب رنگی جلوی هر نام ──
const MODEL_KINDS = [['all', 'همه'], ['پاسخ', 'پاسخ'], ['امبدینگ', 'امبدینگ'], ['تصویری', 'تصویری']];
const KIND_SLUG = { 'پاسخ': 'answer', 'امبدینگ': 'embed', 'تصویری': 'vision' };
let openPick = null;
function modelPicker(id, value, maxlen) {
  const input = h('input', { type: 'text', id, value, maxlength: maxlen, dir: 'ltr', autocomplete: 'off', spellcheck: 'false', role: 'combobox', 'aria-autocomplete': 'list' });
  const st = { input, filter: 'all', pop: null, wrap: null };
  st.pop = h('div', { class: 'model-pop', hidden: true });
  const toggle = h('button', { type: 'button', class: 'ghost small model-toggle', text: '▾', 'aria-label': 'فهرست مدل‌ها',
    onclick: () => (openPick === st ? closePick() : openPickFor(st)) });
  st.wrap = h('div', { class: 'model-pick' }, input, toggle, st.pop);
  input.addEventListener('focus', () => openPickFor(st));
  input.addEventListener('input', () => (openPick === st ? renderPick(st) : openPickFor(st)));
  input.addEventListener('keydown', (e) => { if (e.key === 'Escape') closePick(); });
  return { input, wrap: st.wrap };
}
function openPickFor(st) {
  if (openPick && openPick !== st) closePick();
  openPick = st; st.pop.hidden = false;
  renderPick(st);
  if (!modelLists) modelsFetch().catch(() => {});  // نخستین بار خودکار دریافت می‌شود
}
function closePick() {
  if (openPick) openPick.pop.hidden = true;
  openPick = null;
}
document.addEventListener('click', (e) => { if (openPick && !openPick.wrap.contains(e.target)) closePick(); });
function renderPick(st) {
  const pop = clear(st.pop);
  if (!modelLists) {
    pop.append(h('p', { class: 'hint', text: 'فهرست مدل‌ها هنوز دریافت نشده است.' }),
      h('button', { type: 'button', class: 'ghost small', text: 'دریافت فهرست مدل‌ها', onclick: (e) => guard(e.currentTarget, modelsFetch) }));
    return;
  }
  const items = modelLists.items || [];
  const q = st.input.value.trim().toLowerCase();
  const current = st.input.value.trim();
  const count = (k) => items.filter((m) => k === 'all' || m.kind === k).length;
  pop.append(h('div', { class: 'model-chips' }, MODEL_KINDS.map(([k, label]) => h('button', {
    type: 'button', class: 'ghost small model-chip' + (st.filter === k ? ' on' : ''), text: label + ' (' + nf.format(count(k)) + ')',
    onclick: () => { st.filter = k; renderPick(st); },
  }))));
  const shown = items.filter((m) => (st.filter === 'all' || m.kind === st.filter) && (!q || m.id.toLowerCase().includes(q)));
  const list = h('div', { class: 'model-list' }, shown.slice(0, 300).map((m) => h('button', {
    type: 'button', class: 'model-opt' + (m.id === current ? ' on' : ''),
    onclick: () => { st.input.value = m.id; closePick(); st.input.focus(); },
  }, h('span', { class: 'kind-pill kind-' + KIND_SLUG[m.kind], text: m.kind }), h('code', { dir: 'ltr', text: m.id }))));
  pop.append(list);
  if (!shown.length) list.append(h('p', { class: 'hint', text: 'موردی با این فیلتر پیدا نشد.' }));
  if (shown.length > 300) pop.append(h('p', { class: 'hint', text: 'فقط ۳۰۰ مورد اول نشان داده می‌شود؛ با تایپ نام، فهرست را محدود کنید.' }));
}
function modelsFill() {
  const info = $('#modelsInfo');
  if (info) info.textContent = nf.format(modelLists.total) + ' مدل از سرویس دریافت شد. برچسب‌ها از روی نام مدل حدس زده شده‌اند؛ هر مدلی را می‌توانید وارد کنید.';
  if (openPick) renderPick(openPick);
}
async function modelsFetch() {
  modelLists = await api('GET', '/api/models');
  modelsFill();
  toast('فهرست مدل‌ها دریافت شد.');
}
function tuneCollect() {
  const out = {};
  for (const [key, [input, type]] of Object.entries(tuneInputs)) {
    if (type === 'checkbox') out[key] = input.checked;
    else if (type === 'text' || type.startsWith('model:')) out[key] = input.value.trim();
    else { const v = Number(toEn(input.value)); if (input.value.trim() === '' || Number.isNaN(v)) throw new Error('مقدار «' + key + '» عددی نیست.'); out[key] = v; }
  }
  return out;
}
loaders.tuning = async () => { const st = await api('GET', '/api/state'); tuneDefaults = st.tuning_defaults || {}; tuneRender(st.tuning || {}); await tokLoad(); };

/* ---------- توکن‌های سرویس مدل ---------- */
let tokEditId = null;
function tokFormReset() {
  tokEditId = null;
  $('#tokLabel').value = ''; $('#tokValue').value = ''; $('#tokActivate').checked = true;
  $('#tokFormTitle').textContent = 'افزودن توکن';
  $('#tokValueLabel').textContent = 'توکن';
  $('#tokValue').placeholder = '';
  $('#tokSave').textContent = 'افزودن';
  $('#tokCancel').hidden = true; $('#tokActivate').closest('label').hidden = false;
}
function tokEdit(it) {
  tokEditId = it.id;
  $('#tokLabel').value = it.label; $('#tokValue').value = '';
  $('#tokFormTitle').textContent = 'ویرایش توکن «' + it.label + '»';
  $('#tokValueLabel').textContent = 'توکن جدید (اختیاری)';
  $('#tokValue').placeholder = 'برای حفظ توکن فعلی خالی بگذارید';
  $('#tokSave').textContent = 'ذخیره تغییرات';
  $('#tokCancel').hidden = false; $('#tokActivate').closest('label').hidden = true;
  $('#tokLabel').focus();
}
function tokRender(d) {
  $('#tokBase').textContent = d.base_url || '—';
  const box = clear($('#tokList'));
  if (!d.items.length) box.append(h('p', { class: 'hint', text: 'هیچ توکنی تنظیم نشده است؛ ربات بدون توکن نمی‌تواند به مدل وصل شود. توکن را در فرم زیر اضافه کنید.' }));
  for (const it of d.items) {
    const fromEnv = it.source === 'env';
    box.append(h('div', { class: 'tok-row' },
      h('div', { class: 'tok-info' },
        h('strong', { text: it.label }),
        h('code', { dir: 'ltr', class: 'tok-mask', text: it.masked }),
        h('span', { class: 'badge ' + (it.active ? 'ok' : 'muted'), text: it.active ? 'فعال' : 'غیرفعال' }),
        fromEnv && h('span', { class: 'pill', text: '.env' })),
      h('div', { class: 'actions' },
        !it.active && h('button', { type: 'button', class: 'ghost small', text: 'فعال‌سازی', onclick: (e) => guard(e.currentTarget, async () => {
          tokRender(await api('POST', '/api/tokens/' + it.id + '/activate', {})); toast('توکن فعال شد.');
        }) }),
        h('button', { type: 'button', class: 'ghost small', text: 'آزمایش', onclick: (e) => guard(e.currentTarget, async () => {
          const r = await api('POST', '/api/tokens/' + it.id + '/test', {}); toast('توکن معتبر است (' + nf.format(r.models) + ' مدل در دسترس).');
        }) }),
        !fromEnv && h('button', { type: 'button', class: 'ghost small', text: 'ویرایش', onclick: () => tokEdit(it) }),
        !fromEnv && h('button', { type: 'button', class: 'ghost small danger', text: 'حذف', onclick: (e) => guard(e.currentTarget, async () => {
          const msg = it.active ? 'این توکن در حال استفاده است. با حذف آن، توکن دیگری (در صورت وجود) فعال می‌شود و اگر نباشد ربات به مدل وصل نمی‌شود. حذف شود؟' : 'این توکن حذف شود؟';
          if (!(await askConfirm(msg, { danger: true, okText: 'حذف' }))) return;
          tokRender(await api('DELETE', '/api/tokens/' + it.id)); if (tokEditId === it.id) tokFormReset(); toast('توکن حذف شد.');
        }) }))));
  }
}
async function tokLoad() { tokRender(await api('GET', '/api/tokens')); tokFormReset(); }
$('#tokSave').addEventListener('click', () => guard($('#tokSave'), async () => {
  const label = $('#tokLabel').value.trim(), token = $('#tokValue').value.trim();
  if (tokEditId) {
    const body = { label }; if (token) body.token = token;
    tokRender(await api('PUT', '/api/tokens/' + tokEditId, body)); tokFormReset(); toast('توکن ویرایش شد.');
  } else {
    if (!token) return setFieldError($('#tokValue'), 'توکن را وارد کنید.');
    tokRender(await api('POST', '/api/tokens', { label, token, activate: $('#tokActivate').checked })); tokFormReset(); toast('توکن اضافه شد.');
  }
}));
$('#tokCancel').addEventListener('click', tokFormReset);
$('#tuneSave').addEventListener('click', () => guard($('#tuneSave'), async () => {
  const st = await api('PUT', '/api/settings', { tuning: tuneCollect() });
  tuneDefaults = st.tuning_defaults || tuneDefaults; tuneRender(st.tuning || {}); toast('تنظیمات ذخیره و اعمال شد.');
}));
$('#tuneReset').addEventListener('click', async () => { if (await askConfirm('همهٔ مقدارها به پیش‌فرض‌های .env برگردند؟ (تا زمانی که «ذخیره» نزنید اعمال نمی‌شود)', { danger: true })) tuneRender(tuneDefaults); });

/* ---------- دسترسی ادمین: آدرس، پورت و رمز پنل ---------- */
let accState = null;
function accRender(st) {
  accState = st;
  const box = clear($('#accessStatus'));
  const row = (label, ...content) => h('div', { class: 'acc-row' }, h('span', { class: 'acc-label', text: label }), h('div', { class: 'acc-value' }, ...content));
  const badge = (cls, text) => h('span', { class: 'badge ' + cls, text });
  box.append(
    row('حالت فعلی', badge(st.running_remote ? 'warn' : 'ok', st.running_remote ? 'باز روی شبکه (با رمز)' : 'فقط همین رایانه')),
    row('آدرس باز کردن پنل', ...st.urls.map((u) => h('code', { class: 'acc-url', dir: 'ltr', text: u }))),
    row('رمز عبور', badge(st.has_password ? 'ok' : 'muted', st.has_password ? 'تنظیم شده' + (st.password_source === 'env' ? ' (از فایل .env)' : '') : 'ندارد')),
    row('HTTPS', badge(st.tls ? 'ok' : 'muted', st.tls ? 'فعال' : 'غیرفعال (از .env)')));
  if (st.restart_required) box.append(h('div', { class: 'acc-alert' }, 'آدرس یا پورت ذخیره شده ولی هنوز اعمال نشده؛ بعد از ری‌استارت پنل روی این آدرس‌ها باز می‌شود: ', ...st.urls_after_restart.map((u) => h('code', { class: 'acc-url', dir: 'ltr', text: u }))));
  if (st.note) box.append(h('div', { class: 'acc-alert', text: st.note }));
  if (st.running_remote && !st.tls) box.append(h('div', { class: 'acc-alert', text: 'اتصال HTTP ساده است و رمز عبور در شبکه رمزنگاری نمی‌شود؛ فقط در شبکهٔ مطمئن یا VPN استفاده کنید (برای HTTPS مقدارهای ADMIN_TLS_CERT و ADMIN_TLS_KEY را در .env بگذارید).' }));
  $('#accMode').value = st.remote ? 'network' : 'local';
  $('#accHost').value = st.remote ? st.host : '0.0.0.0';
  $('#accHostRow').hidden = !st.remote;
  $('#accPort').value = st.port;
  $('#accCurrentRow').hidden = !st.has_password; $('#accRemoveRow').hidden = !st.has_password;
  for (const id of ['accCurrent', 'accNew', 'accConfirm']) $('#' + id).value = '';
  $('#accRemove').checked = false;
  $('#accPwHint').textContent = st.has_password ? 'برای تغییر رمز، رمز فعلی و رمز جدید را بنویسید؛ اگر خالی بگذارید رمز عوض نمی‌شود.' : 'رمزی تعیین نشده است. برای دسترسی از رایانهٔ دیگر باید رمزی با حداقل ' + nf.format(st.min_password) + ' نویسه بگذارید.';
  $('#accRestart').hidden = !st.restart_required;
  const ip = st.urls.map((u) => new URL(u).hostname).find((x) => x !== '127.0.0.1' && x !== st.running_host) || 'IP-سرور';
  $('#accTest').textContent = 'Test-NetConnection ' + ip + ' -Port ' + st.running_port;
  $('#accNetsh').textContent = 'netsh advfirewall firewall add rule name="SupportBot Admin" dir=in action=allow protocol=TCP localport=' + st.port;
}
loaders.access = async () => accRender(await api('GET', '/api/access'));
$('#accMode').addEventListener('change', () => {
  const network = $('#accMode').value === 'network';
  $('#accHostRow').hidden = !network;
  if (network && accState && !accState.has_password) $('#accNew').focus();
});
$('#accSave').addEventListener('click', () => guard($('#accSave'), async () => {
  const port = Number(toEn($('#accPort').value));
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error('پورت باید عددی بین ۱ تا ۶۵۵۳۵ باشد.');
  const st = await api('POST', '/api/access', {
    remote: $('#accMode').value === 'network', host: toEn($('#accHost').value).trim(), port,
    current_password: $('#accCurrent').value, new_password: $('#accNew').value, confirm_password: $('#accConfirm').value, remove_password: $('#accRemove').checked,
  });
  if (st.relogin) { toast('رمز پنل تغییر کرد؛ دوباره وارد شوید.'); setTimeout(() => location.reload(), 1200); return; }
  accRender(st);
  toast(st.restart_required ? 'ذخیره شد؛ برای اعمال آدرس و پورت ربات را ری‌استارت کنید.' : 'ذخیره شد.');
}));
$('#accRestart').addEventListener('click', () => guard($('#accRestart'), async () => {
  if (!(await askConfirm('ربات ری‌استارت شود تا آدرس و پورت جدید اعمال شود؟ ارتباط برای چند ثانیه قطع می‌شود.'))) return;
  const st = accState;
  await api('POST', '/api/restart', {});
  toast('ری‌استارت آغاز شد؛ چند ثانیه بعد صفحه به آدرس جدید می‌رود.');
  const same = st.port === st.running_port;
  setTimeout(() => { if (same) location.reload(); else location.href = location.protocol + '//' + location.hostname + ':' + st.port + '/#access'; }, 8000);
}));

/* ---------- پشتیبان‌گیری و نمود فایل‌ها ---------- */
const BACKUP_DOCS = { knowledge: 'مستندات (Knowledge_Base.md)', faq_aliases: 'عبارت‌های مشابه (faq_aliases.txt)', synonyms: 'مترادف‌ها (synonyms.txt)' };
function backupRender(st) {
  const box = clear($('#backupStatus'));
  box.append(
    h('div', { class: 'acc-row' }, h('span', { class: 'acc-label', text: 'وضعیت' }),
      h('div', { class: 'acc-value' }, h('span', { class: st.dirty ? 'badge warn' : 'badge ok', text: st.dirty ? 'نیاز به پشتیبان‌گیری' : 'به‌روز' }))),
    h('div', { class: 'acc-row' }, h('span', { class: 'acc-label', text: 'آخرین پشتیبان' }),
      h('div', { class: 'acc-value' }, h('span', { text: st.last ? fmtTs(st.last) : 'هنوز انجام نشده' }))));
  if (st.missing && st.missing.length) box.append(h('div', { class: 'acc-alert', text: 'فایل‌های زیر در data نیستند: ' + st.missing.join('، ') }));
  if (st.manual_edits && st.manual_edits.length) box.append(h('div', { class: 'acc-alert',
    text: 'این فایل‌ها با دیتابیس فرق دارند (ویرایش دستی): ' + st.manual_edits.map((n) => BACKUP_DOCS[n] || n).join('، ') + '. با پشتیبان‌گیری بازنویسی می‌شوند؛ اگر لازم است از «بازیابی از فایل‌ها» استفاده کنید.' }));
  const list = clear($('#backupFiles'));
  for (const f of st.files) list.append(h('div', { class: 'acc-row' },
    h('span', { class: 'acc-label', dir: 'ltr', text: f.file }), h('div', { class: 'acc-value', text: f.description })));
  const checks = clear($('#backupImportChecks'));
  for (const name of Object.keys(BACKUP_DOCS)) checks.append(h('label', { class: 'check' },
    h('input', { type: 'checkbox', 'data-doc': name, checked: '' }), ' ' + BACKUP_DOCS[name]));
}
// گزارش سیستم: همان خط‌های کنسول (cmd)؛ هر خط با سطحش؛ فیلتر سطح و جست‌وجو
const SYSLOG_TONE = { CRITICAL: 'danger', ERROR: 'danger', WARNING: 'warn', INFO: 'muted', DEBUG: 'muted' };
// زمان هر رویداد به وقت تهران، با همان قالب کنسول (ثانیه و میلی‌ثانیه با ویرگول)
const SYSLOG_TIME = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Tehran', hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit' });
function syslogTime(ts) {
  const p = Object.fromEntries(SYSLOG_TIME.formatToParts(new Date(ts * 1000)).map((x) => [x.type, x.value]));
  const ms = String(Math.floor((ts * 1000) % 1000)).padStart(3, '0');
  return p.year + '-' + p.month + '-' + p.day + ' ' + p.hour + ':' + p.minute + ':' + p.second + ',' + ms;
}
async function loadSyslog() {
  const qs = new URLSearchParams({ level: $('#slLevel').value, q: $('#slQ').value, limit: '300' });
  const d = await api('GET', '/api/syslog?' + qs.toString());
  const list = clear($('#slList'));
  list.append(h('div', { class: 'syslog-head', role: 'row' },
    h('span', { text: 'زمان' }), h('span', { text: 'سطح' }), h('span', { text: 'منبع' }), h('span', { text: 'پیام' })));
  for (const it of d.items) {
    list.append(h('div', { class: 'syslog-row', role: 'row' },
      h('span', { class: 'syslog-cell syslog-time', role: 'cell', text: syslogTime(it.ts) }),
      h('span', { class: 'syslog-cell', role: 'cell' }, h('span', { class: 'badge ' + (SYSLOG_TONE[it.level] || 'muted'), text: it.level })),
      h('span', { class: 'syslog-cell syslog-src', role: 'cell', text: it.logger, title: it.logger }),
      h('span', { class: 'syslog-cell syslog-msg', role: 'cell' },
        h('span', { class: 'syslog-msg-text', text: it.msg || it.text }),
        it.exc ? h('pre', { class: 'syslog-exc', text: it.exc }) : null)));
  }
  $('#slNone').hidden = d.items.length > 0;
  $('#slCount').textContent = nf.format(d.items.length) + ' رویداد نمایش داده‌شده از ' + nf.format(d.capacity) + ' نگه‌داری‌شده';
}
// قواعد خروجی مدل: دستور به مدل + عبارت ممنوع برای حذف خودکار
async function loadOutRules() {
  const list = clear($('#orList'));
  let items = [];
  try { items = (await api('GET', '/api/output-rules')).items || []; } catch (_) { items = []; }
  $('#orNone').hidden = items.length > 0;
  for (const it of items) {
    list.append(h('div', { class: 'item corr-item' },
      h('div', { class: 'corr-answer', text: 'قاعده: ' + it.text }),
      it.forbid ? h('div', { class: 'meta', text: 'عبارت ممنوع (حذف خودکار): ' + it.forbid }) : null,
      it.when ? h('div', { class: 'meta', text: 'شرط پاسخ ثابت: ' + it.when }) : null,
      it.answer ? h('div', { class: 'meta', text: 'پاسخ ثابت: ' + it.answer }) : null,
      h('div', { class: 'actions' }, h('button', { type: 'button', class: 'ghost small', text: 'حذف قاعده',
        onclick: (e) => guard(e.currentTarget, async () => {
          await api('POST', '/api/output-rules/remove', { id: it.id });
          toast('قاعده حذف شد.');
          await loadOutRules();
        }) }))));
  }
}
loaders.outrules = () => loadOutRules();
$('#orAdd').addEventListener('click', (e) => guard(e.currentTarget, async () => {
  const text = $('#orText').value.trim();
  if (!text) throw new Error('متن قاعده را بنویسید.');
  await api('POST', '/api/output-rules', { text, forbid: $('#orForbid').value.trim(), when: $('#orWhen').value.trim(), answer: $('#orAnswer').value.trim() });
  $('#orText').value = '';
  $('#orForbid').value = '';
  $('#orWhen').value = '';
  $('#orAnswer').value = '';
  toast('قاعده ثبت شد.');
  await loadOutRules();
}));
loaders.syslog = () => loadSyslog();
let slTimer = null;
$('#slLevel').addEventListener('change', () => guard(null, loadSyslog));
$('#slQ').addEventListener('input', () => { clearTimeout(slTimer); slTimer = setTimeout(() => guard(null, loadSyslog), 300); });
$('#slRefresh').addEventListener('click', (e) => guard(e.currentTarget, loadSyslog));
loaders.backup = async () => backupRender(await api('GET', '/api/backup'));
$('#backupRun').addEventListener('click', () => guard($('#backupRun'), async () => {
  const st = await api('POST', '/api/backup/export', {});
  backupRender(st);
  toast('پشتیبان‌گیری انجام شد؛ فایل‌های data به‌روز شدند.');
}));
$('#backupImport').addEventListener('click', () => guard($('#backupImport'), async () => {
  const names = [...document.querySelectorAll('#backupImportChecks input[data-doc]:checked')].map((i) => i.dataset.doc);
  if (!names.length) throw new Error('حداقل یک مورد را انتخاب کنید.');
  if (!(await askConfirm('متن دیتابیس برای موارد انتخاب‌شده با فایل‌های data جایگزین می‌شود. ادامه می‌دهید؟', { danger: true }))) return;
  const st = await api('POST', '/api/backup/import', { names });
  backupRender(st);
  toast('بازیابی از فایل‌ها انجام شد.');
}));

for (const key of Object.keys(loaders)) {
  const load = loaders[key];
  loaders[key] = async (...args) => { try { return await load(...args); } finally { if (key === current) markClean(key); } };
}
window.addEventListener('hashchange', () => showSection(location.hash.slice(1)));
/* deep-link: با باز شدن پنل، بخش موجود در آدرس (#بخش) باز می‌شود؛ نبود هش = داشبورد.
   دکمهٔ بازگشت مرورگر هم بین بخش‌ها کار می‌کند (showSection از pushState استفاده می‌کند). */
loadRoutes().then(() => showSection(location.hash.slice(1))).catch((e) => {
  toast(e.message || 'بارگذاری پنل ناموفق بود.', 'error');
}).finally(() => {
  $('#startupOverlay')?.classList.add('ready');
});
setInterval(() => { if (!document.hidden) refreshHealth(); }, 30000);

/* تازه‌سازی خودکار داشبورد و صندوق ارجاع‌ها: هر ۳۰ ثانیه، فقط وقتی تب دیده می‌شود و کاربر مشغول کار نیست
   (دیالوگ باز، فیلد در حال ویرایش، متن نیمه‌نوشتهٔ پاسخ، یا ارجاعِ بازشده). ترجیح کاربر در مرورگر نگه داشته می‌شود. */
const LIVE_SECTIONS = ['overview', 'referrals', 'syslog'];
const autoRefresh = $('#autoRefresh');
autoRefresh.checked = localStorage.getItem('autoRefresh') !== '0';
autoRefresh.addEventListener('change', () => localStorage.setItem('autoRefresh', autoRefresh.checked ? '1' : '0'));
function userIsBusy() {
  if (document.querySelector('dialog[open]')) return true;
  if (busyOps > 0) return true;  // دکمه‌ای در حال پردازش است؛ بازسازی نباید نتیجه‌اش را پاک کند
  const sec = $('#sec-' + current), active = document.activeElement;
  if (sec && active && sec.contains(active) && /^(INPUT|TEXTAREA|SELECT)$/.test(active.tagName)) return true;
  if (current === 'referrals') {
    if (tk.offset || tk.q) return true;                                            // موقعیت صفحه‌بندی/جست‌وجو از دست نرود
    if ([...sec.querySelectorAll('textarea')].some((a) => a.value.trim())) return true;  // پاسخ نیمه‌نوشته
    if (sec.querySelector('.ticket:not(.compact)') || sec.querySelector('tr.detail:not([hidden])')) return true;  // ارجاع بازشده در حال مطالعه
  }
  return false;
}
setInterval(() => {
  if (!autoRefresh.checked || document.hidden || !LIVE_SECTIONS.includes(current) || userIsBusy()) return;
  refreshKeepingView(() => loaders[current]()).catch(() => {});  // خطای شبکه در تازه‌سازی پس‌زمینه پیام مزاحم نمی‌دهد
}, 30000);
/* تازه‌سازی ترد گفتگوی باز: هر ۱۵ ثانیه، بی‌صدا و بدون دست‌زدن به متن پاسخ؛ اگر اپراتور پایین باشد پیام جدید دیده می‌شود */
setInterval(() => {
  if (!autoRefresh.checked || document.hidden || current !== 'logs' || !chatState.selected) return;
  renderChatThread(chatState.selected, { silent: true, resetForm: false });
}, 15000);
/* تازه‌سازی فهرست گفتگوها: هر ۶۰ ثانیه پیش‌نمایش آخرین پیام، زمان‌ها، شمارنده‌ها و پروفایل تازه می‌شود.
   گفتگوی انتخاب‌شده عوض نمی‌شود (keepSelection)؛ اگر اپراتور مشغول باشد (دیالوگ باز، فیلد در حال ویرایش،
   یادداشت ذخیره‌نشده یا پاسخ نیمه‌نوشته) تازه‌سازی انجام نمی‌شود تا چیزی از دست نرود. */
setInterval(() => {
  if (!autoRefresh.checked || document.hidden || current !== 'logs' || userIsBusy() || noteDirty()) return;
  loadChatList(true).catch(() => {});
}, 60000);
})();
