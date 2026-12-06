let reportResultsWindow = null;
const $ = id => document.getElementById(id);
let sessionRepository = '';
let sessionServer = '';
let sessionGeneration = '';
let sessionEpoch = 0;
let pendingOperations = 0;
let chats = [];
let active = null;
let scan = null;
let scanning = false;
let pauseScan = false;
let scanKey = '';
let documentsPage = 1;
let hasMoreDocuments = false;
let historySaved = true;
// Chats are saved on the server per account (2026-12-03): signing in again, the silent sign-in about every
// 30 minutes and signing out no longer empty the history. The side list arrives without answers; a chat's
// messages load when it is opened (messages: null until then).
let historyEnabled = true;
let historyProblem = '';
const saveTimers = new Map();
// Answers read back from the server, as opposed to answered on this page: shown with their date and a refresh button.
let savedMessages = new WeakSet();
const activeRequests = new Set();
// Each chat runs its own question (chat id → its stop controller): a new chat can ask while another is
// answering, and the stop button stops only the open chat's question (2026-11-03). The server still runs
// one Laserfiche search at a time per session.
const runningQuestions = new Map();
let signingOut = false;
// Saves one chat on the server shortly after it changes. Saves of one chat run one after another, so an
// older copy never lands after a newer one. A question still waiting is stored as stopped (the server does it).
function saveChat(chat, delay = 400) {
  if (!historyEnabled || !chat?.messages?.length) return;
  const epoch = sessionEpoch;
  clearTimeout(saveTimers.get(chat.id));
  saveTimers.set(chat.id, setTimeout(() => { if (epoch === sessionEpoch) putChat(chat); }, delay));
}
function putChat(chat, keepalive = false) {
  saveTimers.delete(chat.id);
  const epoch = sessionEpoch;
  const body = JSON.stringify({ title: chat.title, messages: chat.messages });
  chat.saving = (chat.saving || Promise.resolve()).then(async () => {
    if (epoch !== sessionEpoch) return;
    try {
      await api(`/api/chats/${encodeURIComponent(chat.id)}`, { method: 'POST', keepalive: keepalive && body.length < 60000,
        headers: { 'Content-Type': 'application/json' }, body });
      if (epoch === sessionEpoch && !historySaved) { historySaved = true; historyProblem = ''; if (chat.id === active) renderMessages(); }
    } catch (error) {
      if (epoch !== sessionEpoch) return;
      historySaved = false;
      historyProblem = error.message;
      if (chat.id === active) renderMessages();
    }
  });
  return chat.saving;
}
// Sends every chat still waiting to be saved now (before signing out or signing in again).
function flushChats(keepalive = false) {
  const waiting = chats.filter(chat => saveTimers.has(chat.id));
  waiting.forEach(chat => clearTimeout(saveTimers.get(chat.id)));
  return Promise.all(waiting.map(chat => putChat(chat, keepalive)));
}
function save() { flushChats(true); }
function chatQuestions(chat) {
  return chat.messages ? chat.messages.filter(message => message.role === 'user' && message.text).map(message => message.text) : chat.questions || [];
}
async function loadChats() {
  const epoch = sessionEpoch;
  try {
    const result = await api('/api/chats');
    if (epoch !== sessionEpoch) return;
    historyEnabled = result.enabled !== false;
    historyProblem = historyEnabled ? '' : 'حفظ المحادثات غير مفعّل في هذا الخادم؛ تبقى المحادثة حتى إغلاق الصفحة.';
    const loaded = (result.chats || []).map(chat => ({ id: chat.id, title: chat.title, at: Date.parse(chat.updatedAt) || 0,
      questions: chat.questions || [], messages: null }));
    // A chat begun on this page before the list arrived stays first.
    chats = [...chats.filter(chat => chat.messages && !loaded.some(item => item.id === chat.id)), ...loaded];
  } catch (error) {
    if (epoch !== sessionEpoch) return;
    historyProblem = `تعذر تحميل المحادثات المحفوظة: ${error.message}`;
  }
  renderHistory();
  renderMessages();
}
// Reads a chat's messages the first time it is opened.
function loadChat(chat) {
  if (chat.messages || chat.loading) return chat.loading;
  const epoch = sessionEpoch;
  chat.loading = api(`/api/chats/${encodeURIComponent(chat.id)}`).then(result => {
    if (epoch !== sessionEpoch) return;
    chat.messages = Array.isArray(result.messages) ? result.messages : [];
    chat.messages.forEach(message => { if (message.role === 'assistant') savedMessages.add(message); });
    chat.loadError = '';
  }).catch(error => {
    if (epoch !== sessionEpoch) return;
    chat.loadError = error.status === 404 ? 'هذه المحادثة لم تعد موجودة.' : `تعذر فتح المحادثة: ${error.message}`;
  }).finally(() => {
    chat.loading = null;
    if (epoch === sessionEpoch && chat.id === active) { renderHistory(); renderMessages(); }
  });
  return chat.loading;
}
function forgetLocalHistory() {
  // Chats used to be kept in this browser; they are on the server now. Remove the old copies.
  try {
    for (const key of Object.keys(localStorage))
      if (key.startsWith('laserfiche-reports-chat-v')) localStorage.removeItem(key);
  } catch {}
}
function el(tag, className, value) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (value) node.textContent = ReportsMarkdown.clean(value);
  return node;
}
// Customers never see « » (2026-12-06): every text and tooltip that reaches the page loses them here, whether it came
// from the server, the model, a saved chat or an error message. Saved chats keep them, so a reply to a clarification
// is still matched against the saved text. Only the question box keeps what the user is typing.
(function withoutGuillemets() {
  const marked = /[«»]/, attributes = ['title', 'aria-label', 'placeholder', 'alt'];
  const fixText = node => {
    if (marked.test(node.data) && node.parentNode?.nodeName !== 'TEXTAREA') node.data = ReportsMarkdown.clean(node.data);
  };
  const fixAttributes = element => {
    for (const name of attributes) {
      const value = element.getAttribute(name);
      if (value && marked.test(value)) element.setAttribute(name, ReportsMarkdown.clean(value));
    }
  };
  const sweep = node => {
    if (node.nodeType === Node.TEXT_NODE) { fixText(node); return; }
    if (node.nodeType !== Node.ELEMENT_NODE) return;
    fixAttributes(node);
    node.querySelectorAll('[title],[aria-label],[placeholder],[alt]').forEach(fixAttributes);
    const texts = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
    while (texts.nextNode()) fixText(texts.currentNode);
  };
  new MutationObserver(records => {
    for (const record of records) {
      if (record.type === 'characterData') fixText(record.target);
      else if (record.type === 'attributes') fixAttributes(record.target);
      else record.addedNodes.forEach(sweep);
    }
  }).observe(document.documentElement, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: attributes });
  sweep(document.documentElement);
})();
async function api(url, options) {
  const epoch = sessionEpoch;
  const headers = new Headers(options?.headers || {});
  if (sessionRepository) headers.set('X-Reports-Repository', sessionRepository);
  if (sessionGeneration) headers.set('X-Reports-Session', sessionGeneration);
  const controller = new AbortController();
  const timeout = AbortSignal.timeout(3600000);
  activeRequests.add(controller);
  let response, body;
  try {
    response = await fetch(url, { ...options, headers, signal: options?.signal
      ? AbortSignal.any([controller.signal, options.signal, timeout]) : AbortSignal.any([controller.signal, timeout]) });
    body = await response.json().catch(() => ({}));
  } catch (error) {
    if (timeout.aborted) throw new Error('انتهت مهلة الطلب المحددة بساعة. أعد المحاولة أو ضيّق نطاق التقرير.');
    // The browser's own text (Failed to fetch) never reaches the customer (2026-12-06).
    if (error?.name === 'TypeError') throw new Error('تعذر الاتصال بخادم التقارير. تأكد من الاتصال ثم أعد المحاولة.');
    throw error;
  } finally { activeRequests.delete(controller); }
  if (epoch !== sessionEpoch) throw new Error('تغيّرت جلسة المستودع؛ تم تجاهل نتيجة الطلب السابق.');
  // A question signs in again itself and is resent; any other request signs in again silently when it can.
  if ((response.status === 401 || response.status === 409 && body.error === 'session_scope_changed') && url !== '/api/session/login' &&
    !(response.status === 401 && url !== '/api/reports/chat' && signInAgainSilently())) showLogin();
  // Reports was taken away in the Admin Portal while the page was open.
  if (response.status === 403 && body.error === 'portal_access_denied') showNoAccess(body.message);
  if (!response.ok) {
    const error = new Error(body.detail || body.message || body.error ||
      `HTTP ${response.status} — راجع سجل التطبيق لمعرفة السبب`);
    error.status = response.status;
    error.diagnosticId = body.diagnosticId;
    error.code = body.error;
    throw error;
  }
  return body;
}
function openSession(username, repository, server, generation) {
  sessionGeneration = generation || '';
  sessionEpoch++;
  document.dispatchEvent(new CustomEvent('reports-session-cleared'));
  sessionRepository = repository || '';
  sessionServer = server || '';
  $('active-repository').textContent = sessionRepository || 'غير محدد';
  $('signed-in-user').textContent = username || '—';
  chooseRepository(sessionRepository);
  documentsPage = 1;
  $('documents').replaceChildren();
  $('statuses').replaceChildren();
  $('ingest-result').textContent = '';
  const identity = [sessionServer, sessionRepository, username].map(value => encodeURIComponent(value.toLowerCase())).join(':');
  // Scan inventories contain document names and stay in the browser for the SAME server session only.
  // Chats are on the server, per account, and come back after every sign-in (loadChats).
  const sessionIdentity = encodeURIComponent(sessionGeneration);
  try { localStorage.removeItem(`laserfiche-reports-scan-v2:${identity}`); } catch {}
  forgetLocalHistory();
  historySaved = true;
  historyEnabled = true;
  historyProblem = '';
  saveTimers.forEach(timer => clearTimeout(timer));
  saveTimers.clear();
  savedMessages = new WeakSet();
  scanKey = `laserfiche-reports-scan-v3:${identity}:${sessionIdentity}`;
  chats = [];
  try { scan = JSON.parse(localStorage.getItem(scanKey) || 'null'); }
  catch { scan = null; }
  chats.forEach(chat => chat.messages.forEach(message => { if (message.role === 'assistant') message.needsRevalidation = true; }));
  // Inventories cannot be restored without re-reading their complete dependencies.
  scan = null;
  active = null;
  $('login-layer').classList.add('hidden');
  document.dispatchEvent(new CustomEvent('reports-session-opened'));
  renderHistory();
  renderMessages();
  renderScan();
  return loadChats();
}
// LFDS single sign-on: the server redirects through the Repository API and back.
let ssoEnabled = false;
const ssoErrors = {
  provider: 'رفض Laserfiche طلب الدخول الموحد. حاول مرة أخرى أو ادخل بحساب آخر.',
  state: 'انتهت صلاحية محاولة الدخول. اضغط زر الدخول مرة أخرى.',
  exchange: 'تعذر إكمال الدخول الموحد مع Laserfiche. راجع سجل التطبيق.',
  configuration: 'إعدادات الدخول الموحد غير مكتملة. راجع appsettings.Local.json.',
  repository: 'اسم المستودع غير صالح.',
  denied: 'ليس لديك صلاحية على هذا المستودع. اطلبها من مسؤول النظام، أو اختر مستودعًا آخر.'
};
function startSso(otherAccount) {
  const repository = $('repository-id').value.trim();
  // Named in the no-access message if Laserfiche refuses this repository and the page comes back.
  try { sessionStorage.setItem('reports-sso-target', repository); } catch {}
  location.href = '/login/StartSso?repository=' + encodeURIComponent(repository) +
    (otherAccount ? '&forceLogin=true' : '');
}
// The repository picker (chosen 2026-12-06): the repositories come from Laserfiche to choose from, never typed.
// The Admin Portal is asked before the page leaves the open repository; a refusal stays on this card.
let repositoryChoices = [];
const sameRepository = (a, b) => String(a || '').toLowerCase() === String(b || '').toLowerCase();
function chooseRepository(id, list = repositoryChoices) {
  const entries = [];
  for (const repo of list) if (repo?.id && !entries.some(entry => sameRepository(entry.id, repo.id))) entries.push(repo);
  if (id && !entries.some(entry => sameRepository(entry.id, id))) entries.unshift({ id, name: id });
  repositoryChoices = entries;
  const select = $('repository-id');
  select.replaceChildren(...entries.map(repo => {
    const option = el('option', '', repositoryLabel(repo));
    option.value = repo.id;
    return option;
  }));
  const chosen = entries.find(entry => sameRepository(entry.id, id)) || entries[0];
  select.value = chosen ? chosen.id : '';
  renderRepositoryMenu();
}
const repositoryLabel = repo => repo.name && !sameRepository(repo.name, repo.id) ? `${repo.name} (${repo.id})` : repo.id;
// The styled list over the hidden select (asked 2026-12-06, the browser's own list looked plain): the select
// still holds the value and fires change, so the rest of the page reads it as before.
let repositoryActive = -1;
function renderRepositoryMenu() {
  const select = $('repository-id');
  const chosen = repositoryChoices.find(repo => sameRepository(repo.id, select.value));
  $('repository-button-text').textContent = chosen ? repositoryLabel(chosen) : 'اختر مستودعًا';
  $('repository-menu').replaceChildren(...repositoryChoices.map((repo, index) => {
    const item = el('li', 'repository-option');
    item.id = `repository-option-${index}`;
    item.setAttribute('role', 'option');
    item.setAttribute('aria-selected', String(sameRepository(repo.id, select.value)));
    item.append(icon('db'), el('span', 'repository-name', repositoryLabel(repo)));
    if (sameRepository(repo.id, sessionRepository)) {
      const badge = el('span', 'repository-current');
      badge.append(icon('check'), document.createTextNode('الحالي'));
      item.append(badge);
    }
    item.addEventListener('mousedown', event => event.preventDefault());
    item.addEventListener('mousemove', () => { if (repositoryActive !== index) setActiveRepository(index); });
    item.addEventListener('click', () => pickRepository(repo.id));
    return item;
  }));
}
function setActiveRepository(index) {
  const items = [...$('repository-menu').children];
  repositoryActive = index;
  items.forEach((item, position) => item.classList.toggle('active', position === index));
  if (!items[index]) return;
  $('repository-menu').setAttribute('aria-activedescendant', items[index].id);
  items[index].scrollIntoView({ block: 'nearest' });
}
function openRepositoryMenu() {
  if (!repositoryChoices.length) return;
  $('repository-menu').classList.remove('hidden');
  $('repository-button').setAttribute('aria-expanded', 'true');
  setActiveRepository(Math.max(0, repositoryChoices.findIndex(repo => sameRepository(repo.id, $('repository-id').value))));
  $('repository-menu').focus();
}
function closeRepositoryMenu(focusButton = true) {
  if ($('repository-menu').classList.contains('hidden')) return;
  $('repository-menu').classList.add('hidden');
  $('repository-menu').removeAttribute('aria-activedescendant');
  $('repository-button').setAttribute('aria-expanded', 'false');
  if (focusButton) $('repository-button').focus();
}
function pickRepository(id) {
  const select = $('repository-id');
  const changed = !sameRepository(select.value, id);
  select.value = repositoryChoices.find(repo => sameRepository(repo.id, id))?.id ?? select.value;
  renderRepositoryMenu();
  closeRepositoryMenu();
  if (changed) select.dispatchEvent(new Event('change'));
}
$('repository-button').onclick = () => $('repository-menu').classList.contains('hidden') ? openRepositoryMenu() : closeRepositoryMenu();
$('repository-button').addEventListener('keydown', event => {
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); openRepositoryMenu(); }
});
$('repository-menu').addEventListener('keydown', event => {
  const last = repositoryChoices.length - 1;
  const moves = { ArrowDown: Math.min(last, repositoryActive + 1), ArrowUp: Math.max(0, repositoryActive - 1), Home: 0, End: last };
  if (event.key in moves) { event.preventDefault(); setActiveRepository(moves[event.key]); }
  else if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault();
    if (repositoryChoices[repositoryActive]) pickRepository(repositoryChoices[repositoryActive].id);
  }
  // Escape closes only the list; the next Escape closes the picker.
  else if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); closeRepositoryMenu(); }
  else if (event.key === 'Tab') closeRepositoryMenu(false);
});
$('repository-menu').addEventListener('focusout', event => {
  if (event.relatedTarget !== $('repository-button')) closeRepositoryMenu(false);
});
document.addEventListener('click', event => { if (!event.target.closest?.('.repository-picker')) closeRepositoryMenu(false); });
async function loadRepositoryChoices() {
  try {
    const answer = await api('/api/repository-picker/list');
    chooseRepository($('repository-id').value || answer.current, answer.repositories || []);
    if (!answer.complete && sessionRepository && $('login-error').textContent === '')
      $('login-error').textContent = 'تعذر جلب قائمة المستودعات من Laserfiche، فيظهر المستودع الحالي فقط. أعد فتح النافذة بعد قليل.';
  } catch {}
}
// Right under the list, as in the approved design; one message at a time.
function showRepositoryProblem(message) {
  $('login-error').textContent = '';
  $('repository-problem').textContent = message;
  $('repository-problem').classList.toggle('hidden', !message);
  $('repository-button').classList.toggle('denied', !!message);
}
function noAccessMessage(repository) {
  if (!repository) return ssoErrors.denied;
  return `ليس لديك صلاحية على مستودع ${repository}. اطلبها من مسؤول النظام، أو اختر مستودعًا آخر.` +
    (sessionRepository && !sameRepository(sessionRepository, repository) ? ` ما زلت تعمل على ${sessionRepository}.` : '');
}
async function openChosenRepository() {
  const chosen = $('repository-id').value.trim();
  if (!chosen) { $('login-error').textContent = 'اختر مستودعًا من القائمة.'; return; }
  if (!$('login-back').classList.contains('hidden') && sameRepository(chosen, sessionRepository)) { closeRepositoryPicker(); return; }
  showRepositoryProblem('');
  $('sso-login').disabled = true;
  try {
    const answer = await api('/api/repository-picker/access?repository=' + encodeURIComponent(chosen));
    if (answer.access === 'denied') { showRepositoryProblem(noAccessMessage(chosen)); return; }
    if (answer.access === 'unavailable') {
      showRepositoryProblem(`تعذر التحقق من صلاحيتك على مستودع ${chosen}. أعد المحاولة بعد قليل.`);
      return;
    }
  } catch {
    showRepositoryProblem(`تعذر التحقق من صلاحيتك على مستودع ${chosen}. تأكد من الاتصال بالخادم ثم أعد المحاولة.`);
    return;
  } finally { $('sso-login').disabled = false; }
  startSso(false);
}
$('repository-id').addEventListener('change', () => showRepositoryProblem(''));
// At most one automatic sign-in a minute, so a failing sign-in cannot loop.
function allowAutoSso() {
  let last = 0;
  try { last = Number(sessionStorage.getItem('reports-sso-auto')) || 0; } catch {}
  if (Date.now() - last <= 60000) return false;
  try { sessionStorage.setItem('reports-sso-auto', String(Date.now())); } catch {}
  return true;
}
// A Repository API sign-in ends about 30 minutes after it starts (15-minute tokens whose renewals keep the
// first expiry), and a site restart ends every session. LFDS is still signed in, so signing in again is
// silent; the page comes back to the same chat with the unsent text (sign-in screen at 08:22, 2026-10-28).
function signInAgainSilently() {
  if (!ssoEnabled || !allowAutoSso()) return false;
  try { sessionStorage.setItem('reports-resume', JSON.stringify({ chat: active, draft: $('question').value })); } catch {}
  save();
  startSso(false);
  return true;
}
// The sign-in card is also the repository picker. Opened from the repository button over a working session it
// offers a way back; signed out or after a session ended there is nothing to go back to.
function showLogin(switching = false) {
  $('login-layer').classList.remove('hidden');
  $('login-back').classList.toggle('hidden', !switching);
  $('login-title').textContent = switching ? 'تغيير المستودع' : 'الدخول إلى Laserfiche Reports';
  $('sso-login').textContent = switching ? 'فتح هذا المستودع' : 'الدخول بحساب Laserfiche';
  $('login-hint').textContent = switching ? `المستودع الحالي: ${sessionRepository}. اختر مستودعًا من القائمة، أو ارجع بدون تغيير.`
    : 'استخدم حساب Laserfiche للوصول إلى الوثائق المسموح لك بها.';
}
// Reports is given per repository in the Admin Portal. Without it the card stays up with the reason:
// try again once it is given, or sign in with another account.
function showNoAccess(message, title = 'لا توجد صلاحية') {
  showLogin();
  $('login-title').textContent = title;
  $('login-hint').textContent = message || 'لا تملك صلاحية التقارير في هذا المستودع. اطلبها من مسؤول بوابة الإدارة.';
  $('sso-login').textContent = 'إعادة المحاولة';
  showRepositoryProblem('');
}
function applyLoginMode() {
  $('sso-panel').classList.toggle('hidden', !ssoEnabled);
  $('password-panel').classList.toggle('hidden', ssoEnabled);
  $('username').required = $('password').required = !ssoEnabled;
}
$('sso-other-account').onclick = () => startSso(true);
$('login-form').onsubmit = async event => {
  event.preventDefault();
  if (ssoEnabled) { openChosenRepository(); return; }
  $('login-submit').disabled = true;
  $('login-error').textContent = '';
  try {
    const username = $('username').value.trim();
    const session = await api('/api/session/login', { method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password: $('password').value, repositoryId: $('repository-id').value.trim() }) });
    $('password').value = '';
    openSession(session.username || username, session.repository, session.server, session.generation);
  } catch (error) { $('login-error').textContent = `تعذر تسجيل الدخول: ${error.message}`; }
  finally { $('login-submit').disabled = false; }
};
$('logout').onclick = async () => {
  if (signingOut) return;
  signingOut = true;
  $('logout').disabled = true;
  pauseScan = true;
  // Chats are kept on the server for the next sign-in; send what is still waiting first.
  await Promise.race([flushChats(), new Promise(resolve => setTimeout(resolve, 3000))]);
  for (const controller of activeRequests) controller.abort();
  try {
    await api('/api/session/logout', { method: 'POST' });
    sessionEpoch++;
    document.dispatchEvent(new CustomEvent('reports-session-cleared'));
    // Remove the scan state acquired during the signed-out session. Saved chats stay on the server and
    // show again, dated, after this account signs in again.
    try { localStorage.removeItem(scanKey); } catch {}
    saveTimers.forEach(timer => clearTimeout(timer));
    saveTimers.clear();
    scanKey = '';
    sessionRepository = ''; sessionGeneration = ''; sessionServer = '';
    chats = []; active = null; scan = null;
    $('password').value = '';
    if ($('audit-password')) $('audit-password').value = '';
    if (reportResultsWindow && !reportResultsWindow.closed) reportResultsWindow.close();
    renderHistory(); renderMessages();
    window.close();
    window.location.replace('/signed-out.html');
  } catch (error) {
    $('login-error').textContent = `تعذر تأكيد تسجيل الخروج: ${error.message}. حاول مرة أخرى.`;
    showLogin();
    signingOut = false;
    $('logout').disabled = false;
  }
};

// The white sidebar (chosen 2026-10-29): search, ready reports by group, the latest questions, and a footer with
// every conversation and «حذف الباقي». A ready report runs at once in a new conversation.
const readyReports = [
  ['الوثائق', [
    ['table', 'الوثائق التي أنشئت هذا الشهر', 'اعرض الوثائق التي أنشئت هذا الشهر', 'جدول'],
    ['table', 'الوثائق التي تم تعديلها الشهر الماضي', 'اعرض الوثائق التي تم تعديلها الشهر الماضي', 'جدول'],
    ['table', 'الوثائق في مجلد الوارد', 'اعرض الوثائق في مجلد الوارد', 'جدول'],
    ['hash', 'كم عدد الوثائق في المستودع؟', 'كم عدد الوثائق في المستودع؟', 'عدد']]],
  // Tag and template filters are left out: the planner returned the whole repository for them (2026-10-29).
  ['الأرشيف والسجلات', [
    ['chart', 'عدد الوثائق حسب القالب', 'كم عدد الوثائق حسب القالب؟', 'إحصائية'],
    ['chart', 'عدد الوثائق في كل شهر', 'كم عدد الوثائق التي أنشئت في كل شهر؟', 'إحصائية'],
    ['trash', 'الوثائق المحذوفة هذا الأسبوع', 'ما الوثائق التي تم حذفها هذا الأسبوع؟', 'جدول'],
    ['file', 'الحقول والقوالب المتاحة للبحث', 'ما الحقول والقوالب المتاحة للبحث؟', 'قائمة']]]
];
const RECENT_LIMIT = 5;
let showAllChats = false;
function sideIcon(name) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg'), use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
  svg.setAttribute('class', 'icon'); svg.setAttribute('aria-hidden', 'true');
  use.setAttribute('href', `#i-${name}`); svg.append(use);
  return svg;
}
function whenAsked(time) {
  if (!time) return '';
  const day = date => new Date(date.getFullYear(), date.getMonth(), date.getDate());
  const days = Math.round((day(new Date()) - day(new Date(time))) / 86400000);
  return days <= 0 ? 'اليوم' : days === 1 ? 'أمس' : days === 2 ? 'منذ يومين' : days <= 10 ? `منذ ${days} أيام` : new Date(time).toLocaleDateString('ar-EG', { day: 'numeric', month: 'short' });
}
// A ready report opens its own chat, so it runs even while another chat is answering.
function runReadyReport(question) {
  active = null;
  $('side-search').value = '';
  showTab('chat');
  $('question').value = question;
  $('ask-form').requestSubmit();
}
function renderHistory() {
  const search = arabicKey($('side-search').value);
  const matches = text => !search || arabicKey(text).includes(search);
  const openChat = chats.find(chat => chat.id === active);
  const opened = openChat && chatQuestions(openChat)[0];
  $('ready-reports').replaceChildren();
  for (const [group, reports] of readyReports) {
    const shown = reports.filter(([, label, question]) => matches(label) || matches(question));
    if (!shown.length) continue;
    $('ready-reports').append(el('h3', 'side-group', group));
    for (const [icon, label, question, kind] of shown) {
      const button = el('button', question === opened ? 'ready-report selected' : 'ready-report');
      button.type = 'button'; button.title = question;
      button.append(sideIcon(icon), el('span', 'side-label', label), el('span', 'side-meta', kind));
      button.onclick = () => runReadyReport(question);
      $('ready-reports').append(button);
    }
  }
  $('history').replaceChildren();
  // Search covers every saved chat: its title and every question asked in it.
  const found = chats.filter(chat => matches(chat.title) || (search && chatQuestions(chat).some(matches)));
  const listed = search || showAllChats ? found : found.slice(0, RECENT_LIMIT);
  $('history-heading').textContent = showAllChats && !search ? 'كل المحادثات' : 'أسئلتك الأخيرة';
  $('history-heading').classList.toggle('hidden', !listed.length);
  $('side-empty').classList.toggle('hidden', !search || listed.length > 0 || $('ready-reports').childElementCount > 0);
  const all = $('all-chats');
  all.textContent = showAllChats ? 'عرض الأحدث فقط' : `كل المحادثات (${chats.length})`;
  all.classList.toggle('hidden', chats.length <= RECENT_LIMIT && !showAllChats);
  listed.forEach(chat => {
    const button = el('button', chat.id === active ? 'selected' : '');
    button.append(sideIcon('clock'), el('span', 'side-label', chat.title), el('span', 'side-meta', whenAsked(chat.at)));
    button.onclick = () => { active = chat.id; chat.messages.forEach(message => { if (message.role === 'assistant' && message.kind !== 'error' && !message.pending) message.needsRevalidation = true; }); renderHistory(); renderMessages(); showTab('chat'); };
    button.classList.add('history-open');
    button.title = chat.title;
    const row = el('div', chat.id === active ? 'history-row selected' : 'history-row');
    const remove = el('button', 'history-delete', '×');
    remove.type = 'button'; remove.title = 'حذف المحادثة';
    remove.setAttribute('aria-label', `حذف المحادثة: ${chat.title}`);
    remove.onclick = () => deleteChat(chat);
    row.append(button, remove); $('history').append(row);
  });
  const clear = $('clear-history');
  clearTimeout(clearConfirmTimer);
  delete clear.dataset.confirm;
  clear.classList.toggle('hidden', !chats.some(chat => chat.id !== active));
  clear.textContent = active ? 'حذف الباقي' : 'حذف الكل';
  clear.title = active ? 'حذف كل المحادثات ما عدا المفتوحة الآن' : 'حذف كل المحادثات';
}
// Deletes every conversation except the open one. The first click asks, the second deletes (2026-10-28).
let clearConfirmTimer = 0;
$('clear-history').onclick = () => {
  const clear = $('clear-history');
  if (!clear.dataset.confirm) {
    clear.dataset.confirm = 'true';
    clear.textContent = `تأكيد الحذف (${chats.filter(chat => chat.id !== active).length})`;
    clearConfirmTimer = setTimeout(renderHistory, 4000);
    return;
  }
  showAllChats = false;
  deleteOtherChats();
};
// Deleting removes the chat on the server too. If that fails the chat comes back with the reason.
async function deleteChat(chat) {
  if (runningQuestions.has(chat.id)) return;
  const epoch = sessionEpoch;
  clearTimeout(saveTimers.get(chat.id)); saveTimers.delete(chat.id);
  const position = chats.indexOf(chat);
  chats = chats.filter(item => item !== chat);
  if (active === chat.id) active = null;
  renderHistory(); renderMessages();
  try { await chat.saving; await api(`/api/chats/${encodeURIComponent(chat.id)}/delete`, { method: 'POST' }); }
  catch (error) {
    if (epoch !== sessionEpoch || error.status === 404) return;
    chats.splice(Math.max(position, 0), 0, chat);
    historyProblem = `تعذر حذف المحادثة: ${error.message}`;
    renderHistory(); renderMessages();
  }
}
// «حذف الباقي»: every chat except the open one (and any still answering) is deleted on the server.
async function deleteOtherChats() {
  const epoch = sessionEpoch;
  const keep = chats.filter(chat => chat.id === active || runningQuestions.has(chat.id));
  const removed = chats.filter(chat => !keep.includes(chat));
  removed.forEach(chat => { clearTimeout(saveTimers.get(chat.id)); saveTimers.delete(chat.id); });
  chats = keep;
  renderHistory();
  try {
    await Promise.all(keep.map(chat => loadChat(chat)));
    await Promise.all(removed.map(chat => chat.saving));
    await api('/api/chats/delete-all', { method: 'POST' });
    if (epoch !== sessionEpoch) return;
    await Promise.all(keep.filter(chat => chat.messages?.length).map(chat => putChat(chat)));
  } catch (error) {
    if (epoch !== sessionEpoch) return;
    historyProblem = `تعذر حذف المحادثات: ${error.message}`;
    renderMessages();
    loadChats();
  }
}
$('all-chats').onclick = () => { showAllChats = !showAllChats; renderHistory(); };
$('side-search').addEventListener('input', () => renderHistory());
const TABLE_PAGE_SIZE = 50;
// Long result tables show 50 rows at a time. Rows are only hidden, so table and report
// downloads, copy and print still carry every row.
// The pager is a bar attached under the table (design ج, chosen 2026-10-28); in RTL «التالي» moves left, so it points left.
function pageTable(wrap) {
  const rows = [...wrap.querySelectorAll('tbody tr')];
  if (rows.length <= TABLE_PAGE_SIZE) return;
  const pages = Math.ceil(rows.length / TABLE_PAGE_SIZE);
  const pager = el('div', 'table-pager'), nav = el('div', 'table-pager-nav');
  const previous = el('button', '', '›'), next = el('button', '', '‹'), label = el('span'), position = el('span', 'table-pager-position');
  previous.type = next.type = 'button';
  previous.title = 'السابق'; next.title = 'التالي';
  previous.setAttribute('aria-label', 'الصفحة السابقة'); next.setAttribute('aria-label', 'الصفحة التالية');
  let page = 1;
  const show = target => {
    page = Math.min(Math.max(target, 1), pages);
    rows.forEach((row, index) => { row.hidden = Math.floor(index / TABLE_PAGE_SIZE) + 1 !== page; });
    const first = (page - 1) * TABLE_PAGE_SIZE + 1, last = Math.min(page * TABLE_PAGE_SIZE, rows.length);
    label.textContent = `عرض ${first}–${last} من ${rows.length}`;
    position.textContent = `${page} من ${pages}`;
    previous.disabled = page === 1; next.disabled = page === pages;
  };
  previous.onclick = () => { show(page - 1); wrap.scrollIntoView({ block: 'start', behavior: 'smooth' }); };
  next.onclick = () => { show(page + 1); wrap.scrollIntoView({ block: 'start', behavior: 'smooth' }); };
  nav.append(previous, position, next);
  pager.append(label, nav);
  wrap.classList.add('is-paged');
  wrap.after(pager);
  show(1);
}
const SVG_NS = 'http://www.w3.org/2000/svg';
function icon(name) {
  const svg = document.createElementNS(SVG_NS, 'svg'), use = document.createElementNS(SVG_NS, 'use');
  svg.setAttribute('class', 'icon'); svg.setAttribute('aria-hidden', 'true');
  use.setAttribute('href', '#i-' + name); svg.append(use);
  return svg;
}
function button(className, text, iconName) {
  const node = el('button', className); node.type = 'button';
  if (iconName) node.append(icon(iconName));
  node.append(text);
  return node;
}
// A count question gets one number when its plan asked for a count and the total is exact (2026-10-28).
function answerCount(message) {
  if (message.resultType !== 'count' || !message.scope?.exhaustive) return null;
  const count = message.scope.eventCount ?? message.scope.documentCount;
  return Number.isInteger(count) ? count : null;
}
function countNoun(count, mode) {
  const [one, two, few] = mode === 'audit-saved-report' ? ['حدث', 'حدثان', 'أحداث']
    : mode === 'live-recycle-bin' ? ['عنصر', 'عنصران', 'عناصر'] : ['وثيقة', 'وثيقتان', 'وثائق'];
  const tail = count % 100;
  return count === 2 ? two : tail >= 3 && tail <= 10 ? few : one;
}
function rowsNoun(mode) {
  return mode === 'audit-saved-report' ? 'الأحداث' : mode === 'live-recycle-bin' ? 'العناصر' : 'الوثائق';
}
// The card header carries the title, so a leading heading that repeats it is dropped from the body.
function answerTitle(message, article) {
  const first = article.firstElementChild;
  const heading = first?.tagName === 'H2' ? first.textContent.trim() : '';
  // The rendered heading has lost its « », so it is compared with the title without them.
  if (heading && (!message.title || heading === ReportsMarkdown.clean(message.title).trim())) first.remove();
  return message.title || heading || 'تقرير';
}
function answerMeta(message) {
  const meta = el('p', 'answer-meta');
  const repository = message.scope?.repositoryId || message.repositoryId;
  if (repository) meta.append(`المستودع ${repository}`);
  if (message.generatedAt) {
    const time = el('bdi', '', ReportsDownload.timestamp(message).slice(0, 16)); time.dir = 'ltr';
    meta.append(repository ? ' · ' : '', time);
  }
  return meta;
}
function countValue(count, mode, className) {
  const value = el('p', className);
  value.append(el('b', '', count.toLocaleString('en-US')), countNoun(count, mode));
  return value;
}
function pendingCard(message) {
  const card = el('div', 'message assistant answer-card is-pending');
  const head = el('div', 'answer-head'), badge = el('span', 'answer-badge'), heading = el('div', 'answer-heading');
  card.setAttribute('role', 'status');
  badge.append(el('span', 'spinner'));
  heading.append(el('h2', 'answer-title', message.text), el('p', 'answer-meta', 'يمكنك إيقاف السؤال من زر الإيقاف بجانب خانة السؤال.'));
  head.append(badge, heading); card.append(head);
  return card;
}
// Answers are cards (three-pane design, chosen 2026-10-28): a count card for one number and a report card for
// tables and text. Downloads, Laserfiche links and the scope open in the details drawer, pinned on the left.
const answers = new Map();
const shownRows = new Set();
let details = null;
function renderMessages() {
  const container = $('messages');
  container.replaceChildren();
  answers.clear();
  setAnswering();
  const chat = chats.find(c => c.id === active);
  if (chat && !chat.messages) {
    // A saved chat opened for the first time: its messages come from the server.
    const note = el('div', 'welcome');
    note.append(el('p', '', chat.loadError || 'جاري تحميل المحادثة...'));
    if (chat.loadError) {
      const retry = button('answer-action', 'إعادة المحاولة', 'refresh');
      retry.onclick = () => { chat.loadError = ''; loadChat(chat); renderMessages(); };
      note.append(retry);
    } else loadChat(chat);
    container.append(note);
    return;
  }
  if (!chat || !chat.messages.length) {
    const welcome = el('div', 'welcome');
    welcome.innerHTML = '<div class="welcome-icon">✦</div><h2>ما التقرير الذي تريد إعداده؟</h2><p>اسأل عن المستودع أو حدد رقم وثيقة. تظهر النتائج كتقرير وجداول مع مصادرها.</p>';
    const suggestions = el('div', 'suggestions');
    for (const question of ['اعرض الوثائق التي أنشئت هذا الشهر', 'كم عدد الوثائق في المستودع؟', 'ما الحقول والقوالب المتاحة للبحث؟']) {
      const button = el('button', '', question);
      button.onclick = () => { $('question').value = question; $('question').focus(); };
      suggestions.append(button);
    }
    welcome.append(suggestions);
    container.append(welcome);
  } else {
    chat.messages.forEach((original, messageIndex) => {
      if (original.needsRevalidation && original.kind !== 'error' && !original.pending) {
        container.append(el('div', 'bubble', 'جاري التحقق من صلاحية التقرير المحفوظ...'));
        if (!original.revalidating) {
          original.revalidating = true;
          revalidateReport(original, chat.messages[messageIndex - 1]?.text).then(() => {
            original.needsRevalidation = false;
          }).catch(() => {
            Object.assign(original, { text: 'تعذر التحقق من صلاحية التقرير المحفوظ. أعد تنفيذ السؤال.',
              sources: [], relatedEntryIds: [], reports: [], scope: null, kind: 'error', needsRevalidation: false });
          }).finally(() => { delete original.revalidating; if (active === chat.id) renderMessages(); });
        }
        return;
      }
      const parts = original.role === 'assistant' && original.reports?.length
        ? original.reports.map(report => ({...original, ...report, text: report.answer, reports: null})) : [original];
      parts.forEach((message, partIndex) => {
      if (message.role === 'user') {
        const item = el('div', 'message user');
        item.append(el('div', 'bubble', message.text));
        container.append(item);
        return;
      }
      if (message.pending && runningQuestions.has(chat.id)) { container.append(pendingCard(message)); return; }
      // The server keeps only the question when ChatHistory:StoreResults is false.
      if (message.kind === 'withheld') {
        const item = el('div', 'message assistant'), bubble = el('div', 'bubble');
        bubble.append(el('p', '', 'لا تُحفظ نتائج الأسئلة في هذا الخادم، وتُحفظ الأسئلة فقط.'), savedNote(chat, messageIndex, message));
        item.append(bubble); container.append(item);
        return;
      }
      const sourcePrefix = `source-${chat.id}-${messageIndex}-${partIndex}`;
      const bubble = el('div', 'bubble');
      const article = ReportsMarkdown.render(message.text || '', message.sources?.length || 0, sourcePrefix);
      bubble.append(article);
      // A reference number opens its document in Laserfiche; there is no source list under the answer (2026-10-28).
      article.querySelectorAll('.report-reference').forEach(reference => {
        const source = message.sources?.[Number(reference.dataset.reference) - 1];
        if (!source) return;
        reference.title = `فتح ${source.documentName || 'الوثيقة'} في Laserfiche${source.pageNumber ? ` · الصفحة ${source.pageNumber}` : ''}`;
        reference.setAttribute('aria-label', `فتح المرجع ${reference.dataset.reference} في Laserfiche`);
        reference.onclick = async () => {
          const epoch = sessionEpoch;
          const preview = window.open('about:blank', 'laserfiche-report-results');
          const problem = text => {
            const note = bubble.querySelector('.reference-error') || el('p', 'report-scope reference-error');
            note.setAttribute('role', 'alert'); note.textContent = text; bubble.append(note);
          };
          reference.disabled = true;
          try {
            const result = await api('/api/reports/laserfiche-links', {method:'POST', headers:{'Content-Type':'application/json'},
              body:JSON.stringify({repositoryId:message.scope?.repositoryId || message.repositoryId, entryIds:[source.entryId], openSingle:true})});
            if (epoch !== sessionEpoch) { preview?.close(); return; }
            if (preview && result.urls?.[0]) preview.location.replace(result.urls[0]);
            else { preview?.close(); problem('اسمح بفتح نافذة الوثيقة وأعد المحاولة.'); }
          } catch(error) { preview?.close(); problem(error.message); }
          finally { reference.disabled = false; }
        };
      });
      // No per-table download: the drawer's downloads already export every table (2026-10-28).
      bubble.querySelectorAll('.report-table-wrap').forEach(pageTable);
      const qualityLabel = ReportsDownload.qualityLabel(message.quality);
      if (qualityLabel) bubble.prepend(el('div', 'report-scope report-quality', qualityLabel));
      // Live reports already end their summary with the scope line, so the note shows only what the answer does not say.
      const scopeDetail = message.scope?.detail && ReportsMarkdown.render(message.scope.detail, 0);
      const flat = node => node.textContent.replace(/\s+/g, ' ').trim();
      if (scopeDetail && !flat(article).includes(flat(scopeDetail))) {
        const scope = el('div', 'report-scope'); scope.append(scopeDetail);
        scope.setAttribute('role', 'note'); bubble.prepend(scope);
      }
      // Errors, clarifications and plain replies stay a simple bubble with nothing to download.
      if (!(message.generatedAt || message.sources?.length) || message.kind === 'error' || message.kind === 'clarification' ||
          message.resultType === 'clarification') {
        const item = el('div', 'message assistant');
        item.append(bubble);
        container.append(item);
        return;
      }
      const key = `${messageIndex}-${partIndex}`;
      const originalQuestion = chat.messages.slice(0, messageIndex).reverse().find(previous => previous.role === 'user')?.text;
      const view = { key, message, count: answerCount(message), title: answerTitle(message, article), body: bubble,
        reportQuestion: message.title ? message.title + ' — ' + originalQuestion : originalQuestion };
      const card = view.card = el('div', `message assistant answer-card ${view.count === null ? 'report-card' : 'count-card'}`);
      const head = el('div', 'answer-head'), badge = el('span', 'answer-badge'), heading = el('div', 'answer-heading');
      badge.append(icon(view.count === null ? 'table' : 'hash'));
      heading.append(el('h2', 'answer-title', view.title));
      const open = view.detailsButton = button('answer-action answer-details', view.count === null ? 'التفاصيل والتحميل' : 'التفاصيل', 'panel');
      open.setAttribute('aria-controls', 'details'); open.setAttribute('aria-expanded', 'false');
      open.onclick = () => details?.key === key ? closeDetails() : openDetails(key);
      if (view.count === null) {
        heading.append(answerMeta(message));
        head.append(badge, heading, open);
      } else {
        const mode = message.scope.mode;
        heading.append(countValue(view.count, mode, 'count-value'), answerMeta(message));
        const actions = el('div', 'answer-actions');
        // A live count also lists what it counted; the rows stay folded under the number until asked for.
        bubble.id = `answer-rows-${chat.id}-${key}`;
        bubble.hidden = true;
        if (view.count > 0 && bubble.querySelector('.report-table tbody tr')) {
          const toggle = button('answer-action', '');
          toggle.setAttribute('aria-controls', bubble.id);
          const rowsId = `${chat.id}:${key}`;
          view.rowsLabel = () => bubble.hidden ? `اعرض ${rowsNoun(mode)}` : `إخفاء ${rowsNoun(mode)}`;
          view.setRows = show => {
            bubble.hidden = !show;
            if (show) shownRows.add(rowsId); else shownRows.delete(rowsId);
            toggle.replaceChildren(icon('table'), view.rowsLabel());
            toggle.setAttribute('aria-expanded', String(show));
            if (view.drawerToggle?.isConnected) view.drawerToggle.replaceChildren(icon('table'), view.rowsLabel());
          };
          toggle.onclick = () => view.setRows(bubble.hidden);
          view.setRows(shownRows.has(rowsId));
          actions.append(toggle);
        }
        actions.append(open);
        head.append(badge, heading, actions);
      }
      card.append(head);
      if (partIndex === 0 && savedMessages.has(original)) card.append(savedNote(chat, messageIndex, original));
      card.append(bubble);
      // With the drawer open, clicking another answer shows that answer's details.
      card.addEventListener('click', event => {
        if (!details || details.key === key || event.target.closest('button, a, summary, select, .report-table-wrap')) return;
        openDetails(key, false);
      });
      answers.set(key, view);
      container.append(card);
      });
    });
  }
  if (!historySaved || historyProblem) {
    const warning = el('p', 'report-scope', !historySaved
      ? `تعذر حفظ المحادثة على الخادم${historyProblem ? ` (${historyProblem})` : ''}. التقرير متاح الآن؛ حمّله قبل إغلاق الصفحة.`
      : historyProblem);
    warning.setAttribute('role', 'status'); container.append(warning);
  }
  if (details && details.chat === active && answers.has(details.key)) showDetails(details.key);
  else if (details) closeDetails(false);
  container.scrollTop = container.scrollHeight;
}
function openDetails(key, focus = true) {
  details = { chat: active, key };
  showDetails(key);
  $('details').classList.add('open');
  $('chat-view').classList.add('details-open');
  if (focus) $('details').querySelector('.details-close').focus({ preventScroll: true });
}
function closeDetails(restoreFocus = true) {
  const opener = details && answers.get(details.key)?.detailsButton;
  details = null;
  $('details').classList.remove('open');
  $('chat-view').classList.remove('details-open');
  answers.forEach(view => { view.card.classList.remove('is-selected'); view.detailsButton.setAttribute('aria-expanded', 'false'); });
  if (restoreFocus && opener?.isConnected) opener.focus({ preventScroll: true });
}
function showDetails(key) {
  answers.forEach((view, other) => {
    view.card.classList.toggle('is-selected', other === key);
    view.detailsButton.setAttribute('aria-expanded', String(other === key));
  });
  fillDetails(answers.get(key));
}

async function revalidateReport(message, question) {
  if (message.scope?.mode === 'live-recycle-bin') {
    // Deleted entries follow the native current-user Recycle Bin policy, not live ParentIds.
    const fresh = await deletedDocumentsReport(question);
    if (fresh.text !== message.text) throw new Error('تغيّرت نتائج سلة المحذوفات. أعد تنفيذ السؤال.');
    return;
  }
  if (!message.authorizationReceipt) throw new Error('انتهت صلاحية التقرير المحفوظ. أعد تنفيذ السؤال.');
  await api('/api/reports/revalidate', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ authorizationReceipt: message.authorizationReceipt }) });
}

function fillDetails(view) {
  const { message, count } = view;
  const drawer = $('details');
  drawer.replaceChildren();
  const feedback = el('p', 'details-feedback'); feedback.setAttribute('role', 'status');
  const say = text => { feedback.textContent = text; };
  const section = (title, iconName) => {
    const node = el('section', 'details-section');
    if (title) { const heading = el('h3'); heading.append(icon(iconName), title); node.append(heading); }
    drawer.append(node);
    return node;
  };
  const copy = (text, done) => async () => {
    try { await navigator.clipboard.writeText(text); say(done); } catch { say('تعذر النسخ'); }
  };
  const cover = el('div', 'details-cover');
  const close = button('details-close', '', 'close');
  close.title = 'إغلاق (Esc)'; close.setAttribute('aria-label', 'إغلاق التفاصيل');
  close.onclick = () => closeDetails();
  cover.append(close, el('h2', '', view.title));
  if (count !== null) cover.append(countValue(count, message.scope.mode, 'details-count'));
  cover.append(answerMeta(message));
  drawer.append(cover);
  const laserfiche = (className, label) => {
    const open = button(className, label, 'ext');
    const links = el('div', 'details-open-links');
    open.disabled = !message.relatedEntryIds?.length;
    open.title = open.disabled ? 'لا توجد وثائق مرتبطة مؤكدة بهذه النتيجة' : 'عرض الوثائق المرتبطة في Web Client';
    open.onclick = async () => {
      open.disabled = true;
      const epoch = sessionEpoch;
      const reusedWindow = reportResultsWindow && !reportResultsWindow.closed;
      const preview = reusedWindow ? reportResultsWindow : window.open('about:blank', 'laserfiche-report-results');
      reportResultsWindow = preview;
      try {
        const result = await api('/api/reports/laserfiche-links', {method:'POST', headers:{'Content-Type':'application/json'},
          body:JSON.stringify({repositoryId:message.scope?.repositoryId || message.repositoryId,entryIds:message.relatedEntryIds,openSingle:true})});
        if (epoch !== sessionEpoch) { if (!reusedWindow) preview?.close(); return; }
        links.replaceChildren(...result.urls.map((url, i) => {
          const a = el('a', 'source-link', result.urls.length === 1 ? `عرض ${result.documentCount} وثيقة في Laserfiche ↗` : `فتح المجموعة ${i + 1} من ${result.urls.length} ↗`);
          a.href = url; a.target = 'laserfiche-report-results'; a.rel = 'noopener noreferrer';
          return a;
        }));
        if (result.urls.length === 1 && preview) preview.location.replace(result.urls[0]);
        else if (!reusedWindow) preview?.close();
      } catch (error) { if (!reusedWindow) preview?.close(); say(error.message); }
      finally { open.disabled = false; }
    };
    return [open, links];
  };
  const rows = count === null || view.setRows;
  if (count !== null) {
    const actions = section();
    if (view.setRows) {
      const show = view.drawerToggle = button('details-primary', view.rowsLabel(), 'table');
      show.onclick = () => { view.setRows(view.body.hidden); if (!view.body.hidden) view.card.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); };
      actions.append(show);
    }
    actions.append(...laserfiche(view.setRows ? 'details-ghost' : 'details-primary', 'فتح في Laserfiche'));
    const links = el('div', 'details-links');
    const copyNumber = button('', 'نسخ الرقم'); copyNumber.onclick = copy(String(count), 'تم نسخ الرقم');
    links.append(copyNumber); actions.append(links);
  }
  if (rows) {
    const downloads = section(count === null ? 'تحميل التقرير كاملًا' : `تحميل قائمة ${rowsNoun(message.scope.mode)}`, 'down');
    const download = async format => {
      try { await revalidateReport(message, view.reportQuestion); ReportsDownload.download(message, view.reportQuestion, format); say(''); }
      catch (error) { say(error.message || 'تعذر التحميل'); }
    };
    const formats = el('div', 'details-formats');
    for (const [format, label] of [['docx', 'Word'], ['xlsx', 'Excel'], ['pdf', 'PDF'], ['html', 'HTML']]) {
      const item = button('', label);
      item.setAttribute('aria-label', `تحميل التقرير بصيغة ${label}`);
      if (format === 'pdf') item.title = 'يفتح نافذة الطباعة؛ اختر الحفظ بصيغة PDF';
      item.onclick = () => download(format);
      formats.append(item);
    }
    const links = el('div', 'details-links');
    const copyReport = button('', 'نسخ التقرير'); copyReport.onclick = async () => { try { await revalidateReport(message, view.reportQuestion); await copy(ReportsMarkdown.clean(message.text), 'تم نسخ التقرير')(); } catch (error) { say(error.message); } };
    // Printing uses the same designed document as PDF, with every table row (2026-10-28).
    const print = button('', 'طباعة'); print.onclick = () => download('pdf');
    const markdown = button('', 'Markdown'); markdown.onclick = () => download('md');
    links.append(copyReport, print, markdown);
    downloads.append(formats, links, feedback);
  }
  if (count === null) section().append(...laserfiche('details-primary', 'فتح وثائق التقرير في Laserfiche'));
  const scope = section(count === null ? 'نطاق التقرير' : 'ماذا عُدّ بالضبط', 'search');
  const text = el('div', 'details-text');
  if (count === null) { if (message.scope?.detail) text.append(ReportsMarkdown.render(message.scope.detail, 0)); }
  // A search scope with several conditions is a list under «نطاق البحث:» (2026-11-03).
  else view.body.querySelectorAll('.report-body > p, .report-body > ul').forEach(paragraph => text.append(paragraph.cloneNode(true)));
  if (text.childNodes.length) scope.append(text);
  const facts = el('dl');
  const fact = (term, value) => {
    if (!value) return;
    const dd = el('dd'); dd.append(value);
    facts.append(el('dt', '', term), dd);
  };
  fact('المستودع', message.scope?.repositoryId || message.repositoryId);
  if (message.generatedAt) { const time = el('bdi', '', ReportsDownload.timestamp(message)); time.dir = 'ltr'; fact('وقت الإعداد', time); }
  fact('الوثائق المرتبطة', message.relatedEntryIds?.length ? String(message.relatedEntryIds.length) : '');
  fact('المراجع', message.sources?.length ? String(message.sources.length) : '');
  fact('التقييم', ReportsDownload.qualityLabel(message.quality));
  scope.append(facts);
  if (message.scope?.mode !== 'audit-saved-report') {
    const note = el('p', 'details-permission');
    note.append(icon('shield'), `تُحسب النتائج والأعداد بصلاحيات حساب ${$('signed-in-user').textContent} فقط؛ قد يرى مستخدم آخر نتائج مختلفة.`);
    section().append(note);
  }
  if (!rows) {
    const note = section(); note.append(el('p', 'details-note', 'الإجابة رقم واحد، فلا يوجد ملف للتحميل.'), feedback);
  }
}
function showTab(tab) {
  $('chat-view').classList.toggle('hidden', tab !== 'chat');
  $('docs-view').classList.toggle('hidden', tab !== 'docs');
  $('tab-chat').classList.toggle('active', tab === 'chat');
  $('tab-docs').classList.toggle('active', tab === 'docs');
  if (tab === 'docs') { refreshStatuses(); loadDocuments(); }
}
$('tab-chat').onclick = () => showTab('chat');
$('tab-docs').onclick = () => showTab('docs');
$('new-chat').onclick = () => { active = null; renderHistory(); renderMessages(); showTab('chat'); };
function conversationHistory(messages) {
  const completed = [];
  for (const message of messages) {
    // A failed exchange establishes no new context. Preserve the pending
    // clarification so another attempt can answer it without signing in again.
    if (message.role === 'assistant' && (message.kind === 'error' || message.text?.startsWith('تعذر إكمال السؤال:'))) {
      if (completed.at(-1)?.role === 'user') completed.pop();
      continue;
    }
    completed.push(message);
  }
  return completed.slice(-8).map(message => ({ role: message.role,
    text: (message.text || '').slice(0, message.role === 'user' ? 2000 : 1000),
    ...(message.kind ? { kind: message.kind } : {}),
    ...(message.clarificationQuestion ? { clarificationQuestion: message.clarificationQuestion.slice(0, 2000) } : {}) }));
}
// ── Deleted documents ──────────────────────────────────────────────────────
// The Repository API cannot read the Recycle Bin, and the model must never guess deletions
// (it once answered with the documents modified today). Reports opened by the Web Client
// button asks that Web Client tab, which reads the Recycle Bin with the user's own session:
// each user gets their own deletions, administrators everything (see lf-reports-button.js).
function arabicKey(text) {
  return String(text || '').normalize('NFC').replace(/[ؐ-ًؚ-ٰٟـ]/g, '')
    .replace(/[أإآ]/g, 'ا').replace(/ة/g, 'ه').replace(/ى/g, 'ي')
    .replace(/[٠-٩]/g, digit => '٠١٢٣٤٥٦٧٨٩'.indexOf(digit)).replace(/\s+/g, ' ').trim().toLowerCase();
}
const WORD_START = '(?<![\\p{L}\\p{N}])[وفبل]{0,2}', WORD_END = '(?![\\p{L}\\p{N}])';
function isDeletedQuestion(question) {
  return new RegExp(WORD_START + '(?:ال)?(?:محذوف|حذف|تحذف|يحذف|انحذف|اتحذف|اتمسح|سله المحذوفات)', 'u').test(arabicKey(question)) ||
    /\b(?:deleted|recycle bin)\b/i.test(question);
}
// One deletion period named in the question: null when none, undefined when several.
function deletedPeriod(question, today = new Date()) {
  const text = arabicKey(question);
  const y = today.getFullYear(), m = today.getMonth(), d = today.getDate();
  const day = offset => [new Date(y, m, d + offset), new Date(y, m, d + offset + 1)];
  const week = offset => [new Date(y, m, d - today.getDay() + 7 * offset), new Date(y, m, d - today.getDay() + 7 * offset + 7)];
  const month = offset => [new Date(y, m + offset, 1), new Date(y, m + offset + 1, 1)];
  const year = offset => [new Date(y + offset, 0, 1), new Date(y + offset + 1, 0, 1)];
  const phrases = [
    ['أول أمس', day(-2), '(?:اول (?:من )?(?:امس|امبارح)|قبل امس)'],
    ['أمس', day(-1), '(?:(?:ال)?(?:امس|بارحه)|امبارح)'],
    ['اليوم', day(0), '(?:اليوم|النهارده|انهارده)'],
    ['الأسبوع الماضي', week(-1), 'الاسبوع (?:الماضي|السابق|الفائت|اللي فات)'],
    ['هذا الأسبوع', week(0), '(?:(?:هذا|هاذا) الاسبوع|الاسبوع (?:الحالي|الجاري|ده))'],
    ['الشهر الماضي', month(-1), 'الشهر (?:الماضي|السابق|الفائت|اللي فات)'],
    ['هذا الشهر', month(0), '(?:(?:هذا|هاذا) الشهر|الشهر (?:الحالي|الجاري|ده))'],
    ['السنة الماضية', year(-1), '(?:السنه|العام) (?:الماضي|الماضيه|السابق|السابقه|الفائت|الفائته|اللي فاتت)'],
    ['هذه السنة', year(0), '(?:(?:هذه|هذي|هاذي) السنه|(?:هذا|هاذا) العام|(?:السنه|العام) (?:الحالي|الحاليه|الجاري|الجاريه|دي))'],
  ];
  let rest = text;
  const found = [];
  for (const [label, bounds, pattern] of phrases) {
    const phrase = new RegExp(WORD_START + pattern + WORD_END, 'u');
    if (phrase.test(rest)) { found.push({ label, bounds }); rest = rest.replace(phrase, ' '); }
  }
  // An explicit date is day/month/year, or ISO year-month-day.
  const explicit = /(?<!\d)(\d{1,2})\/(\d{1,2})\/(\d{4})(?!\d)|(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)/.exec(rest);
  if (explicit) {
    const [dd, mm, yyyy] = explicit[1] ? [+explicit[1], +explicit[2], +explicit[3]] : [+explicit[6], +explicit[5], +explicit[4]];
    const start = new Date(yyyy, mm - 1, dd);
    if (start.getMonth() === mm - 1 && start.getDate() === dd)
      found.push({ label: `${yyyy}-${String(mm).padStart(2, '0')}-${String(dd).padStart(2, '0')}`, bounds: [start, new Date(yyyy, mm - 1, dd + 1)] });
  }
  if (found.length > 1) return undefined;
  return found.length ? { label: found[0].label, start: found[0].bounds[0], end: found[0].bounds[1] } : null;
}
// Recycle Bin dates arrive as M/D/YYYY h:mm AM/PM (the bridge requests the en-US locale).
function parseRecycleDate(text) {
  const match = /^(\d{1,2})\/(\d{1,2})\/(\d{4})\s+(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(AM|PM)?$/i.exec(String(text || '').trim());
  if (!match) return null;
  const hour = match[7] ? +match[4] % 12 + (/pm/i.test(match[7]) ? 12 : 0) : +match[4];
  return new Date(+match[3], +match[1] - 1, +match[2], hour, +match[5], +(match[6] || 0));
}
function formatRecycleDate(date) {
  const two = value => String(value).padStart(2, '0');
  return date ? `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())} ${two(date.getHours())}:${two(date.getMinutes())}` : '';
}
function requestRecycleBin() {
  return new Promise((resolve, reject) => {
    const source = window.opener;
    if (!source || source.closed)
      return reject(new Error('لعرض الوثائق المحذوفة افتح التقارير من زر Reports في Laserfiche Web Client، وأبقِ نافذة Web Client مفتوحة؛ سلة المحذوفات تُقرأ من خلالها فقط.'));
    // Web Client and Reports run on the same server; only that window may answer.
    const webClientOrigin = `${location.protocol}//${location.hostname}`;
    const requestId = crypto.randomUUID();
    const timer = setTimeout(() => { window.removeEventListener('message', listener);
      reject(new Error('لم تستجب نافذة Laserfiche Web Client. تأكد أنها ما زالت مفتوحة على المستودع ثم أعد السؤال.')); }, 60000);
    function listener(event) {
      if (event.source !== source || event.origin !== webClientOrigin || event.data?.type !== 'lf-reports:recycle-bin-result' ||
          event.data.requestId !== requestId) return;
      clearTimeout(timer);
      window.removeEventListener('message', listener);
      if (event.data.ok) { resolve(event.data); return; }
      const errors = {
        unauthorized: 'انتهت جلسة Laserfiche Web Client. سجّل الدخول فيها ثم أعد السؤال.',
        repository_mismatch: `نافذة Web Client مفتوحة على المستودع ${event.data.repository}. افتح المستودع نفسه ثم أعد السؤال.`,
        no_repository: 'افتح المستودع في Laserfiche Web Client ثم أعد السؤال.',
        too_many: 'سلة المحذوفات تحتوي أكثر من 10000 عنصر؛ حدد فترة أو اسم من حذفها.'
      };
      reject(new Error(errors[event.data.error] || `تعذر قراءة سلة المحذوفات من Web Client (${event.data.error})، فلم تُعرض نتائج غير مؤكدة.`));
    }
    window.addEventListener('message', listener);
    source.postMessage({ type: 'lf-reports:recycle-bin', requestId, repository: sessionRepository }, webClientOrigin);
  });
}
async function deletedDocumentsReport(question) {
  const period = deletedPeriod(question);
  if (period === undefined) throw new Error('حدد فترة واحدة للحذف، مثل اليوم أو هذا الأسبوع أو هذا الشهر.');
  const listing = await requestRecycleBin();
  const text = arabicKey(question);
  const escaped = value => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  // «من مجلد الوارد» names an original location; any folder of that name, at any depth.
  const segments = [...new Set(listing.rows.flatMap(row => String(row.location || '').split('\\').filter(Boolean)))];
  const folderMention = name => new RegExp('مجلد\\s+' + escaped(arabicKey(name)) + WORD_END, 'u');
  const folder = segments.sort((a, b) => b.length - a.length).find(name => folderMention(name).test(text));
  const typeText = folder ? text.replace(folderMention(folder), ' ') : text;
  const documents = /(?:وثيق|وثائق|مستند|ملف|معامل)/.test(typeText), folders = /مجلد/.test(typeText);
  const type = folders && !documents ? 'Folder' : documents && !folders ? 'Document' : null;
  const deleter = [...new Set(listing.rows.map(row => row.deletedBy).filter(Boolean))]
    .find(name => new RegExp(WORD_START + escaped(arabicKey(name)) + WORD_END, 'u').test(text));
  const rows = [];
  for (const row of listing.rows) {
    if (type && row.type !== type) continue;
    if (deleter && arabicKey(row.deletedBy) !== arabicKey(deleter)) continue;
    if (folder && !String(row.location || '').split('\\').some(part => arabicKey(part) === arabicKey(folder))) continue;
    const deletedAt = parseRecycleDate(row.deleted);
    if (period) {
      if (!deletedAt) throw new Error('تعذر قراءة تاريخ الحذف من سلة المحذوفات، فلم تُعرض نتائج غير مؤكدة.');
      if (deletedAt < period.start || deletedAt >= period.end) continue;
    }
    rows.push({ ...row, deletedAt });
  }
  rows.sort((a, b) => (b.deletedAt?.getTime() || 0) - (a.deletedAt?.getTime() || 0));
  const title = [type === 'Folder' ? 'المجلدات المحذوفة' : type === 'Document' ? 'الوثائق المحذوفة' : 'العناصر المحذوفة',
    folder ? 'من مجلد ' + folder : null, period?.label, deleter ? 'حذفها ' + deleter : null].filter(Boolean).join(' — ');
  // «عدد الوثائق المحذوفة: **12** وثيقة.», with Arabic number agreement (2026-11-03).
  const [what, nouns] = type === 'Folder' ? ['المجلدات', ['مجلد واحد', 'مجلدان', 'مجلدات', 'مجلد', 'مجلدًا']]
    : type === 'Document' ? ['الوثائق', ['وثيقة واحدة', 'وثيقتان', 'وثائق', 'وثيقة', 'وثيقة']]
    : ['العناصر', ['عنصر واحد', 'عنصران', 'عناصر', 'عنصر', 'عنصرًا']];
  const tail = rows.length % 100;
  const counted = rows.length === 1 ? nouns[0] : rows.length === 2 ? nouns[1]
    : `**${rows.length}** ${tail >= 3 && tail <= 10 ? nouns[2] : tail >= 11 ? nouns[4] : nouns[3]}`;
  const detail = (rows.length ? `عدد ${what} المحذوفة: ${counted}.` : `لا توجد ${what} محذوفة مطابقة.`) +
    ` تُعرض من سلة المحذوفات ${what} التي لديك صلاحية الوصول إليها.`;
  const cell = value => String(value ?? '').trim()
    ? String(value).replace(/\\/g, '\\\\').replace(/\|/g, '\\|').replace(/\r?\n/g, ' ') : '—';
  const table = '| رقم الوثيقة | الاسم | النوع | المكان الأصلي | تاريخ الحذف | حذفها | تاريخ الإنشاء |\n| --- | --- | --- | --- | --- | --- | --- |\n' +
    (rows.length ? rows.map(row => `| ${cell(row.id)} | ${cell(row.name)} | ${row.type === 'Folder' ? 'مجلد' : 'وثيقة'} | ${cell(row.location)} | ` +
      `${cell(formatRecycleDate(row.deletedAt) || row.deleted)} | ${cell(row.deletedBy)} | ${cell(formatRecycleDate(parseRecycleDate(row.created)) || row.created)} |`).join('\n')
      : '| — | لا توجد عناصر محذوفة مطابقة | — | — | — | — | — |');
  return { role: 'assistant', kind: 'answer', repositoryId: sessionRepository, generatedAt: new Date().toISOString(),
    scope: { mode: 'live-recycle-bin', detail }, text: `# ${title}\n\n${detail}\n\n${table}` };
}
// While a question runs, the send button is a stop button. Stopping cancels the request, and the server
// stops the search with it (the chat endpoint passes the request's cancellation token on).
function setAnswering() {
  const answering = runningQuestions.has(active);
  const send = $('send');
  send.classList.toggle('is-stop', answering);
  send.type = answering ? 'button' : 'submit';
  send.title = answering ? 'إيقاف الإجابة' : 'إرسال';
  send.setAttribute('aria-label', send.title);
}
$('send').addEventListener('click', () => runningQuestions.get(active)?.abort());
$('ask-form').onsubmit = async event => {
  event.preventDefault();
  if (runningQuestions.has(active)) return;
  const question = $('question').value.trim();
  if (!question) return;
  if (!active) {
    active = crypto.randomUUID();
    chats.unshift({ id: active, title: question.slice(0, 45), messages: [], questions: [] });
  }
  const chat = chats.find(c => c.id === active);
  // A saved chat that was never opened on this page loads first, so the question joins its conversation.
  if (!chat.messages) { await loadChat(chat); if (!chat.messages || runningQuestions.has(chat.id)) return; }
  chat.at = Date.now();
  chats = [chat, ...chats.filter(item => item !== chat)];
  chat.messages.push({ role: 'user', text: question });
  $('question').value = '';
  await answerQuestion(chat, chat.messages.length, question);
};
// «تحديث النتيجة» on a saved answer asks its question again with today's data and rights, in its place.
// If that fails the saved answer stays, with the reason under it.
const refreshErrors = new WeakMap();
function refreshAnswer(chat, index) {
  const previous = chat.messages[index], question = chat.messages[index - 1];
  if (runningQuestions.has(chat.id) || question?.role !== 'user' || !question.text) return;
  refreshErrors.delete(previous);
  answerQuestion(chat, index, question.text, previous);
}
function savedNote(chat, index, message) {
  const note = el('div', 'saved-note');
  note.setAttribute('role', 'note');
  const text = el('span', 'saved-note-text');
  if (message.generatedAt) {
    const time = el('bdi', '', ReportsDownload.timestamp(message).slice(0, 16)); time.dir = 'ltr';
    text.append('نتيجة محفوظة بتاريخ ', time, '، وقد لا تعكس الوضع الحالي.');
  } else text.append('نتيجة محفوظة، وقد لا تعكس الوضع الحالي.');
  const refresh = button('answer-action saved-refresh', 'تحديث النتيجة', 'refresh');
  refresh.title = 'إعادة تنفيذ السؤال بالبيانات والصلاحيات الحالية';
  refresh.disabled = runningQuestions.has(chat.id);
  refresh.onclick = event => { event.stopPropagation(); refreshAnswer(chat, index); };
  note.append(text, refresh);
  const failed = refreshErrors.get(message);
  if (failed) note.append(el('span', 'saved-note-error', failed));
  return note;
}
// Asks one question and puts its answer at chat.messages[index], a waiting card until then. The question is
// chat.messages[index - 1]; everything before it is the conversation so far. previous: the saved answer a
// refresh replaces (kept if the refresh is stopped or fails).
async function answerQuestion(chat, index, question, previous = null) {
  const epoch = sessionEpoch;
  const stop = new AbortController();
  pendingOperations++;
  runningQuestions.set(chat.id, stop);
  chat.messages[index] = { role: 'assistant', pending: true, text: 'جاري البحث في الوثائق وتحضير الإجابة...' };
  renderHistory(); renderMessages();
  // Saved now as well, so a closed page keeps the question (stored as stopped).
  if (!previous) saveChat(chat);
  const place = message => { if (epoch === sessionEpoch && chats.includes(chat)) chat.messages[index] = message; };
  try {
    if (isDeletedQuestion(question)) {
      const stopped = new Promise((_, reject) => stop.signal.addEventListener('abort', () => reject(stop.signal.reason), { once: true }));
      place(await Promise.race([deletedDocumentsReport(question), stopped]));
      return;
    }
    const result = await api('/api/reports/chat', { method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: stop.signal, body: JSON.stringify({ question, history: conversationHistory(chat.messages.slice(0, index - 1)) }) });
    if (epoch !== sessionEpoch || !chats.includes(chat)) return;
    place({ role: 'assistant', kind: result.isClarification ? 'clarification' : 'answer', clarificationQuestion: result.clarificationQuestion, repositoryId: sessionRepository, authorizationReceipt: result.authorizationReceipt, relatedEntryIds: result.relatedEntryIds, reports: result.reports, text: result.answer, sources: result.sources, scope: result.scope, generatedAt: result.generatedAt, quality: result.quality });
  } catch (error) {
    // A stopped question is an error turn, so the next question does not take it as context.
    if (stop.signal.aborted) {
      place(previous || { role: 'assistant', kind: 'error', text: 'تم إيقاف السؤال قبل اكتمال الإجابة.' });
      return;
    }
    // An expired LFDS session signs in again silently, then this question is sent again.
    if (error.status === 401 && ssoEnabled && epoch === sessionEpoch && allowAutoSso()) {
      clearTimeout(saveTimers.get(chat.id)); saveTimers.delete(chat.id);
      if (previous) chat.messages[index] = previous;
      else {
        chat.messages.splice(index - 1, 2);
        try { sessionStorage.setItem('reports-pending-question', JSON.stringify({ chat: chat.id, question })); } catch {}
      }
      // The saved copy must not keep the question as stopped, or it would show twice after the resend.
      if (chat.messages.length) putChat(chat, true);
      else api(`/api/chats/${encodeURIComponent(chat.id)}/delete`, { method: 'POST', keepalive: true }).catch(() => {});
      startSso(false);
      return;
    }
    if (previous) { place(previous); refreshErrors.set(previous, `تعذر تحديث النتيجة: ${error.message}`); return; }
    place({ role: 'assistant', kind: 'error', errorCode: error.code, text: `تعذر إكمال السؤال: ${error.message}` });
  } finally {
    pendingOperations--;
    if (runningQuestions.get(chat.id) === stop) runningQuestions.delete(chat.id);
    // Only the open chat is redrawn: a question finishing in another chat leaves the reader where they are.
    if (epoch === sessionEpoch) {
      if (chat.messages.length) saveChat(chat, 0);
      if (chat.id === active) renderMessages();
    }
    setAnswering();
  }
}
function resendPendingQuestion() {
  let pending = null, resume = null;
  try { pending = JSON.parse(sessionStorage.getItem('reports-pending-question') || 'null'); sessionStorage.removeItem('reports-pending-question'); } catch {}
  try { resume = JSON.parse(sessionStorage.getItem('reports-resume') || 'null'); sessionStorage.removeItem('reports-resume'); } catch {}
  if (resume?.chat && chats.some(c => c.id === resume.chat)) { active = resume.chat; renderHistory(); renderMessages(); }
  if (!pending?.question) { if (resume?.draft) $('question').value = resume.draft; return; }
  if (chats.some(c => c.id === pending.chat)) { active = pending.chat; renderHistory(); renderMessages(); }
  $('question').value = pending.question;
  $('ask-form').requestSubmit();
}
// Keep the Laserfiche session open while Reports is in use: the Repository API closes
// sessions idle for 15 minutes. Stops after an hour without activity, freeing the license.
let lastActivity = Date.now();
['pointerdown', 'keydown'].forEach(type => document.addEventListener(type, () => { lastActivity = Date.now(); }, { passive: true }));
setInterval(() => {
  if (!$('login-layer').classList.contains('hidden') || Date.now() - lastActivity > 3600000) return;
  api('/api/session/keepalive', { method: 'POST' }).catch(() => {});
}, 300000);
$('question').onkeydown = event => {
  if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); $('ask-form').requestSubmit(); }
};
async function refreshStatuses() {
  const epoch = sessionEpoch;
  const appStatus = await api('/api/app/status').catch(() => ({}));
  if (epoch !== sessionEpoch) return;
  const services = [['Laserfiche', '/api/laserfiche/status'], ['Supabase', '/api/database/status'],
    ['Ollama Embeddings', '/api/embeddings/status'], ['LangGraph', '/api/graph/status'], ['OCR', '/api/ocr/status']];
  $('statuses').replaceChildren();
  const cards = services.map(([name]) => {
    const card = el('div', 'status-card');
    card.append(el('strong', '', name));
    $('statuses').append(card);
    return card;
  });
  await Promise.all(services.map(async ([name, url], index) => {
    const deferred = name === 'OCR' && appStatus.ocrEnabled === false;
    let healthy = false;
    try { if (!deferred) {
      const data = await api(url);
      healthy = data.status !== 'unavailable' && data.isConnected !== false && data.authenticationSucceeded !== false;
    } } catch { /* rendered as unavailable */ }
    cards[index].append(el('span', deferred ? 'deferred' : healthy ? 'ok' : 'bad',
      deferred ? 'مؤجل' : healthy ? 'متصل' : 'غير متصل'));
  }));
}
async function loadDocuments() {
  const epoch = sessionEpoch;
  $('documents').replaceChildren(el('div', 'empty', 'جاري تحميل الوثائق...'));
  try {
    const search = $('document-search').value.trim();
    const result = await api(`/api/reports/documents?page=${documentsPage}&search=${encodeURIComponent(search)}`);
    $('documents').replaceChildren();
    hasMoreDocuments = result.hasMore;
    $('previous-docs').disabled = documentsPage === 1;
    $('next-docs').disabled = !hasMoreDocuments;
    $('documents-page').textContent = `صفحة ${documentsPage}`;
    if (!result.items.length) $('documents').append(el('div', 'empty', 'لا توجد وثائق مفهرسة متاحة لهذه الصفحة أو البحث.'));
    result.items.forEach(doc => {
      const row = el('div', 'doc'), detail = el('div');
      detail.append(el('strong', '', `${doc.name} · #${doc.entryId}`));
      detail.append(el('small', '', doc.path));
      const status = doc.status === 'metadata-indexed' ? 'بيانات مفهرسة' : doc.status === 'content-indexed' ? 'محتوى وبيانات مفهرسة' : doc.status;
      row.append(detail, el('span', 'tag', `${doc.chunkCount} مقطع · ${status}`));
      $('documents').append(row);
    });
  } catch (error) { if (epoch === sessionEpoch) $('documents').replaceChildren(el('div', 'empty', error.message)); }
}
$('refresh').onclick = refreshStatuses;
$('reload-docs').onclick = loadDocuments;
$('search-docs').onclick = () => { documentsPage = 1; loadDocuments(); };
$('document-search').onkeydown = event => {
  if (event.key === 'Enter') { event.preventDefault(); documentsPage = 1; loadDocuments(); }
};
$('previous-docs').onclick = () => { if (documentsPage > 1) { documentsPage--; loadDocuments(); } };
$('next-docs').onclick = () => { if (hasMoreDocuments) { documentsPage++; loadDocuments(); } };
$('ingest-form').onsubmit = async event => {
  event.preventDefault();
  pendingOperations++;
  $('ingest').disabled = true;
  $('ingest-result').textContent = 'جاري فهرسة الوثيقة، قد يستغرق ذلك عدة دقائق...';
  try {
    const result = await api(`/api/ingestion/laserfiche/${$('entry-id').value}`, { method: 'POST' });
    $('ingest-result').textContent = `تمت المعالجة: ${result.ingestionStatus}، المقاطع: ${result.chunkCount}`;
    loadDocuments();
  } catch (error) { $('ingest-result').textContent = `فشلت الفهرسة: ${error.message}`; }
  finally { pendingOperations--; $('ingest').disabled = false; }
};

function newScan() {
  return { folders: [0], documents: [], seenFolders: [], seenDocuments: [],
    foldersDone: 0, documentsDone: 0, skipped: 0, chunks: 0, failed: [], repositoryId: sessionRepository, current: '', notice: '' };
}
function saveScan() {
  try { localStorage.setItem(scanKey, JSON.stringify(scan)); }
  catch { $('scan-progress').textContent = 'تعذر حفظ نقطة الاستئناف في المتصفح. اترك الصفحة مفتوحة حتى تنتهي العملية.'; }
}
function renderScan() {
  $('scan-start').disabled = scanning;
  $('scan-reset').disabled = scanning;
  $('logout').disabled = signingOut;
  $('scan-start').textContent = scan?.folders?.length || scan?.documents?.length || scan?.failed?.length
    ? 'استئناف الفهرسة' : 'بدء الفهرسة الشاملة';
  $('scan-pause').disabled = !scanning;
  if (!scan) {
    $('scan-progress').textContent = 'لم تبدأ الفهرسة الشاملة بعد.';
    $('scan-errors').replaceChildren();
    return;
  }
  $('scan-progress').textContent =
    `${scanning ? 'جارية' : 'متوقفة'} · ${scan.foldersDone} مجلد · ${scan.documentsDone} وثيقة · ${scan.skipped || 0} دون تغيير · ` +
    `${scan.chunks} مقطع · ${scan.folders.length} مجلد و${scan.documents.length} وثيقة في الانتظار` +
    (scan.current ? ` · الآن: ${scan.current}` : '') +
    (scan.notice ? ` · ${scan.notice}` : '');
  $('scan-errors').replaceChildren();
  if (scan.failed.length) {
    $('scan-errors').append(el('strong', '', `${scan.failed.length} إخفاق؛ يمكنك الاستئناف لإعادة المحاولة:`));
    scan.failed.slice(-10).forEach(item => $('scan-errors').append(el('div', '',
      `${item.type === 'folder' ? 'مجلد' : 'وثيقة'} #${item.id}: ${item.message}`)));
  }
}
$('scan-pause').onclick = () => { pauseScan = true; $('scan-pause').disabled = true; };
$('scan-reset').onclick = () => {
  if (scanning) return;
  scan = null;
  localStorage.removeItem(scanKey);
  renderScan();
};
$('scan-start').onclick = async () => {
  if (scanning || pendingOperations) return;
  if (!scan || (!scan.folders.length && !scan.documents.length && !scan.failed.length)) scan = newScan();
  else if (!scan.folders.length && !scan.documents.length && scan.failed.length) {
    scan.failed.forEach(item => (item.type === 'folder' ? scan.folders : scan.documents).push(item.id));
    scan.failed = [];
  }
  pauseScan = false;
  scanning = true;
  const epoch = sessionEpoch;
  const currentScan = scan;
  scan.notice = '';
  renderScan();
  const seenFolders = new Set(scan.seenFolders);
  const seenDocuments = new Set(scan.seenDocuments);
  try {
    while (epoch === sessionEpoch && scan === currentScan && !pauseScan && (scan.folders.length || scan.documents.length)) {
      if (scan.documents.length) {
        const id = scan.documents[0];
        scan.current = `فهرسة الوثيقة ${id}`; renderScan();
        try {
          const result = await api(`/api/ingestion/laserfiche/${id}`, { method: 'POST' });
          if (epoch !== sessionEpoch || scan !== currentScan) break;
          scan.chunks += result.chunkCount || 0;
          scan.documentsDone++;
          if (result.wasSkipped) scan.skipped = (scan.skipped || 0) + 1;
        } catch (error) {
          if (signingOut || epoch !== sessionEpoch || scan !== currentScan) break;
          if (error.status === 401 || error.status === 409) { pauseScan = true; scan.notice = error.message; break; }
          if (error.status === 503) {
            pauseScan = true;
            scan.notice = `الخدمة المطلوبة غير متاحة: ${error.message}. عالج الاتصال ثم استأنف.`;
            break;
          }
          if (error.status === 500 || error.status === 502) {
            pauseScan = true;
            scan.notice = `توقفت الفهرسة عند الوثيقة ${id}: ${error.message}${error.diagnosticId ? ` (رمز التشخيص ${error.diagnosticId})` : ''}. راجع سجل التطبيق ثم استأنف.`;
            break;
          }
          scan.failed.push({ type: 'document', id, message: error.message });
        }
        scan.documents.shift();
      } else {
        const id = scan.folders[0];
        scan.current = `فحص المجلد ${id || 'الجذر'}`; renderScan();
        try {
          const result = await api(`/api/reports/repository/folders/${id}/children`);
          if (epoch !== sessionEpoch || scan !== currentScan) break;
          if (scan.repositoryId && scan.repositoryId.toLowerCase() !== result.repositoryId.toLowerCase()) {
            pauseScan = true;
            scan.notice = 'تغيّر المستودع؛ اضغط فحص جديد لبدء فهرسة المستودع الحالي.';
            saveScan(); renderScan();
            break;
          }
          scan.repositoryId = result.repositoryId;
          for (const folder of result.folders) {
            if (!seenFolders.has(folder.id)) { seenFolders.add(folder.id); scan.folders.push(folder.id); }
          }
          for (const doc of result.documents) {
            if (!seenDocuments.has(doc.id)) { seenDocuments.add(doc.id); scan.documents.push(doc.id); }
          }
          scan.foldersDone++;
        } catch (error) {
          if (signingOut || epoch !== sessionEpoch || scan !== currentScan) break;
          if (error.status === 401 || error.status === 409) { pauseScan = true; scan.notice = error.message; break; }
          if (error.status >= 500) {
            pauseScan = true;
            scan.notice = `تعذر فحص المجلد ${id}: ${error.message}. راجع سجل التطبيق ثم استأنف.`;
            break;
          }
          scan.failed.push({ type: 'folder', id, message: error.message });
        }
        scan.folders.shift();
      }
      scan.seenFolders = [...seenFolders];
      scan.seenDocuments = [...seenDocuments];
      saveScan(); renderScan();
    }
  } finally {
    scanning = false;
    if (epoch === sessionEpoch && scan === currentScan) {
      scan.current = '';
      saveScan(); renderScan();
      if (!signingOut) loadDocuments();
    }
  }
};
const launch = new URLSearchParams(location.search);
const ssoError = launch.get('sso_error');
if (ssoError || launch.has('repository')) history.replaceState(null, '', '/');
api('/api/session/status').then(session => {
  ssoEnabled = session.sso === true;
  applyLoginMode();
  chooseRepository(launch.get('repository') || session.repository || '');
  let ssoTarget = '';
  try { ssoTarget = sessionStorage.getItem('reports-sso-target') || ''; sessionStorage.removeItem('reports-sso-target'); } catch {}
  const ssoMessage = ssoError === 'denied' ? noAccessMessage(ssoTarget) : ssoErrors[ssoError] || ssoErrors.exchange;
  if (session.authenticated && session.username) {
    if (session.access === 'denied') { showNoAccess(); return; }
    if (session.access === 'unavailable') {
      showNoAccess('تعذر التحقق من صلاحيتك من بوابة الإدارة. أعد المحاولة بعد قليل.', 'تعذر التحقق من الصلاحية');
      return;
    }
    // The saved chats arrive first, so a question resent after a silent sign-in returns to its chat.
    openSession(session.username, session.repository, session.server, session.generation).then(resendPendingQuestion);
    // A failed switch keeps the open repository: say why on the picker instead of coming back silently.
    if (ssoError) {
      showLogin(true);
      loadRepositoryChoices().then(() => { if (ssoTarget) chooseRepository(ssoTarget); });
      if (ssoError === 'denied') showRepositoryProblem(ssoMessage); else $('login-error').textContent = ssoMessage;
    }
    return;
  }
  showLogin();
  loadRepositoryChoices();
  if (ssoError) {
    if (ssoError === 'denied') showRepositoryProblem(ssoMessage); else $('login-error').textContent = ssoMessage;
    return;
  }
  // Sign in automatically like the Dashboard.
  if (ssoEnabled && allowAutoSso()) startSso(false);
}).catch(() => showLogin());

$('switch-repository').onclick = () => {
  if (scanning || pendingOperations) { $('active-repository').title='أوقف الفهرسة وانتظر اكتمال الطلب قبل التبديل'; return; }
  showLogin(true);
  showRepositoryProblem('');
  $('password').value=''; $('repository-button').focus();
  loadRepositoryChoices();
};
// Back from the repository picker keeps the open session as it was: the back button, Escape, or a click outside the card.
function closeRepositoryPicker() {
  if ($('login-back').classList.contains('hidden')) return;
  closeRepositoryMenu(false);
  $('login-layer').classList.add('hidden');
  chooseRepository(sessionRepository);
  showRepositoryProblem('');
  $('switch-repository').focus();
}
$('login-back').onclick = closeRepositoryPicker;
$('login-layer').addEventListener('click', event => { if (event.target === $('login-layer')) closeRepositoryPicker(); });
document.addEventListener('keydown', event => {
  if (event.key !== 'Escape') return;
  if (!$('login-layer').classList.contains('hidden')) closeRepositoryPicker();
  else if (details) closeDetails();
});
$('discover-repositories').onclick = async () => {
  $('discover-repositories').disabled=true;
  try {
    const repositories=await api('/api/session/repositories',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({username:$('username').value.trim(),password:$('password').value,repositoryId:$('repository-id').value.trim()})});
    chooseRepository($('repository-id').value, repositories);
    $('login-error').textContent=`تم العثور على ${repositories.length} مستودع. اختر من قائمة المستودع ثم سجل الدخول.`;
  } catch(error) { $('login-error').textContent=error.message; }
  finally { $('discover-repositories').disabled=false; }
};
