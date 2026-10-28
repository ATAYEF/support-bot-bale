/* گیت‌یار بله — منطق رابط کاربری (بدون هیچ کتابخانه) */
'use strict';

/* ───── ابزارها ───── */
const $  = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const faNum = (n) => String(n).replace(/\d/g, (d) => '۰۱۲۳۴۵۶۷۸۹'[d]);
function faDate(iso) {
  if (!iso) return '';
  try {
    return new Intl.DateTimeFormat('fa-IR-u-ca-persian',
      { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(iso));
  } catch (e) { return iso.replace('T', ' ').slice(0, 16); }
}
function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
let toastTimer = null;
function toast(msg, kind = '') {
  const t = $('#toast');
  t.textContent = msg;
  t.className = 'toast show ' + kind;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.className = 'toast'), 2600);
}
function faSize(n) {
  if (n == null || isNaN(n)) return '';
  if (n < 1024) return faNum(n) + ' بایت';
  if (n < 1048576) return faNum((n / 1024).toFixed(1)) + ' کیلوبایت';
  return faNum((n / 1048576).toFixed(1)) + ' مگابایت';
}

async function api(method, path, body) {
  const opt = { method, headers: {} };
  if (body !== undefined) {
    opt.headers['Content-Type'] = 'application/json';
    opt.body = JSON.stringify(body);
  }
  const r = await fetch(path, opt);
  let j = null;
  try { j = await r.json(); } catch (e) { j = { error: 'پاسخ نامعتبر سرور' }; }
  if (j && j.error && !j.needAuth) toast(j.error, 'bad');
  return j;
}

/* ───── وضعیت ───── */
const S = {
  root: null, status: null, lastCommit: null, remote: null,
  refs: null, log: [], selCommit: null, mgFile: null,
  merging: false, env: null, inbox: null,
};

const GITIGNORE_TEMPLATE = `# ─── رمزها و تنظیمات محلی (هرگز وارد مخزن نشوند) ───
.env
.env.*
*.local
admin_settings.json
admin_access.json
git_ui_config.json

# ─── دیتابیس و داده‌های زمان اجرا ───
bot_data.sqlite3
*.sqlite3
*.sqlite3-wal
*.sqlite3-shm
*.db
data/
legacy/

# ─── پایتون ───
__pycache__/
*.py[cod]
*.egg-info/
.venv/
venv/
.pytest_cache/

# ─── لاگ و فایل‌های موقت ───
*.log
*.tmp
~$*

# ─── ابزارها و سیستم‌عامل ───
.idea/
.vscode/
.DS_Store
Thumbs.db
Desktop.ini
`;

/* ───── ناوبری ───── */
const LOADERS = {};
function showView(name) {
  $$('#nav button').forEach((b) => b.classList.toggle('active', b.dataset.view === name));
  $$('main.content > section').forEach((sec) =>
    sec.classList.toggle('hidden', sec.id !== 'view-' + name));
  if (LOADERS[name]) LOADERS[name]();
  location.hash = name;
}
function refreshTopbar() {
  const pill = $('#repoPill'), bp = $('#branchPill'), mp = $('#mergePill');
  if (!S.root) {
    pill.textContent = 'مخزنی باز نشده';
    pill.classList.remove('branch');
    bp.classList.add('hidden'); mp.classList.add('hidden');
    return;
  }
  pill.textContent = S.root;
  bp.classList.remove('hidden');
  bp.textContent = '🌿 ' + (S.status?.branch || '—');
  mp.classList.toggle('hidden', !S.merging);
}
async function loadSummary(silent = true) {
  const j = await api('GET', '/api/summary');
  if (j.error && !silent) toast(j.error, 'bad');
  if (j.isRepo && j.root) {
    S.root = j.root;
    S.status = j.status;
    S.lastCommit = j.lastCommit;
    S.remote = j.remote;
    S.merging = !!j.merging;
  } else if (j.empty) {
    S.root = null;
  }
  refreshTopbar();
  renderHome();
  return j;
}

/* ═══════════ خانه ═══════════ */
LOADERS.home = async function () {
  await loadSummary();
  if (S.root) $('#pickPath').value = S.root;
};
function renderHome() {
  const has = !!S.root;
  $('#homeBody').classList.toggle('hidden', !has);
  $('#idCard').classList.toggle('hidden', !has);
  if (has) {
    $('#pickInit').classList.add('hidden');
    $('#pickNote').classList.add('hidden');
    const st = S.status || {};
    $('#hBranch').textContent = st.branch || '—';
    const sync = [];
    if (st.upstream) {
      if (st.ahead > 0) sync.push(`${faNum(st.ahead)} نسخهٔ ارسال‌نشده`);
      if (st.behind > 0) sync.push(`${faNum(st.behind)} نسخهٔ دریافت‌نشده`);
      if (!st.ahead && !st.behind) sync.push('هم‌گام با گیت‌هاب ✓');
    } else if (S.remote) {
      sync.push('هنوز ارسال نشده');
    } else {
      sync.push('به گیت‌هاب وصل نیست');
    }
    $('#hSync').textContent = sync.join(' • ');
    const lc = S.lastCommit;
    $('#hLast').textContent = lc ? lc.subject : 'هنوز نسخه‌ای ثبت نشده';
    $('#hLastDate').textContent = lc ? `${lc.author} • ${faDate(lc.date)}` : 'اولین commit را از بخش «ثبت نسخه» بزنید';
    const dirty = (st.unstaged?.length || 0) + (st.untracked?.length || 0) + (st.staged?.length || 0);
    $('#hDirty').textContent = faNum(dirty);
    $('#hDirtyDetail').textContent =
      dirty ? 'برای ثبت به بخش «ثبت نسخه» بروید یا دکمهٔ پایین را بزنید' : 'همه‌چیز ثبت شده است ✓';
  }
}

async function initBackend() {
  const j = await api('POST', '/api/repo/init', { path: $('#pickPath').value.trim() });
  if (j.error) { toast(j.error, 'bad'); return; }
  if (j.isRepo) {
    toast(j.created ? 'مخزن گیت ساخته شد ✓' : 'این پوشه از قبل مخزن بود', 'ok');
    await loadSummary(false);
    showView('commit');
  }
}
async function openRepo() {
  const j = await api('POST', '/api/repo/open', { path: $('#pickPath').value.trim() });
  const note = $('#pickNote');
  if (j.error) { toast(j.error, 'bad'); return; }
  if (j.isRepo) {
    note.classList.add('hidden');
    toast('مخزن باز شد ✓', 'ok');
    await loadSummary(false);
    showView('home');
  } else {
    note.className = 'note';
    note.textContent = j.note || 'این پوشه مخزن گیت نیست.';
    $('#pickInit').classList.toggle('hidden', !j.dirExists);
  }
}

/* ═══════════ فایل‌های نو (پوشهٔ واسط هوش مصنوعی) ═══════════ */
const IN_ST = {
  new:     { t: 'جدید', cls: 'new' },
  changed: { t: 'تغییر یافته', cls: 'mod' },
  big:     { t: 'بزرگ — مقایسهٔ متنی نشد', cls: 'mod' },
  same:    { t: 'یکسان با پروژه', cls: 'same' },
};
LOADERS.inbox = async function () {
  await loadSummary();
  if (!$('#inPath').value.trim() && S.env && S.env.inboxPath)
    $('#inPath').value = S.env.inboxPath;
  if ($('#inPath').value.trim() && S.root) inboxScan();   // اسکن خودکار هنگام آمدن به صفحه
};
async function inboxScan() {
  if (!S.root) { toast('اول پوشهٔ پروژه را در «خانه» باز کنید', 'bad'); return; }
  const p = $('#inPath').value.trim();
  if (!p) { toast('اول پوشهٔ فایل‌های نو را انتخاب کنید', 'bad'); return; }
  const j = await api('POST', '/api/inbox/scan', { path: p });
  if (j && j.error) { $('#inSummaryCard').classList.add('hidden'); return; }
  S.inbox = j;
  renderInbox();
}
function renderInbox() {
  const j = S.inbox;
  if (!j) return;
  const files = j.files || [];
  const cnt = { new: 0, changed: 0, same: 0, big: 0 };
  files.forEach((f) => { if (cnt[f.status] !== undefined) cnt[f.status]++; });
  const parts = [];
  if (cnt.changed) parts.push(`${faNum(cnt.changed)} فایل تغییر یافته`);
  if (cnt.new) parts.push(`${faNum(cnt.new)} فایل جدید`);
  if (cnt.big) parts.push(`${faNum(cnt.big)} فایل بزرگ`);
  if (cnt.same) parts.push(`${faNum(cnt.same)} فایل یکسان`);
  $('#inCounts').textContent = parts.length ? '— ' + parts.join(' • ') : '';
  $('#inSummaryCard').classList.remove('hidden');
  $('#inDiffCard').classList.add('hidden');
  const tb = $('#inBody');
  tb.innerHTML = '';
  if (!files.length) {
    tb.innerHTML = '<tr><td colspan="6" class="hint">پوشه خالی است — فایلی برای مقایسه نیست.</td></tr>';
    return;
  }
  files.forEach((f) => {
    const tr = document.createElement('tr');
    const st = IN_ST[f.status] || IN_ST.same;
    const movable = f.status !== 'same';
    tr.innerHTML = `
      <td>${movable ? `<input type="checkbox" class="inChk" data-rel="${esc(f.rel)}" ${f.status === 'new' ? 'checked' : ''}>` : ''}</td>
      <td class="path" title="${esc(f.rel)}">${esc(f.rel)}</td>
      <td><span class="badge ${st.cls}">${st.t}</span>${f.binary ? ' <span class="hint">باینری</span>' : ''}</td>
      <td class="hint">${faSize(f.size)}</td>
      <td class="hint">${faDate(f.mtime)}</td>
      <td>${movable
        ? `<a data-incmp="${esc(f.rel)}">مقایسه</a> <span class="hint">•</span> <a data-inmv="${esc(f.rel)}">انتقال</a>`
        : '<span class="hint">—</span>'}</td>`;
    tb.appendChild(tr);
  });
  if (j.truncated) {
    const tr = document.createElement('tr');
    tr.innerHTML = '<td colspan="6" class="hint">پوشه بسیار بزرگ است؛ فقط ۸۰۰ فایل اول نشان داده شد.</td>';
    tb.appendChild(tr);
  }
}
async function inboxCompare(rel) {
  const j = await api('POST', '/api/inbox/diff', { rel });
  const card = $('#inDiffCard');
  card.classList.remove('hidden');
  $('#inDiffTitle').textContent = 'مقایسه: ' + rel;
  const pre = $('#inDiff');
  if (j && j.binary) pre.innerHTML = esc(j.note || 'مقایسهٔ متنی ممکن نیست.');
  else if (j && j.same) pre.innerHTML = '<span style="color:var(--ok)">دو نسخه یکسان‌اند ✓</span>';
  else if (j && j.text) pre.innerHTML = renderDiff(j.text);
  else if (j && j.error) pre.innerHTML = `<span class="hint">${esc(j.error)}</span>`;
  else pre.innerHTML = '<span class="hint">تفاوتی دیده نشد.</span>';
  card.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}
async function inboxTransferFiles(rels) {
  if (!rels || !rels.length) { toast('فایلی انتخاب نشده است', 'bad'); return; }
  const flist = (S.inbox && S.inbox.files) || [];
  const nChanged = rels.filter((r) => flist.find((f) => f.rel === r && f.status === 'changed')).length;
  if (nChanged && !confirm(`${faNum(nChanged)} فایل در پروژه از قبل موجود است و نسخهٔ نو جایگزین آن می‌شود. ادامه می‌دهید؟`)) return;
  const j = await api('POST', '/api/inbox/transfer', { files: rels });
  if (!j) return;
  const box = $('#inResult');
  const bad = (j.results || []).filter((r) => !r.ok);
  if (!bad.length) {
    box.innerHTML = `<div class="note ok">${faNum(j.copied)} فایل به پروژه منتقل شد ✓ — حالا در بخش «ثبت نسخه» آمادهٔ ثبت‌اند.</div>`;
    toast('انتقال انجام شد ✓', 'ok');
  } else {
    box.innerHTML = `<div class="note bad">${faNum(j.copied)} فایل منتقل شد؛ ${faNum(bad.length)} فایل خطا داشت:
      ${bad.map((b) => esc(b.rel + ' — ' + b.error)).join('، ')}</div>`;
    toast('بعضی فایل‌ها منتقل نشدند', 'bad');
  }
  await loadSummary(false);
  inboxScan();   // وضعیت‌ها تازه شود (انتقال‌شده‌ها «یکسان» می‌شوند)
}

/* ═══════════ ثبت نسخه ═══════════ */
LOADERS.commit = async function () {
  await loadSummary();
  renderCommit();
};
function fileRow(item, kind) {
  const li = document.createElement('li');
  const x = item.x, y = item.y;
  let badge = '', cls = 'mod', act = '';
  if (kind === 'staged') {
    cls = x === 'A' ? 'add' : x === 'D' ? 'del' : 'mod';
    badge = x === 'A' ? 'جدید' : x === 'D' ? 'حذف' : x === 'R' ? 'تغییرنام' : 'آماده';
    act = `<button class="mini ghost" data-un="${esc(item.path)}">خارج کردن</button>`;
  } else if (kind === 'unstaged') {
    cls = y === 'D' ? 'del' : 'mod';
    badge = y === 'D' ? 'حذف‌شده' : 'ویرایش';
    act = `<button class="mini ghost" data-diff="${esc(item.path)}">تفاضل</button>
           <button class="mini primary" data-st="${esc(item.path)}">آماده‌سازی</button>`;
  } else {
    cls = 'new'; badge = 'جدید';
    act = `<button class="mini primary" data-st="${esc(item.path)}">آماده‌سازی</button>`;
  }
  const orig = item.orig ? ` <span class="hint">(از ${esc(item.orig)})</span>` : '';
  li.innerHTML = `<span class="badge ${cls}">${badge}</span>
    <span class="path" title="${esc(item.path)}">${esc(item.path)}</span>${orig}${act}`;
  return li;
}
function renderCommit() {
  const st = S.status || {};
  const fill = (ul, items, kind, emptyTxt) => {
    ul.innerHTML = '';
    if (!items || !items.length) {
      ul.innerHTML = `<li class="empty">${emptyTxt}</li>`;
      return;
    }
    items.forEach((it) => ul.appendChild(fileRow(it, kind)));
  };
  fill($('#cStaged'), st.staged, 'staged', 'چیزی آمادهٔ ثبت نیست');
  fill($('#cUnstaged'), st.unstaged, 'unstaged', 'تغییری نیست');
  fill($('#cUntracked'), st.untracked, 'untracked', 'فایل جدیدی نیست');
  const cf = $('#cConflictsCard');
  cf.classList.toggle('hidden', !(st.conflicts || []).length);
  if ((st.conflicts || []).length) {
    const ul = $('#cConflicts');
    ul.innerHTML = '';
    st.conflicts.forEach((it) => {
      const li = document.createElement('li');
      li.innerHTML = `<span class="badge conf">تعارض</span>
        <span class="path">${esc(it.path)}</span>
        <button class="mini primary" data-gomerge>رفتن به ادغام</button>`;
      ul.appendChild(li);
    });
  }
}
async function stageFiles(files) {
  const j = await api('POST', '/api/stage', { files });
  if (j && j.ok) { await loadSummary(); renderCommit(); }
}
async function unstageFiles(files) {
  const j = await api('POST', '/api/unstage', { files });
  if (j && j.ok) { await loadSummary(); renderCommit(); }
}
async function doCommit() {
  const msg = $('#cMsg').value.trim();
  if (!msg) { toast('یک توضیح برای نسخه بنویسید', 'bad'); return; }
  const j = await api('POST', '/api/commit', { message: msg });
  const box = $('#cResult');
  if (j && j.ok) {
    $('#cMsg').value = '';
    box.innerHTML = `<div class="note ok">نسخهٔ ${esc(j.short)} ثبت شد ✓</div>`;
    toast('نسخه ثبت شد ✓', 'ok');
    await loadSummary(); renderCommit();
  } else if (j) {
    box.innerHTML = `<div class="note bad">${esc(j.error)}</div>`;
  }
}

/* ═══════════ تاریخچه ═══════════ */
const EMPTY_TREE = '4b825dc642cb6eb9a060e54bf8d69288fbee4904'; // درخت خالی (اولین commit)
LOADERS.history = async function () {
  await loadSummary();
  const j = await api('GET', '/api/log?limit=80');
  S.log = j.items || [];
  const ul = $('#hyList');
  ul.innerHTML = '';
  if (!S.log.length) {
    ul.innerHTML = '<li class="empty">هنوز نسخه‌ای ثبت نشده است.</li>';
    return;
  }
  S.log.forEach((c) => {
    const li = document.createElement('li');
    li.dataset.hash = c.hash;
    li.innerHTML = `<div class="subj">${esc(c.subject)}</div>
      <div class="meta"><span class="h">${esc(c.short)}</span>
      <span>${esc(c.author)}</span><span>${faDate(c.date)}</span>
      ${c.parents.length > 1 ? '<span class="tag">ادغام</span>' : ''}</div>`;
    li.addEventListener('click', () => selectCommit(c.hash));
    ul.appendChild(li);
  });
  if (S.selCommit) selectCommit(S.selCommit);
};
async function selectCommit(hash) {
  S.selCommit = hash;
  $$('#hyList li').forEach((li) => li.classList.toggle('on', li.dataset.hash === hash));
  const c = S.log.find((x) => x.hash === hash) || {};
  const files = await api('POST', '/api/commit/files', { ref: hash });
  const box = $('#hyDetail');
  let rows = '';
  (files.rows || []).forEach((r) => {
    rows += `<tr><td class="path">${esc(r.path)}</td>
      <td class="num-add">${r.add === '-' ? '—' : faNum(r.add)}</td>
      <td class="num-del">${r.del === '-' ? '—' : faNum(r.del)}</td>
      <td><a data-cdiff="${esc(r.path)}">تفاضل ↗</a></td></tr>`;
  });
  box.innerHTML = `
    <div><b>${esc(c.subject || '')}</b></div>
    <div class="hint">${esc(c.author || '')} • ${faDate(c.date)} • <span class="h mono">${esc(c.short)}</span></div>
    ${(files.rows || []).length
      ? `<table class="tbl"><thead><tr><th>فایل</th><th>+</th><th>−</th><th></th></tr></thead><tbody>${rows}</tbody></table>`
      : '<div class="hint">فایل تغییر یافته‌ای ثبت نشده.</div>'}
    <pre class="diffbox hidden" id="hyDiff"></pre>`;
  $$('#hyDetail [data-cdiff]').forEach((a) =>
    a.addEventListener('click', async () => {
      const f = a.dataset.cdiff;
      const spec = c.parents && c.parents.length
        ? { from: c.parents[0], to: hash, file: f }
        : { from: EMPTY_TREE, to: hash, file: f };
      const d = await api('POST', '/api/diff', spec);
      const pre = $('#hyDiff');
      pre.classList.remove('hidden');
      pre.innerHTML = renderDiff(d.text || '');
    }));
}

/* ───── رندر تفاضل با رنگ ───── */
function renderDiff(text) {
  const out = [];
  let inConf = false;
  (text || '').split('\n').forEach((ln) => {
    const e = esc(ln);
    let cls = '';
    if (ln.startsWith('<<<<<<<') || ln.startsWith('>>>>>>>')) { cls = 'conf'; inConf = true; }
    else if (ln.startsWith('=======')) { cls = 'conf'; }
    else if (ln.startsWith('diff --git')) { cls = 'file'; inConf = false; }
    else if (ln.startsWith('@@')) cls = 'hunk';
    else if (ln.startsWith('+')) cls = 'add';
    else if (ln.startsWith('-')) cls = 'del';
    else inConf = false;
    out.push(`<span class="dl ${cls}">${e || ' '}</span>`);
  });
  return out.join('\n');
}

/* ═══════════ مقایسه ═══════════ */
LOADERS.compare = async function () {
  await loadSummary();
  const j = await api('GET', '/api/refs');
  if (j.error) return;
  S.refs = j;
  const log = await api('GET', '/api/log?limit=40');
  const fill = (sel, def) => {
    sel.innerHTML = '';
    const add = (val, label, group) => {
      const o = document.createElement('option');
      o.value = val; o.textContent = label;
      if (group) o.dataset.group = group;
      sel.appendChild(o);
    };
    let g = document.createElement('optgroup'); g.label = 'عمومی'; sel.appendChild(g);
    add('HEAD', 'آخرین نسخهٔ ثبت‌شده (HEAD)');
    add('WORK', 'نسخهٔ فعلی کاری (ذخیره‌نشده)');
    g = document.createElement('optgroup'); g.label = 'شاخه‌های محلی'; sel.appendChild(g);
    (j.local || []).forEach((b) => add(b.name, b.name + (b.name === j.current ? ' (فعلی)' : '')));
    if ((j.remote || []).length) {
      g = document.createElement('optgroup'); g.label = 'شاخه‌های سرور'; sel.appendChild(g);
      j.remote.forEach((b) => add('origin/' + b.name, 'origin/' + b.name));
    }
    g = document.createElement('optgroup'); g.label = 'نسخه‌های اخیر'; sel.appendChild(g);
    (log.items || []).forEach((c) => add(c.hash, `${c.short} — ${c.subject.slice(0, 40)}`));
    sel.value = def;
  };
  fill($('#cpFrom'), 'HEAD');
  fill($('#cpTo'), 'WORK');
};
async function runCompare() {
  const from = $('#cpFrom').value, to = $('#cpTo').value;
  if (from === to) { toast('دو طرف مقایسه یکی هستند', 'bad'); return; }
  const j = await api('POST', '/api/diff', { from, to, numstat: true });
  const card = $('#cpSummaryCard'), tbl = $('#cpSummary tbody');
  card.classList.remove('hidden');
  tbl.innerHTML = '';
  const rows = j.rows || [];
  if (!rows.length) {
    tbl.innerHTML = '<tr><td colspan="4" class="hint">هیچ تفاوتی پیدا نشد — دو نسخه یکسان‌اند ✓</td></tr>';
    $('#cpDiffCard').classList.add('hidden');
    return;
  }
  rows.forEach((r) => {
    const tr = document.createElement('tr');
    tr.innerHTML = `<td class="path">${esc(r.path)}</td>
      <td class="num-add">${r.binary ? '—' : faNum(r.add)}</td>
      <td class="num-del">${r.binary ? 'باینری' : faNum(r.del)}</td>
      <td><a data-f="${esc(r.path)}">نمایش تفاضل</a></td>`;
    tr.querySelector('[data-f]').addEventListener('click', () => showCompareDiff(r.path));
    tbl.appendChild(tr);
  });
  if (rows.length === 1) showCompareDiff(rows[0].path);
}
async function showCompareDiff(file) {
  const from = $('#cpFrom').value, to = $('#cpTo').value;
  const d = await api('POST', '/api/diff', { from, to, file });
  $('#cpDiffCard').classList.remove('hidden');
  $('#cpDiffTitle').textContent = 'تفاضل فایل: ' + file;
  $('#cpDiff').innerHTML = renderDiff(d.text || '(بدون تفاوت)');
}

/* ═══════════ شاخه‌ها ═══════════ */
LOADERS.branches = async function () {
  await loadSummary();
  const j = await api('GET', '/api/refs');
  if (j.error) return;
  S.refs = j;
  const ul = $('#brList');
  ul.innerHTML = '';
  const li = (name, kind, cur, del) => {
    const el = document.createElement('li');
    el.innerHTML = `<span class="name">${esc(name)}</span>
      ${kind === 'remote' ? '<span class="tag">سرور</span>' : kind === 'tag' ? '<span class="tag">برچسب</span>' : ''}
      ${cur ? '<span class="tag">فعلی</span>' : ''}
      ${!cur && kind === 'local' ? `<button class="mini ghost" data-go="${esc(name)}">رفتن به این شاخه</button>` : ''}
      ${del ? `<button class="mini danger-btn" data-del="${esc(name)}">حذف</button>` : ''}`;
    return el;
  };
  (j.local || []).forEach((b) =>
    ul.appendChild(li(b.name, 'local', b.name === j.current, b.name !== j.current)));
  (j.remote || []).forEach((b) => ul.appendChild(li('origin/' + b.name, 'remote', false, false)));
  (j.tags || []).forEach((b) => ul.appendChild(li(b.name, 'tag', false, false)));
  $('#mgCurrent').textContent = j.current || '—';
  const sel = $('#mgBranch');
  sel.innerHTML = '';
  (j.local || []).filter((b) => b.name !== j.current).forEach((b) => {
    const o = document.createElement('option');
    o.value = b.name; o.textContent = b.name;
    sel.appendChild(o);
  });
};

/* ═══════════ ادغام ═══════════ */
LOADERS.merge = async function () {
  await loadSummary();
  await LOADERS.branches();
  const st = await api('GET', '/api/merge/state');
  if (st.merging) {
    showMergePanel(st.conflicts || [], st.otherBranch);
  } else {
    $('#mgPanel').classList.add('hidden');
  }
};
function showMergePanel(conflicts, other) {
  const panel = $('#mgPanel');
  panel.classList.remove('hidden');
  const ul = $('#mgFiles');
  ul.innerHTML = '';
  conflicts.forEach((it) => {
    const li = document.createElement('li');
    li.dataset.path = it.path;
    li.innerHTML = `<span class="badge conf">تعارض</span>
      <span class="path">${esc(it.path)}</span>`;
    li.addEventListener('click', () => pickConflict(it.path));
    ul.appendChild(li);
  });
  $('#mgFinish').classList.add('hidden');
  if (!conflicts.length) {
    $('#mgFileTitle').textContent = '';
    $('#mgEdit').value = '';
    $('#mgView').innerHTML = '';
    $('#mgMarkerInfo').textContent = '';
    $('#mgFinish').classList.remove('hidden');
  }
  if (conflicts.length) pickConflict(conflicts[0].path);
  if (other) toast(`ادغام شاخهٔ ${other} نیمه‌کاره است — تعارض‌ها را حل کنید`);
}
async function pickConflict(path) {
  S.mgFile = path;
  $$('#mgFiles li').forEach((li) => li.classList.toggle('on', li.dataset.path === path));
  $('#mgFileTitle').textContent = path;
  const j = await api('POST', '/api/file/get', { path, ref: 'WORK' });
  const ed = $('#mgEdit');
  if (j.error || j.binary) {
    ed.value = '';
    $('#mgView').innerHTML = j.binary
      ? '<span class="hint">فایل باینری است و قابل ویرایش متنی نیست — نسخهٔ درست را از فایل پروژه جایگزین کنید.</span>'
      : `<span class="hint">${esc(j.error || '')}</span>`;
    return;
  }
  ed.value = j.content || '';
  updateMarkers();
}
function updateMarkers() {
  const txt = $('#mgEdit').value;
  const starts = (txt.match(/^<{7}.*$/gm) || []).length;
  const mids = (txt.match(/^={7}$/gm) || []).length;
  const ends = (txt.match(/^>{7}.*$/gm) || []).length;
  $('#mgMarkerInfo').textContent = starts
    ? `هنوز ${faNum(starts)} بلوک تعارض باز است — بخش‌ها را ویرایش کنید`
    : (txt ? 'هیچ نشان تعارضی باقی نمانده ✓' : '');
  $('#mgMarkerInfo').style.color = starts ? 'var(--warn)' : 'var(--ok)';
  $('#mgView').style.display = starts ? 'block' : 'none';
  $('#mgView').innerHTML = starts ? renderDiff(txt) : '';
}
async function resolveConflict() {
  if (!S.mgFile) return;
  const content = $('#mgEdit').value;
  const starts = (content.match(/^<{7}.*$/gm) || []).length;
  if (starts) {
    toast('هنوز نشان‌های تعارض در فایل مانده است', 'bad');
    return;
  }
  const j = await api('POST', '/api/file/save', { path: S.mgFile, content, stage: true });
  if (j && j.ok) {
    toast('فایل حل و آمادهٔ پایان ادغام شد ✓', 'ok');
    const st = await api('GET', '/api/merge/state');
    if (st.merging) showMergePanel(st.conflicts || [], st.otherBranch);
    else { $('#mgPanel').classList.add('hidden'); await loadSummary(false); }
  }
}
async function runMerge() {
  const b = $('#mgBranch').value;
  if (!b) { toast('شاخه‌ای برای ادغام نیست', 'bad'); return; }
  if (!confirm(`شاخهٔ «${b}» به «${S.status.branch}» ادغام شود؟`)) return;
  const j = await api('POST', '/api/merge', { branch: b });
  const box = $('#mgResult');
  if (j && j.ok) {
    box.innerHTML = `<div class="note ok">ادغام انجام شد ✓ <pre class="diffbox small">${esc(j.output || '')}</pre></div>`;
    toast('ادغام انجام شد ✓', 'ok');
    await loadSummary(false); LOADERS.branches();
  } else if (j && j.conflict) {
    box.innerHTML = `<div class="note">${esc(j.message || '')}</div>`;
    showMergePanel(j.conflicts || []);
  } else if (j) {
    box.innerHTML = `<div class="note bad">${esc(j.error)}</div>`;
  }
}
async function finishMerge() {
  const j = await api('POST', '/api/commit',
    { message: `ادغام شاخه (تکمیل در گیت‌یار) — ${new Date().toLocaleString('fa-IR')}` });
  if (j && j.ok) {
    toast('ادغام کامل شد ✓', 'ok');
    $('#mgPanel').classList.add('hidden');
    await loadSummary(false);
  }
}
async function abortMerge() {
  if (!confirm('کل ادغام لغو شود؟ فایل‌ها به وضعیت قبل از ادغام برمی‌گردند.')) return;
  const j = await api('POST', '/api/merge/abort');
  if (j && j.ok) {
    toast('ادغام لغو شد', 'ok');
    $('#mgPanel').classList.add('hidden');
    await loadSummary(false);
  }
}

/* ═══════════ گیت‌هاب ═══════════ */
LOADERS.github = async function () {
  await loadSummary();
  const has = !!S.remote;
  $('#ghGuide').classList.toggle('hidden', has);
  $('#ghConnected').classList.toggle('hidden', !has);
  if (has) $('#ghUrlShow').textContent = S.remote;
};
async function ghConnect() {
  const url = $('#ghUrl').value.trim();
  if (!url) { toast('آدرس مخزن را وارد کنید', 'bad'); return; }
  const j = await api('POST', '/api/remote/set', { url });
  if (j && j.ok) { toast('اتصال برقرار شد ✓ حالا «ارسال» را بزنید', 'ok'); LOADERS.github(); }
}
async function ghPush(token) {
  const body = {};
  const t = (token || $('#ghToken2')?.value || $('#ghToken')?.value || '').trim();
  if (t) body.token = t;
  toast('در حال ارسال به گیت‌هاب… (اگر پنجرهٔ ورود باز شد، وارد شوید)');
  const j = await api('POST', '/api/push', body);
  const box = $('#ghResult');
  if (j && j.ok) {
    box.innerHTML = '<div class="note ok">ارسال به گیت‌هاب انجام شد ✓ نسخهٔ پشتیبان ابری آماده است.</div>';
    toast('ارسال شد ✓', 'ok');
  } else if (j) {
    box.innerHTML = `<div class="note bad">${esc(j.error)}${j.needAuth ? ' — توکن را در کادر پایین بگذارید و دوباره بزنید.' : ''}</div>`;
  }
}
async function ghPull() {
  toast('در حال دریافت از گیت‌هاب…');
  const j = await api('POST', '/api/pull', {});
  const box = $('#ghResult');
  if (j && j.ok) {
    box.innerHTML = '<div class="note ok">دریافت انجام شد ✓</div>';
    await loadSummary(false);
  } else if (j && j.conflict) {
    box.innerHTML = `<div class="note">${esc(j.message)}</div>`;
    showView('merge');
  } else if (j) {
    box.innerHTML = `<div class="note bad">${esc(j.error)}</div>`;
  }
}
async function ghRemove() {
  if (!confirm('اتصال به مخزن گیت‌هاب قطع شود؟ (تاریخچهٔ محلی حفظ می‌شود)')) return;
  const j = await api('POST', '/api/remote/remove', {});
  if (j && j.ok) { toast('اتصال قطع شد'); LOADERS.github(); }
}

/* ═══════════ چشم‌پوشی ═══════════ */
LOADERS.ignore = async function () {
  await loadSummary();
  const j = await api('GET', '/api/ignore');
  $('#igText').value = j.content || '';
  $('#igState').textContent = j.exists ? 'فایل موجود است' : 'فایل هنوز ساخته نشده';
};
async function igSave() {
  const j = await api('POST', '/api/ignore', { action: 'save', content: $('#igText').value });
  if (j) { toast('ذخیره شد ✓', 'ok'); $('#igState').textContent = 'فایل موجود است'; }
}

/* ═══════════ ترمینال ═══════════ */
LOADERS.term = async function () {
  const j = await api('GET', '/api/termlog');
  const box = $('#tmList');
  box.innerHTML = '';
  (j.items || []).slice().reverse().forEach((it) => {
    const d = document.createElement('div');
    d.className = 'titem ' + (it.rc === 0 ? 'rc0' : 'rcfail');
    d.innerHTML = `<div class="tr"><b>${it.rc === 0 ? '✓ موفق' : '✗ کد ' + it.rc}</b>
      <span>${it.t}</span><span>${esc(it.cwd || '')}</span></div>
      <div class="tc">git ${esc(it.cmd)}</div>
      ${it.err ? `<pre>${esc(it.err)}</pre>` : (it.out ? `<pre>${esc(it.out)}</pre>` : '')}`;
    box.appendChild(d);
  });
  if (!(j.items || []).length) box.innerHTML = '<div class="hint">هنوز دستوری اجرا نشده.</div>';
};

/* ═══════════ پشتیبان‌گیری فوری ═══════════ */
async function doBackup() {
  toast('در حال پشتیبان‌گیری…');
  const j = await api('POST', '/api/backup');
  const box = $('#hBackupResult');
  if (j && j.error) {
    box.innerHTML = `<div class="note bad">${esc(j.error)}</div>`;
    return;
  }
  if (j && j.steps) {
    const rows = j.steps.map((s) => `
      <div class="rs ${s.ok ? 'ok' : 'bad'}"><span class="mark">${s.ok ? '✓' : '✗'}</span>
      <span class="st">${esc(s.step)}</span>
      ${s.detail ? `<span class="dt">${esc(s.detail)}</span>` : ''}</div>`).join('');
    box.innerHTML = `<div class="result-steps">${rows}</div>`;
    const allOk = j.steps.every((s) => s.ok);
    toast(allOk ? 'پشتیبان‌گیری کامل شد ✓' : 'پشتیبان‌گیری با نکته انجام شد (جزئیات را ببینید)',
          allOk ? 'ok' : '');
    await loadSummary(false);
  }
}

/* ═══════════ راه‌اندازی و اتصال‌ها ═══════════ */
function bind() {
  $$('#nav button').forEach((b) => b.addEventListener('click', () => showView(b.dataset.view)));
  $('#refreshBtn').addEventListener('click', () => { loadSummary(false); showView(currentView()); });
  $('#themeBtn').addEventListener('click', () => {
    const cur = document.documentElement.getAttribute('data-theme');
    const nxt = cur === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', nxt);
    try { localStorage.setItem('gy-theme', nxt); } catch (e) {}
  });

  async function pickBrowseFolder() {
    const j = await api('POST', '/api/pick-folder', {});
    if (j && j.ok && j.path) {
      $('#pickPath').value = j.path;
      openRepo();
    } else if (j && j.ok) {
      /* در پنجرهٔ ویندوز انصراف داده شد */
    } else {
      toast((j && j.error) || 'پنجرهٔ انتخاب پوشه در دسترس نیست؛ مسیر را دستی وارد کنید.', 'err');
      $('#pickPath').focus();
    }
  }
  $('#pickBrowse').addEventListener('click', pickBrowseFolder);
  $('#pickOpen').addEventListener('click', openRepo);
  $('#pickInit').addEventListener('click', initBackend);
  $('#pickPath').addEventListener('keydown', (e) => { if (e.key === 'Enter') openRepo(); });
  $('#idSave').addEventListener('click', async () => {
    const j = await api('POST', '/api/identity',
      { name: $('#idName').value.trim(), email: $('#idEmail').value.trim() });
    if (j && (j.name || j.email)) toast('هویت ذخیره شد ✓', 'ok');
  });

  $('#hBackup').addEventListener('click', doBackup);
  $('#hGoCommit').addEventListener('click', () => showView('commit'));
  $('#hGoGithub').addEventListener('click', () => showView('github'));

  document.addEventListener('click', (e) => {
    const t = e.target.closest('[data-st],[data-un],[data-stageall2],[data-stageall3],[data-unall],[data-gomerge],[data-goinbox],[data-br],[data-go],[data-del],[data-incmp],[data-inmv]');
    if (!t) return;
    if (t.dataset.st !== undefined && t.dataset.st) stageFiles([t.dataset.st]);
    else if (t.dataset.un !== undefined && t.dataset.un) unstageFiles([t.dataset.un]);
    else if (t.hasAttribute('data-stageall2') || t.hasAttribute('data-stageall3')) {
      const st = S.status || {};
      const list = t.hasAttribute('data-stageall2') ? (st.unstaged || []) : (st.untracked || []);
      stageFiles(list.map((x) => x.path));
    }
    else if (t.hasAttribute('data-unall')) {
      const st = S.status || {};
      unstageFiles((st.staged || []).map((x) => x.path));
    }
    else if (t.hasAttribute('data-gomerge')) showView('merge');
    else if (t.hasAttribute('data-goinbox')) showView('inbox');
    else if (t.dataset.incmp !== undefined && t.dataset.incmp) inboxCompare(t.dataset.incmp);
    else if (t.dataset.inmv !== undefined && t.dataset.inmv) inboxTransferFiles([t.dataset.inmv]);
    else if (t.dataset.br) { $('#brName').value = t.dataset.br; $('#brName').focus(); }
    else if (t.dataset.go) api('POST', '/api/branch/switch', { name: t.dataset.go })
      .then(async (j) => { if (j && j.ok) { toast('شاخه عوض شد ✓', 'ok'); await loadSummary(false); LOADERS.branches(); } });
    else if (t.dataset.del) {
      if (confirm(`شاخهٔ «${t.dataset.del}» حذف شود؟ (نسخه‌هایش تا قبل از حذف در جایی دیگر ثبت شده باشند قابل بازیابی‌اند)`))
        api('POST', '/api/branch/delete', { name: t.dataset.del })
          .then(async (j) => { if (j && j.ok) { toast('حذف شد', 'ok'); LOADERS.branches(); } });
    }
  });
  const diffBtn = e2 => {
    const t = e2.target.closest('[data-diff]');
    if (!t) return;
    showView('compare');
    setTimeout(() => {
      $('#cpFrom').value = 'HEAD'; $('#cpTo').value = 'WORK';
      showCompareDiff(t.dataset.diff);
    }, 250);
  };
  document.addEventListener('click', diffBtn);

  $('#cCommit').addEventListener('click', doCommit);

  $('#cpRun').addEventListener('click', runCompare);

  $('#brCreate').addEventListener('click', async () => {
    const name = $('#brName').value.trim();
    if (!name) { toast('نام شاخه را بنویسید', 'bad'); return; }
    const j = await api('POST', '/api/branch/create', { name });
    if (j && j.ok) {
      toast(`شاخهٔ ${name} ساخته شد ✓ (برای کار روی آن، «رفتن به این شاخه» را بزنید)`, 'ok');
      $('#brName').value = '';
      LOADERS.branches();
    }
  });

  $('#mgRun').addEventListener('click', runMerge);
  $('#mgEdit').addEventListener('input', updateMarkers);
  $('#mgResolve').addEventListener('click', resolveConflict);
  $('#mgFinish').addEventListener('click', finishMerge);
  $('#mgAbort').addEventListener('click', abortMerge);

  $('#ghConnect').addEventListener('click', ghConnect);
  $('#ghPush').addEventListener('click', () => ghPush());
  $('#ghPull').addEventListener('click', ghPull);
  $('#ghRemove').addEventListener('click', ghRemove);

  $('#igSave').addEventListener('click', igSave);
  $('#igTemplate').addEventListener('click', () => { $('#igText').value = GITIGNORE_TEMPLATE; });

  /* ── صندوق فایل‌های نو ── */
  $('#inBrowse').addEventListener('click', async () => {
    const body = { title: 'پوشهٔ فایل‌های ساخته‌شده با هوش مصنوعی را انتخاب کنید' };
    const cur = $('#inPath').value.trim();
    if (cur) body.initial = cur;
    const j = await api('POST', '/api/pick-folder', body);
    if (j && j.ok && j.path) {
      $('#inPath').value = j.path;
      await api('POST', '/api/inbox/set', { path: j.path });
      inboxScan();
    } else if (j && j.ok) {
      /* کاربر در پنجرهٔ ویندوز انصراف داد */
    } else {
      toast((j && j.error) || 'پنجرهٔ انتخاب پوشه در دسترس نیست؛ مسیر را دستی وارد کنید.', 'err');
      $('#inPath').focus();
    }
  });
  $('#inScan').addEventListener('click', async () => {
    const p = $('#inPath').value.trim();
    if (!p) { toast('اول پوشهٔ فایل‌های نو را انتخاب کنید', 'bad'); return; }
    await api('POST', '/api/inbox/set', { path: p });   /* به‌خاطرسپاری برای اجرای بعدی */
    inboxScan();
  });
  $('#inPath').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('#inScan').click(); });
  $('#inSelAll').addEventListener('click', () =>
    $$('#inBody input.inChk').forEach((c) => { c.checked = true; }));
  $('#inSelNone').addEventListener('click', () =>
    $$('#inBody input.inChk').forEach((c) => { c.checked = false; }));
  $('#inTransfer').addEventListener('click', () =>
    inboxTransferFiles($$('#inBody input.inChk:checked').map((c) => c.dataset.rel)));
  $('#inGoCommit').addEventListener('click', () => showView('commit'));
}

function currentView() {
  const h = location.hash.replace('#', '');
  return ['home','inbox','commit','history','compare','branches','merge','github','ignore','term'].includes(h) ? h : 'home';
}

async function boot() {
  const env = await api('GET', '/api/env');
  S.env = env;
  if (!env.git) $('#gitMissing').classList.remove('hidden');
  if (env.defaultPath) $('#pickPath').value = env.defaultPath;
  if (env.inboxPath) $('#inPath').value = env.inboxPath;
  bind();
  await loadSummary(false);
  showView(currentView());
  /* اگر ادغام نیمه‌کاره باز است، کاربر را هدایت کن */
  if (S.merging) setTimeout(() => showView('merge'), 400);
}
document.addEventListener('DOMContentLoaded', boot);

