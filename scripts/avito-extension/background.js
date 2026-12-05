// BestMac Avito Collector — service worker: интерфейс + сторож вкладок.
//
// GST-72: macOS 26 (Tahoe) + Liquid Glass — нативные popup-окна расширений
// у части пользователей не рендерятся вообще (баг подтверждён на форумах
// Apple Developer, не специфичен для этого расширения — воспроизводится
// у многих расширений сразу). Обход: интерфейс открывается ОБЫЧНОЙ вкладкой
// вместо action.default_popup (у вкладок эта проблема не наблюдается).
//
// GST-73: сбор замолкал через несколько часов и молчал об этом. Причина в том,
// что весь цикл жил внутри вкладки (setTimeout + location.reload в content.js),
// а вкладку никто не сторожил. Убивало сбор любое из трёх:
//   1. Chrome Memory Saver выгружает фоновые вкладки после простоя — вместе со
//      скриптом умирает и таймер, перезапустить его изнутри уже некому;
//   2. Avito отдаёт капчу — карточек 0, вкладка бесконечно перезагружает
//      файрвол, при этом в попапе не появляется никакой ошибки;
//   3. редирект уводит вкладку на URL вне masks манифеста — content-скрипт
//      больше не инжектится никогда.
// Лечение: расписание остаётся во вкладке (быстрый путь), но сверху живёт
// сторож на chrome.alarms. Alarms переживают сон service worker'а — в отличие
// от setTimeout внутри SW, который MV3 убивает через ~30 секунд простоя.
// Правило сторожа простое: на каждый URL мониторинга обязана существовать
// живая вкладка, подающая признаки жизни.

const POPUP_URL = chrome.runtime.getURL("popup.html");

// Те же 4 поисковые выдачи, что открывает попап (вся Россия, новые сверху).
const MONITOR_URLS = [
  "https://www.avito.ru/all/noutbuki?q=macbook&s=104",
  "https://www.avito.ru/all/nastolnye_kompyutery?q=imac&s=104",
  "https://www.avito.ru/all/nastolnye_kompyutery?q=mac+mini&s=104",
  "https://www.avito.ru/all/nastolnye_kompyutery?q=mac+studio&s=104",
];

const ALARM = "bm-watchdog";
// Вкладка обязана отчитаться раз в ~75с (REFRESH_MS в content.js). Считаем её
// застрявшей только после 4 минут тишины — это заведомо больше и такта, и
// джиттера, и троттлинга таймеров в фоновых вкладках: лечим реальные смерти,
// а не медленную загрузку.
const STUCK_MS = 4 * 60 * 1000;
const CAPTCHA_NOTIFY_COOLDOWN_MS = 30 * 60 * 1000;

const now = () => Date.now();

function get(keys) {
  return new Promise((resolve) => {
    try { chrome.storage.local.get(keys, (r) => resolve(r || {})); }
    catch (e) { resolve({}); }
  });
}
function set(obj) {
  return new Promise((resolve) => {
    try { chrome.storage.local.set(obj, () => resolve()); }
    catch (e) { resolve(); }
  });
}
function log(...a) { try { console.log("[BestMac SW]", ...a); } catch (e) {} }

async function getTab(tabId) {
  try { return await chrome.tabs.get(tabId); }
  catch (e) { return null; }   // вкладку закрыли
}

function ensureAlarm() {
  // periodInMinutes: 1 — минимально допустимый период для упакованного
  // расширения. Сторож дешёвый: один проход по 4 вкладкам.
  chrome.alarms.create(ALARM, { periodInMinutes: 1 });
}

chrome.runtime.onInstalled.addListener(ensureAlarm);
chrome.runtime.onStartup.addListener(ensureAlarm);

chrome.action.onClicked.addListener(async () => {
  const tabs = await chrome.tabs.query({ url: POPUP_URL });
  if (tabs.length) {
    await chrome.tabs.update(tabs[0].id, { active: true });
    await chrome.windows.update(tabs[0].windowId, { focused: true });
  } else {
    await chrome.tabs.create({ url: POPUP_URL });
  }
});

// ─── Пульс от content-скриптов ───────────────────────────────────────────────
chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  (async () => {
    if (!msg || !msg.type) return sendResponse({ ok: false });

    if (msg.type === "beat") {
      const tabId = sender.tab && sender.tab.id;
      if (!tabId) return sendResponse({ ok: false });
      const url = (sender.tab && sender.tab.url) || "";
      const { beats = {}, monitors = {}, adopted = {}, watchTabs = {} } = await get(
        ["beats", "monitors", "adopted", "watchTabs"]);
      beats[tabId] = { at: now(), count: msg.count | 0, captcha: !!msg.captcha, url };
      // GST-74: вкладку могли открыть по ссылке из бота («следить за этой
      // конфигурацией до N ₽»), а не кнопкой «Запустить мониторинг». Такая
      // вкладка собирает исправно, но раньше выпадала из-под сторожа и через
      // пару часов тихо умирала — ровно та болезнь, от которой сторож и заводили.
      // Считаем своей любую вкладку Avito, которая подаёт пульс.
      const managed = Object.values(monitors).indexOf(tabId) !== -1
        || Object.values(watchTabs).indexOf(tabId) !== -1;
      if (!managed && /:\/\/www\.avito\.ru\//.test(url)) adopted[tabId] = url;
      await set({ beats, adopted });
      if (msg.captcha) await notifyCaptcha();
      return sendResponse({ ok: true });
    }

    if (msg.type === "crawl_page") { await crawlPage(sender, msg); return sendResponse({ ok: true }); }
    if (msg.type === "is_crawl_tab") {
      const { crawl = null } = await get(["crawl"]);
      const yes = !!(crawl && crawl.running && sender.tab && sender.tab.id === crawl.tabId);
      return sendResponse({ crawl: yes });
    }
    if (msg.type === "crawl_start")  return sendResponse(await crawlStart());
    if (msg.type === "crawl_stop")   { await crawlStop("остановлен вручную"); return sendResponse({ ok: true }); }
    if (msg.type === "crawl_resume") return sendResponse(await crawlResume());
    if (msg.type === "crawl_state")  { const { crawl = null } = await get(["crawl"]); return sendResponse(crawl || {}); }

    if (msg.type === "start") { await start(); return sendResponse({ ok: true }); }
    if (msg.type === "stop")  { await stop();  return sendResponse({ ok: true }); }
    if (msg.type === "state") return sendResponse(await state());

    return sendResponse({ ok: false });
  })();
  return true;   // ответ асинхронный
});

// Капча требует живых рук: собирать нечего, пока её не пройдут в браузере.
async function notifyCaptcha() {
  const { lastCaptchaNotify = 0 } = await get(["lastCaptchaNotify"]);
  if (now() - lastCaptchaNotify < CAPTCHA_NOTIFY_COOLDOWN_MS) return;
  await set({ lastCaptchaNotify: now() });
  try {
    chrome.notifications.create({
      type: "basic",
      iconUrl: chrome.runtime.getURL("popup.html"),   // иконки нет — Chrome подставит свою
      title: "BestMac Collector — капча",
      message: "Avito просит подтвердить, что вы не робот. Откройте вкладку поиска и пройдите проверку, иначе сбор стоит.",
    });
  } catch (e) { log("notification fail", e && e.message); }
}

// ─── Запуск / остановка мониторинга ──────────────────────────────────────────
async function start() {
  const monitors = {};
  for (const url of MONITOR_URLS) {
    const tab = await chrome.tabs.create({ url, active: false });
    monitors[url] = tab.id;
  }
  await set({ monitors, beats: {}, monitoring: true, startedAt: now() });
  ensureAlarm();
  log("мониторинг запущен:", MONITOR_URLS.length, "вкладок");
}

// Без явной остановки сторож воскрешал бы вкладки, которые вы закрыли руками —
// закрыть мониторинг стало бы невозможно.
async function stop() {
  const { monitors = {} } = await get(["monitors"]);
  await set({ monitors: {}, beats: {}, monitoring: false });
  for (const id of Object.values(monitors)) {
    try { await chrome.tabs.remove(id); } catch (e) { /* уже закрыта */ }
  }
  // Будильник НЕ гасим: вкладки, открытые по ссылке из бота, живут отдельно
  // от четырёх основных, и сторож им нужен даже после остановки мониторинга.
  ensureAlarm();
  log("мониторинг остановлен (вкладки из бота продолжают сторожиться)");
}

async function state() {
  const { monitors = {}, beats = {}, monitoring = false, adopted = {} } = await get(
    ["monitors", "beats", "monitoring", "adopted"]);
  const tabs = [];
  const describe = async (url, tabId, fromBot) => {
    const b = beats[tabId] || null;
    const tab = await getTab(tabId);
    tabs.push({
      url,
      fromBot,
      alive: !!tab,
      discarded: !!(tab && tab.discarded),
      lastBeatAt: b ? b.at : null,
      count: b ? b.count : null,
      captcha: !!(b && b.captcha),
    });
  };
  for (const [url, tabId] of Object.entries(monitors)) await describe(url, tabId, false);
  for (const [tabId, url] of Object.entries(adopted)) await describe(url, Number(tabId), true);
  return { monitoring, tabs };
}

// ─── Сторож ──────────────────────────────────────────────────────────────────
chrome.alarms.onAlarm.addListener((a) => {
  if (a.name === ALARM) watchdog();
  if (a.name === CRAWL_ALARM) crawlNext();
});

async function watchdog() {
  const { monitoring = false, monitors = {}, beats = {} } = await get(
    ["monitoring", "monitors", "beats"]);

  // Вкладки из бота сторожим всегда: их могли открыть, ни разу не нажав
  // «Запустить мониторинг», и тогда ранний выход оставил бы их без присмотра.
  if (!monitoring) {
    await crawlWatch();
    const healedAdopted = await watchAdopted(beats) + await watchFilters(beats);
    await set({ lastWatchdogAt: now(), lastHealed: healedAdopted });
    return;
  }

  let healed = 0;
  for (const url of MONITOR_URLS) {
    const tabId = monitors[url];
    const tab = tabId ? await getTab(tabId) : null;

    // 1. Вкладку закрыли (или её не было) — открываем заново.
    if (!tab) {
      const fresh = await chrome.tabs.create({ url, active: false });
      monitors[url] = fresh.id;
      healed++;
      log("вкладка пересоздана:", url);
      continue;
    }

    // 2. Chrome выгрузил вкладку из памяти — скрипт и таймер мертвы.
    if (tab.discarded) {
      try { await chrome.tabs.reload(tabId); healed++; log("выгруженная вкладка разбужена:", url); }
      catch (e) { log("reload fail", e && e.message); }
      continue;
    }

    // 3. Тишина дольше STUCK_MS — вкладка жива, но не собирает: капча,
    //    редирект вне masks манифеста или сбой скрипта. Возврат на канонический
    //    URL лечит все три разом (reload застрявший редирект не починил бы).
    const b = beats[tabId];
    const silentFor = b ? now() - b.at : Infinity;
    if (silentFor > STUCK_MS) {
      try {
        await chrome.tabs.update(tabId, { url });
        healed++;
        log("молчащая вкладка возвращена на URL мониторинга:", url,
            "тишина:", Math.round(silentFor / 1000), "с");
      } catch (e) { log("update fail", e && e.message); }
    }
  }

  healed += await watchAdopted(beats);
  healed += await watchFilters(beats);
  await crawlWatch();
  await set({ monitors, lastWatchdogAt: now(), lastHealed: healed });
}

// Вкладки, открытые вручную по ссылке из бота. Отличие от основных: закрытую
// НЕ воскрешаем — её закрыл человек, и это его решение. Лечим только то, что
// сломалось само: выгрузку из памяти и молчание.
async function watchAdopted(beats) {
  const { adopted = {} } = await get(["adopted"]);
  let healed = 0;
  let dirty = false;
  for (const [id, url] of Object.entries(adopted)) {
    const tabId = Number(id);
    const tab = await getTab(tabId);
    if (!tab) { delete adopted[id]; dirty = true; continue; }

    if (tab.discarded) {
      try { await chrome.tabs.reload(tabId); healed++; log("подхваченная вкладка разбужена:", url); }
      catch (e) { log("reload fail", e && e.message); }
      continue;
    }
    const b = beats[tabId];
    const silentFor = b ? now() - b.at : Infinity;
    if (silentFor > STUCK_MS) {
      try { await chrome.tabs.update(tabId, { url }); healed++; log("подхваченная вкладка возвращена:", url); }
      catch (e) { log("update fail", e && e.message); }
    }
  }
  if (dirty) await set({ adopted });
  return healed;
}

// Фильтры Авито из бота (/filter, docs/avito-filter-watch.md). Список приходит
// от сервера через content.js (storage.watchUrls). На каждый фильтр — своя
// фоновая вкладка: нет — открываем, фильтр удалили в боте — закрываем,
// выгружена или молчит — лечим, как основные вкладки. Пока сервер ни разу не
// ответил списком (watchUrls не массив) — ничего не трогаем.
async function watchFilters(beats) {
  const { watchUrls, watchTabs = {} } = await get(["watchUrls", "watchTabs"]);
  if (!Array.isArray(watchUrls)) return 0;
  const want = new Set(watchUrls);
  let healed = 0;
  for (const [url, tabId] of Object.entries(watchTabs)) {
    if (want.has(url)) continue;
    try { await chrome.tabs.remove(tabId); } catch (e) { /* уже закрыта */ }
    delete watchTabs[url];
    log("фильтр снят в боте — вкладка закрыта:", url);
  }
  for (const url of watchUrls) {
    const tabId = watchTabs[url];
    const tab = tabId ? await getTab(tabId) : null;
    if (!tab) {
      const fresh = await chrome.tabs.create({ url, active: false });
      watchTabs[url] = fresh.id;
      healed++;
      log("вкладка фильтра открыта:", url);
      continue;
    }
    if (tab.discarded) {
      try { await chrome.tabs.reload(tabId); healed++; } catch (e) { log("reload fail", e && e.message); }
      continue;
    }
    const b = beats[tabId];
    const silentFor = b ? now() - b.at : Infinity;
    if (silentFor > STUCK_MS) {
      try { await chrome.tabs.update(tabId, { url }); healed++; log("молчащий фильтр перезапущен:", url); }
      catch (e) { log("update fail", e && e.message); }
    }
  }
  await set({ watchTabs });
  return healed;
}

// ─── Обход цен по кнопке (docs/night-crawl.md) ───────────────────────────────
// Владелец жмёт «Обновить цены» — одна фоновая вкладка по очереди проходит
// ссылки моделей (Москва) от сервера: страницы 1–3, пауза 30–60 с. Карточки
// уходят на сервер как у коллектора, в конце — отметка crawl_done, и VPS сразу
// пересобирает базу цен. Капча или блокировка — пауза до «Продолжить».
const CRAWL_ALARM = "bm-crawl-next";
const CRAWL_MAX_PAGES = 3;
const CRAWL_FULL_PAGE = 45;          // меньше — дальше листать нечего
const CRAWL_STUCK_MS = 4 * 60 * 1000;

function crawlPageUrl(c) {
  const base = c.queue[c.model];
  const url = c.page > 1 ? base + (base.includes("?") ? "&" : "?") + "p=" + c.page : base;
  return url + "#bmcrawl";
}

async function crawlNavigate(c) {
  const url = crawlPageUrl(c);
  let tab = c.tabId ? await getTab(c.tabId) : null;
  if (!tab) {
    tab = await chrome.tabs.create({ url, active: false });
    c.tabId = tab.id;
  } else {
    await chrome.tabs.update(c.tabId, { url });
  }
  c.navAt = now();
  await set({ crawl: c });
}

async function crawlStart() {
  const { crawlUrls, crawl = null } = await get(["crawlUrls", "crawl"]);
  if (crawl && crawl.running) return { ok: false, error: "обход уже идёт" };
  if (!Array.isArray(crawlUrls) || !crawlUrls.length) {
    return { ok: false, error: "нет списка моделей от сервера: запустите мониторинг, подождите 1–5 минут и нажмите снова" };
  }
  const c = { running: true, paused: false, reason: "", queue: crawlUrls, model: 0, page: 1,
              cards: 0, pages: 0, startedAt: now(), finishedAt: null, tabId: null, navAt: 0 };
  await crawlNavigate(c);
  ensureAlarm();
  return { ok: true, total: crawlUrls.length };
}

async function crawlStop(reason) {
  const { crawl = null } = await get(["crawl"]);
  if (!crawl) return;
  crawl.running = false;
  crawl.paused = false;
  crawl.reason = reason || "";
  try { if (crawl.tabId) await chrome.tabs.remove(crawl.tabId); } catch (e) { /* уже закрыта */ }
  crawl.tabId = null;
  await set({ crawl });
  chrome.alarms.clear(CRAWL_ALARM);
}

async function crawlResume() {
  const { crawl = null } = await get(["crawl"]);
  if (!crawl || !crawl.running) return { ok: false, error: "обход не запущен" };
  crawl.paused = false;
  crawl.reason = "";
  await crawlNavigate(crawl);
  return { ok: true };
}

async function crawlPage(sender, msg) {
  const { crawl = null } = await get(["crawl"]);
  if (!crawl || !crawl.running || crawl.paused) return;
  if (!sender.tab || sender.tab.id !== crawl.tabId) return;
  if (msg.captcha) {
    crawl.paused = true;
    crawl.reason = "капча — решите её во вкладке обхода и нажмите «Продолжить»";
    await set({ crawl });
    await notifyCaptcha();
    return;
  }
  // Просили страницу 2–3, а Авито вернул первую (такой страницы нет) — модель
  // пройдена; карточки первой страницы уже засчитаны, повторно не считаем.
  if (crawl.page > 1 && msg.url && !/[?&]p=\d+/.test(msg.url)) {
    crawl.model += 1;
    crawl.page = 1;
    if (crawl.model >= crawl.queue.length) { await crawlFinish(crawl); return; }
    await set({ crawl });
    chrome.alarms.create(CRAWL_ALARM, { when: now() + 30000 + Math.floor(Math.random() * 30000) });
    return;
  }
  const count = msg.count | 0;
  if (count === 0 && !msg.empty && crawl.page === 1) {
    crawl.paused = true;
    crawl.reason = "Авито не отдаёт объявления (похоже на блокировку) — проверьте VPN и нажмите «Продолжить» позже";
    await set({ crawl });
    return;
  }
  crawl.cards += count;
  crawl.pages += 1;
  if (count >= CRAWL_FULL_PAGE && crawl.page < CRAWL_MAX_PAGES) {
    crawl.page += 1;
  } else {
    crawl.model += 1;
    crawl.page = 1;
  }
  if (crawl.model >= crawl.queue.length) {
    await crawlFinish(crawl);
    return;
  }
  await set({ crawl });
  chrome.alarms.create(CRAWL_ALARM, { when: now() + 30000 + Math.floor(Math.random() * 30000) });
}

async function crawlNext() {
  const { crawl = null } = await get(["crawl"]);
  if (!crawl || !crawl.running || crawl.paused) return;
  await crawlNavigate(crawl);
}

async function crawlFinish(crawl) {
  crawl.running = false;
  crawl.finishedAt = now();
  crawl.reason = "";
  try { if (crawl.tabId) await chrome.tabs.remove(crawl.tabId); } catch (e) { /* уже закрыта */ }
  crawl.tabId = null;
  await set({ crawl });
  // Отметка «обход закончен»: VPS сразу запускает синк базы цен
  const { endpoint, token } = await get(["endpoint", "token"]);
  if (!token) return;
  try {
    await fetch(endpoint || "https://bestmac.ru/api/intake", {
      method: "POST",
      headers: { "content-type": "application/json", "x-intake-token": token },
      body: JSON.stringify({ cards: [], crawl_done: true }),
    });
    log("обход закончен, сервер уведомлён");
  } catch (e) { log("crawl_done не ушёл:", e && e.message); }
}

// Вкладка обхода молчит дольше CRAWL_STUCK_MS (страница не догрузилась, Chrome
// выгрузил вкладку) — открываем ту же страницу заново. Зовётся сторожем.
async function crawlWatch() {
  const { crawl = null } = await get(["crawl"]);
  if (!crawl || !crawl.running || crawl.paused || !crawl.navAt) return;
  if (now() - crawl.navAt > CRAWL_STUCK_MS) {
    log("вкладка обхода молчит — открываю страницу заново");
    await crawlNavigate(crawl);
  }
}
