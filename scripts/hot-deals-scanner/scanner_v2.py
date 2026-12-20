#!/usr/bin/env python3
"""
Scanner v2 — детектор лотов НИЖЕ ЖИВОГО РЫНКА для перекупа.

Переделка (vs прежней версии):
- «Низ рынка» считается не по замороженному снимку базы (min из ~5 устаревших
  сэмплов), а по ЖИВОЙ выборке: грузим несколько страниц выдачи, строим
  распределение цен сопоставимых лотов прямо сейчас, сравниваем с медианой + P20.
  → больше нет «бот зовёт низом рынка лот, ниже которого висит десяток дешевле».
- Гейт состояния: полное описание объявления анализируется на дефекты, % АКБ,
  циклы. Жёсткий дефект → лот вообще не уходит в алерт. → больше нет «все
  присланные аппараты с проблемами».
- Скоринг перекупа: якорь — выкупная цена и запас маржи; чистое состояние
  поднимает, подозрительно дешёвое без подтверждения — топится.
- Сканер больше НЕ пишет одно-сэмпловые конфиги в базу цен (убрано загрязнение).
"""
import json
import os
import re
import subprocess
import sys
import time
import random
import logging
import statistics
import argparse
import html
import hashlib
import urllib3
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit, urljoin

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# Добавляем scripts/ в path
sys.path.insert(0, str(Path(__file__).parent.parent))

from common.classifier import classify, config_to_db_key, processor_label
from common.condition import analyze_condition, defect_text
from common.price_identity import config_key, row_identity
from common.subscriptions import load_subscriptions, find_matches, record_hits
from common.url_watches import (
    URL_WATCHES_FILE, load_watches, save_watches, find_watch, decide, merge_state,
    alert_text as watch_alert_text, rate_warn_text, normalize_url,
)

# Обход цен по кнопке в расширении (docs/night-crawl.md): ссылки моделей — Москва
MODELS_CONFIG_FILE = Path(os.environ.get('MODELS_CONFIG_PATH', 'public/data/models-config.json'))


def crawl_keys_from(entries) -> set:
    """Ключи вкладок обхода цен — по ним карточка из обхода узнаётся по source_url."""
    keys = set()
    for e in entries or []:
        norm = normalize_url((e or {}).get('url') or '') if isinstance(e, dict) else None
        if norm:
            keys.add(norm[1])
    return keys


def _load_crawl_keys() -> set:
    try:
        return crawl_keys_from(json.loads(MODELS_CONFIG_FILE.read_text(encoding='utf-8')).get('entries'))
    except (OSError, ValueError, AttributeError):
        return set()

from common.market import robust_stats, assess_deal, MarketStats, resale_profit, tiered_resale, fake_signals
from common.negotiator import motivation_score, MotivationReport
from common.ai_review import review_lot, format_block
from common.config import (
    SCAN_FAMILIES, JUNK_KEYWORDS, NEW_SEALED_KEYWORDS, URGENT_KEYWORDS, MOSCOW_MARKERS, MOSCOW_REGION_CITY_SLUGS,
    MIN_PRICE, MAX_PRICE, PRICE_THRESHOLD_FACTOR, MIN_YEARS,
    SCAN_PAGES_PER_FAMILY, MIN_COMPS, MIN_MARGIN, SCAM_FLOOR, BUYOUT_FACTOR,
    BATTERY_HARD, BATTERY_SOFT, CYCLES_HARD, CYCLES_SOFT,
    STALE_PRICES_HOURS, STALE_ALERT_COOLDOWN_HOURS, EXCLUDE_INTEL_FAMILIES,
    STALE_LISTING_DAYS, STALE_MIN_DROP, STALE_SCAN_PAGES, STALE_MAX_LEADS, REGISTRY_MAX,
    RESELLER_REVIEWS, DELIVERY_MAX_PRICE, WATCH_DROP, WATCH_DAYS,
    MIN_PROFIT_RUB, PROFIT_MODE, QUICK_SALE_DAYS,
)

try:
    from curl_cffi import requests as curl_requests
    CURL_AVAILABLE = True
except ImportError:
    CURL_AVAILABLE = False

try:
    import requests as std_requests
    from bs4 import BeautifulSoup
except ImportError:
    print("Error: pip install curl_cffi requests beautifulsoup4 lxml")
    exit(1)

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger("ScannerV2")

if CURL_AVAILABLE:
    logger.info("✅ curl_cffi доступен")

# ─── Конфигурация ─────────────────────────────────────────────────────────────
def _load_dotenv():
    """Минимальный загрузчик .env (рядом со скриптом или в рабочей папке).
    Без зависимостей. НЕ перетирает уже заданные переменные окружения."""
    bases = []
    try:
        bases.append(Path(__file__).resolve().parent)
    except NameError:
        pass
    bases.append(Path.cwd())
    for base in bases:
        envf = base / ".env"
        if not envf.exists():
            continue
        try:
            for line in envf.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, _, v = line.partition("=")
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
        except Exception:
            pass


_load_dotenv()


PRICES_FILE  = Path(os.environ.get('PRICES_FILE_PATH', 'public/data/avito-prices.json'))
SEEN_FILE    = Path(os.environ.get('SEEN_FILE_PATH', 'public/data/seen-hot-deals.json'))
HISTORY_FILE = Path(os.environ.get('PRICE_HISTORY_PATH', 'public/data/price-history.json'))
DIGEST_FILE  = Path(os.environ.get('DIGEST_FILE_PATH', 'public/data/pending-digest.json'))
HEALTH_FILE  = Path(os.environ.get('PARSER_HEALTH_PATH', 'public/data/parser-health.json'))
# Очередь лидов для бота переговоров (scripts/negotiation-bot/bot.py)
QUEUE_FILE   = Path(os.environ.get('NEGOTIATION_QUEUE_PATH', 'public/data/negotiation-queue.json'))
# Реестр объявлений (для охотника за залежавшимися): когда впервые увидели, история цены
REGISTRY_FILE = Path(os.environ.get('LISTING_REGISTRY_PATH', 'public/data/listing-registry.json'))
# Вотчлист: лоты, помеченные «⭐ Слежу» в боте (бот пишет, --watch проверяет)
WATCHLIST_FILE = Path(os.environ.get('WATCHLIST_PATH', 'public/data/watchlist.json'))
# Входящие карточки от домашнего расширения (intake-сервер пишет, --intake читает)
INCOMING_FILE = Path(os.environ.get('INTAKE_CARDS_PATH', 'public/data/incoming-cards.json'))
# Пульс обработчика intake (для кнопки «Статус» в боте)
PROC_STATS_FILE = Path(os.environ.get('INTAKE_PROC_STATS_PATH', 'public/data/intake-proc-stats.json'))
# Сырые цены по конфигам из потока коллектора (без троттлинга) → для --modal-report
RAW_PRICES_FILE = Path(os.environ.get('INTAKE_RAW_PRICES_PATH', 'public/data/intake-raw-prices.json'))
RAW_CAP = 400   # максимум цен на конфиг (скользящее окно)


def modal_center(prices, window=None):
    """Центр самого плотного ценового кластера (устойчив к перекуп-хвосту).
    То же, что в парсере; используется для отчёта по данным коллектора."""
    prices = sorted(prices)
    n = len(prices)
    if n < 4:
        return int(statistics.median(prices)) if prices else 0
    if window is None:
        window = max(5000, int(statistics.median(prices) * 0.12))
    best_cnt, best_i = -1, 0
    for i in range(n):
        hi = prices[i] + window
        j = i
        while j < n and prices[j] <= hi:
            j += 1
        if (j - i) > best_cnt:
            best_cnt, best_i = j - i, i
    hi = prices[best_i] + window
    cluster = [p for p in prices if prices[best_i] <= p <= hi]
    return int(statistics.median(cluster))

# Точечные алерты: в реальном времени шлём только score >= MIN_NOTIFY_SCORE,
# лоты 40..74 копим в дайджест (одно сообщение вечером — крон с флагом --digest).
MIN_NOTIFY_SCORE = int(os.environ.get('MIN_NOTIFY_SCORE', '50'))
DIGEST_MIN_SCORE = int(os.environ.get('DIGEST_MIN_SCORE', '40'))

TELEGRAM_URL  = os.environ.get('TELEGRAM_NOTIFY_URL')
RUCAPTCHA_API_KEY = os.environ.get('RUCAPTCHA_API_KEY', '')

# Env-переменные для scan URL (опционально — если не заданы, берутся из config.py)
SCAN_URL = os.environ.get('SCAN_URL')  # legacy: одиночный URL

# Прокси
PROXY_URL     = os.environ.get('PROXY_URL', '').strip().strip('"').strip("'")
CHANGE_IP_URL = os.environ.get('CHANGE_IP_URL', '').strip().strip('"').strip("'")

# ─── GST-74: расход капчи ────────────────────────────────────────────────────
# Разбор сентябрьского перерасхода: капча решалась практически на КАЖДОЙ
# загрузке страницы (1536 загрузок в сутки ≈ 1536 решений), баланс ушёл
# в минус и сканер молча встал на двое суток. Три предохранителя:
#   1) потолок решений на прогон — от разгона, когда Avito злой;
#   2) меньше попыток на страницу — третья почти никогда не спасала;
#   3) сигнал о балансе ДО прогона, а не только в суточной сводке.
CAPTCHA_MAX_PER_RUN = int(os.environ.get('CAPTCHA_MAX_PER_RUN', '40'))
CAPTCHA_ATTEMPTS_PER_PAGE = int(os.environ.get('CAPTCHA_ATTEMPTS_PER_PAGE', '2'))
CAPTCHA_LOW_BALANCE = float(os.environ.get('CAPTCHA_LOW_BALANCE', '50'))
CAPTCHA_STATE_FILE = Path(os.environ.get('CAPTCHA_STATE_PATH',
                                         'public/data/captcha-state.json'))
# Сессия Avito между прогонами: куки после решённой капчи переживают процесс,
# иначе каждый из прогонов в сутки начинает с нуля и платит за прогрев заново.
SESSION_FILE = Path(os.environ.get('AVITO_SESSION_PATH',
                                   'public/data/avito-session.json'))


# GST-74: сканер как резерв. Домашний коллектор (Mac mini + расширение) ищет
# с жилого IP и без капчи, поэтому пока он жив, серверный скан — чистый расход:
# он повторяет ту же работу за деньги. Просыпаемся только на тревогу.
SCANNER_STANDBY = os.environ.get('SCANNER_STANDBY', '1').lower() not in ('0', 'false', 'no', '')
COLLECTOR_ALIVE_MIN = int(os.environ.get('COLLECTOR_ALIVE_MIN', '20'))
INTAKE_STATS_FILE = Path(os.environ.get('INTAKE_STATS_PATH', 'public/data/intake-stats.json'))


def should_run_scan(collector_last_at, now, *, standby=None, alive_min=None):
    """Нужен ли серверный скан. → (bool, причина). Чистая функция.

    «Жив» считается по последнему POST от расширения. Расширение шлёт пульс
    даже когда новых лотов нет, поэтому тишина здесь означает реальную поломку,
    а не просто спокойный час на Avito.
    """
    standby = SCANNER_STANDBY if standby is None else standby
    alive_min = COLLECTOR_ALIVE_MIN if alive_min is None else alive_min
    if not standby:
        return True, "режим ожидания выключен"
    if not collector_last_at:
        return True, "коллектор ещё ни разу не присылал карточки"
    silent = now - collector_last_at
    if silent <= alive_min * 60:
        mins = max(0, int(silent // 60))
        return False, f"коллектор жив (последние карточки {mins} мин назад) — скан не нужен"
    return True, f"коллектор молчит {int(silent // 60)} мин — подстраховываем сканом"


class CaptchaBudget:
    """Потолок платных решений на один прогон. limit=0 — без потолка."""

    def __init__(self, limit: int):
        self.limit = int(limit or 0)
        self.spent = 0

    def allow(self) -> bool:
        return self.limit <= 0 or self.spent < self.limit

    def charge(self) -> None:
        self.spent += 1

    @property
    def left(self) -> int:
        return 0 if self.limit <= 0 else max(0, self.limit - self.spent)


CAPTCHA_BUDGET = CaptchaBudget(CAPTCHA_MAX_PER_RUN)


def low_balance_alert(balance, state, now, *, threshold=None, cooldown_h=12):
    """Чистая функция: что сказать про баланс капчи. → (текст | None, патч состояния).

    Предупреждаем, но НЕ останавливаем прогон — решение владельца: пусть лучше
    сканер работает, пока может. Повтор не чаще cooldown_h; пополнение
    подтверждаем, иначе непонятно, дошли деньги или нет.
    """
    threshold = CAPTCHA_LOW_BALANCE if threshold is None else threshold
    if balance is None:
        return None, {}
    was_low = bool(state.get("low"))

    if balance > threshold:
        if was_low:
            return (f"🟢 <b>Баланс капчи пополнен</b> — {balance:.2f} ₽, сканер в норме.",
                    {"low": False, "alert_at": now})
        return None, {}

    if was_low and now - (state.get("alert_at") or 0) < cooldown_h * 3600:
        return None, {}
    return (f"🔴 <b>Баланс капчи на исходе: {balance:.2f} ₽</b>\n\n"
            "Когда он уйдёт в ноль, Avito перестанет пускать сканер и новые лоты "
            "будут проходить мимо — молча. Пополните rucaptcha.\n"
            "Расширение в браузере от этого не зависит и продолжит собирать.",
            {"low": True, "alert_at": now})


AVITO_CAPTCHA_ID = '2d9c743cf7d63dbc9db578a608196bcd'
AVITO_VERIFY_URL = 'https://www.avito.ru/web/1/firewallCaptcha/verify'
USER_AGENT = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
              'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36')

CURL_BROWSERS = ["chrome110", "chrome107", "chrome104", "chrome101", "chrome100"]


def resale_limits(price, quick):
    if PROFIT_MODE == 'fixed':
        return resale_profit(price, quick, MIN_PROFIT_RUB)
    return tiered_resale(price, quick)


def listing_id(url):
    m = re.search(r'_(\d{6,})/?$', clean_url(url))
    return m.group(1) if m else clean_url(url)


def clean_url(url):
    return url.split('?')[0]


# ─── Контроль свежести базы цен (дохлый-выключатель парсера) ─────────────────
def parse_generated_at(s):
    """Парсит generated_at из avito-prices.json. None, если формат не распознан."""
    if not s:
        return None
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%a %b %d %H:%M:%S %Y"):
        try:
            return datetime.strptime(str(s).strip(), fmt)
        except (ValueError, TypeError):
            continue
    return None


STALE_DB_DAYS = 7   # запись базы старше — не доверяем ей при наличии живых данных


def db_entry_is_stale(updated_at, now=None, max_days=STALE_DB_DAYS):
    """True, если запись базы протухла (CI-парсер троттлится и неделями не обновляет
    горячие конфиги — старая медиана на падающем рынке завышена → ложно-выгодные).
    Нераспознанная/отсутствующая дата = протухла (perestrahovka)."""
    dt = parse_generated_at(updated_at)
    if dt is None:
        return True
    now = now or datetime.now()
    return (now - dt).days >= max_days


def should_alert_stale(age_hours, last_alert_iso, now, threshold_hours, cooldown_hours):
    """Решает, слать ли алерт о застрявшем парсере (с учётом кулдауна)."""
    if age_hours is None or age_hours < threshold_hours:
        return False
    if last_alert_iso:
        try:
            last = datetime.fromisoformat(last_alert_iso)
            if (now - last).total_seconds() < cooldown_hours * 3600:
                return False
        except (ValueError, TypeError):
            pass
    return True


def watch_triggers(entry, current_price, now, drop=WATCH_DROP, days=WATCH_DAYS):
    """Что сработало по отслеживаемому лоту: 'drop' (цена упала с прошлого показа)
    и/или '2wk' (висит >= N дней, ещё не сигналили). Чистая функция."""
    reasons = []
    base = int(entry.get('last_alert_price') or entry.get('watch_price') or 0)
    if current_price and base and current_price <= base * (1 - drop):
        reasons.append('drop')
    if not entry.get('alerted_2wk'):
        try:
            if (now - datetime.fromisoformat(entry['added_at'])).days >= days:
                reasons.append('2wk')
        except (ValueError, TypeError, KeyError):
            pass
    return reasons


def merge_watchlist(snapshot, dropped_urls, disk):
    """Сливает наш снимок вотчлиста (после прогона) с актуальным состоянием на диске.
    Прогон --watch идёт минуты; бот за это время мог добавить/удалить лоты (⭐/👎).
    Правила: диск — источник истины по составу; снятые/проданные (dropped_urls) убираем;
    наши обновления полей (last_alert_price/alerted_2wk) переносим ТОЛЬКО на тот же
    экземпляр (совпадает added_at), чтобы не затереть только что пере-добавленный лот.
    Чистая функция. """
    final = dict(disk)
    for u in dropped_urls:
        final.pop(u, None)
    for u, e in snapshot.items():
        cur = final.get(u)
        if cur is not None and cur.get('added_at') == e.get('added_at'):
            for k in ('last_alert_price', 'alerted_2wk'):
                if k in e:
                    cur[k] = e[k]
    return final


def _read_cards(p):
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def drain_incoming(path):
    """Атомарно забирает накопленные intake-карточки + ВОССТАНАВЛИВАЕТ остаток от
    упавшего прошлого прогона (.processing.json, который не успели удалить). Дедупит
    по url и перезаписывает объединённую пачку в proc — чтобы при падении обработки
    карточки не потерялись (следующий прогон их подхватит). Возвращает (uniq, proc_path);
    proc_path=None если ничего нет. Вызывающий удаляет proc_path ТОЛЬКО после успеха."""
    proc = path.with_suffix('.processing.json')
    raw = []
    # 1) остаток от упавшего прогона — читаем ДО перезатирания
    if proc.exists():
        raw += _read_cards(proc)
    # 2) свежая пачка — атомарно забираем (содержимое proc уже в raw)
    if path.exists():
        try:
            os.replace(path, proc)
        except Exception:
            proc = path
        raw += _read_cards(proc)
    if not raw:
        return [], (proc if proc.exists() else None)
    latest = {c['url']: c for c in raw if isinstance(c, dict) and c.get('url')}
    uniq = list(latest.values())
    # объединённую пачку фиксируем в proc → переживёт падение process_cards
    try:
        proc.write_text(json.dumps(uniq, ensure_ascii=False), encoding='utf-8')
    except Exception:
        pass
    return uniq, proc


def run_intake(incoming_path, process_fn):
    """Оркестрация --intake: забрать пачку (с восстановлением), обработать через
    process_fn(uniq) и удалить proc ТОЛЬКО при успехе (при падении — оставить для
    повтора). Возвращает (n_cards, ok). Вынесено из CLI ради тестируемости."""
    uniq, proc = drain_incoming(incoming_path)
    if not uniq:
        if proc is not None:
            try:
                proc.unlink()       # пусто/битьё — чистим
            except Exception:
                pass
        return 0, True
    ok = False
    try:
        process_fn(uniq)
        ok = True
    except Exception as e:
        # proc НЕ трогаем → следующий прогон подхватит (без потери карточек)
        logger.error(f"intake: обработка упала, пачка сохранена для повтора: {e}")
    if ok and proc is not None:
        try:
            proc.unlink()           # успех → пачка обработана (вне try обработки)
        except Exception as e:
            logger.warning(f"intake: не удалось удалить proc: {e}")
    return len(uniq), ok


# ─── Капча (из scanner v1 / parser.py) ───────────────────────────────────────

def is_captcha_page(page) -> bool:
    # GST-72: page.query_selector падает с "Execution context was destroyed,
    # most likely because of a navigation", если проверка попадает в окно между
    # goto() и стабилизацией DOM (напр. клиентский редирект после файрвола).
    # Раньше это было необработанным исключением — роняло весь многочасовой
    # прогон scanner_v2.py целиком. Транзиентная гонка не должна убивать job:
    # трактуем как "не капча" — вызывающий код и так перепроверяет на след. шаге.
    try:
        return page.query_selector('div.firewall-container') is not None
    except Exception:
        return False


def solve_captcha(page) -> bool:
    if not RUCAPTCHA_API_KEY:
        logger.warning("⚠️ RUCAPTCHA_API_KEY не задан")
        return False
    # GST-74: потолок на прогон. Без него «злой» день на Avito вычерпывал
    # баланс за один заход — каждая попытка тут стоит живых денег.
    if not CAPTCHA_BUDGET.allow():
        logger.error(f"🛑 Бюджет капчи на прогон исчерпан "
                     f"({CAPTCHA_BUDGET.spent}/{CAPTCHA_BUDGET.limit}) — дальше не платим")
        return False
    CAPTCHA_BUDGET.charge()
    try:
        from twocaptcha import TwoCaptcha
        solver = TwoCaptcha(RUCAPTCHA_API_KEY, server='rucaptcha.com', defaultTimeout=120)

        logger.info(f"[ШАГ 1] 🧩 GeeTest v4 | captcha_id: {AVITO_CAPTCHA_ID}")
        logger.info("[ШАГ 1] ⏳ Отправляем в RuCaptcha (20-60 сек)...")
        result = solver.geetest_v4(captcha_id=AVITO_CAPTCHA_ID, url=page.url)
        logger.info(f"[ШАГ 1] ✅ RuCaptcha ответила")

        code = result['code']
        code_data = json.loads(code) if isinstance(code, str) else code

        js_payload = json.dumps({
            'captcha': '',
            'hCaptchaResponse': '',
            'captcha_id': AVITO_CAPTCHA_ID,
            'lot_number': code_data['lot_number'],
            'pass_token': code_data['pass_token'],
            'gen_time': code_data['gen_time'],
            'captcha_output': code_data['captcha_output'],
        })

        logger.info(f"[ШАГ 3] 📤 POST → {AVITO_VERIFY_URL}")
        resp_data = page.evaluate(f"""async () => {{
            const resp = await fetch('{AVITO_VERIFY_URL}', {{
                method: 'POST',
                headers: {{
                    'accept': '*/*',
                    'content-type': 'application/json',
                    'origin': 'https://www.avito.ru',
                    'referer': window.location.href,
                }},
                credentials: 'include',
                body: JSON.stringify({js_payload}),
            }});
            return await resp.json();
        }}""")
        logger.info(f"[ШАГ 3] Ответ: {str(resp_data)[:200]}")

        if not resp_data.get('result', {}).get('verified', False):
            logger.error("[ШАГ 3] ❌ verified=False")
            return False
        logger.info("[ШАГ 3] ✅ Капча пройдена!")

        logger.info("[ШАГ 4] 🔄 Перезагружаем страницу...")
        page.reload(wait_until='domcontentloaded', timeout=20000)
        page.wait_for_timeout(3000)
        logger.info(f"[ШАГ 4] firewall-container: {is_captcha_page(page)}")
        return not is_captcha_page(page)

    except Exception as e:
        logger.error(f"❌ Ошибка капчи: {e}")
        return False


def navigate_with_captcha(page, url: str) -> bool:
    try:
        page.goto(url, wait_until='domcontentloaded', timeout=30000)
        page.wait_for_timeout(random.randint(1500, 3000))
    except Exception as e:
        logger.warning(f"⚠️ Ошибка goto: {e}")
        return False

    # GST-74: было 3 попытки на страницу. Третья почти никогда не спасала —
    # если два верных токена подряд не пустили, Avito держит нас за бота и
    # платить дальше бессмысленно. Число вынесено в env на случай, если
    # поведение файрвола изменится.
    for attempt in range(1, CAPTCHA_ATTEMPTS_PER_PAGE + 1):
        if not is_captcha_page(page):
            return True
        logger.warning(f"🛡 Капча (попытка {attempt}/{CAPTCHA_ATTEMPTS_PER_PAGE})")
        if not solve_captcha(page):
            return False
        page.wait_for_timeout(3000)

    return not is_captcha_page(page)


# ─── Парсинг времени публикации ──────────────────────────────────────────────
def parse_item_age(item):
    try:
        date_tag = (
            item.select_one('[data-marker="item-date"]') or
            item.select_one('p[class*="date"]') or
            item.select_one('[class*="dateInfo"]')
        )
        return parse_age_text(date_tag.get_text(strip=True) if date_tag else '')
    except Exception:
        return "?", 999


def parse_age_text(text):
    try:
        raw = (text or '').lower()
        if 'только что' in raw or 'секунд' in raw:
            return raw, 0

        if 'минут' in raw or 'мин' in raw:
            m = re.search(r'(\d+)', raw)
            mins = int(m.group(1)) if m else 30
            return f"{mins} мин", mins

        if 'час' in raw:
            m = re.search(r'(\d+)', raw)
            hrs = int(m.group(1)) if m else 2
            return f"{hrs} ч", hrs * 60

        if 'сегодня' in raw:
            m = re.search(r'(\d{1,2}):(\d{2})', raw)
            if m:
                h, mn = int(m.group(1)), int(m.group(2))
                now = datetime.now()
                pub = now.replace(hour=h, minute=mn, second=0)
                diff = max(0, int((now - pub).total_seconds() / 60))
                label = f"{diff} мин" if diff < 60 else f"{diff // 60} ч"
                return label, diff
            return "сегодня", 120

        if 'вчера' in raw:
            return "вчера", 60 * 24

        m = re.search(r'(\d+)\s*д', raw)
        if m:
            days = int(m.group(1))
            return f"{days} дн", days * 60 * 24

    except Exception:
        pass
    return "?", 999


# ─── Ключ живой выборки рынка ────────────────────────────────────────────────
def live_key(config):
    """Каноничный ключ для группировки сопоставимых лотов в живой выборке.
    Группируем по семейству+чипу+экрану+RAM+SSD — это и есть «такой же аппарат».
    GST-77: определение живёт в common.price_identity.config_key — тем же ключом
    идентифицируются строки базы цен, расхождения быть не должно."""
    return config_key(config)


# ─── Скоринг сделки (перекуп: якорь — выкуп + чистота состояния) ──────────────
def is_reseller(seller_reviews, seller_type):
    """Перекупщик: «Магазин» или частник с большим числом отзывов (торг бесполезен)."""
    if seller_type == "Магазин":
        return True
    return bool(seller_reviews is not None and seller_reviews >= RESELLER_REVIEWS)


def score_deal(price, stats, buyout, condition, is_private, is_moscow,
               minutes_ago, assess, reseller=False):
    """
    Оценивает лот против ЖИВОГО рынка. Состояние — полноправный фактор:
    чистый аппарат поднимается, проблемный/подозрительно дешёвый — падает.

    stats   — common.market.MarketStats (живая выборка)
    buyout  — целевая выкупная цена (курируемая или median*BUYOUT_FACTOR)
    condition — common.condition.ConditionReport
    assess  — common.market.DealAssessment (margin, is_suspicious)
    """
    score = 0

    # 1) Запас ниже медианы рынка — ядро сигнала «ниже рынка»
    m = assess.margin
    if   m >= 0.20: score += 32
    elif m >= 0.14: score += 24
    elif m >= 0.10: score += 16
    elif m >= 0.06: score += 9

    # 2) Привязка к выкупу — «куплю не дороже выкупа = заработаю»
    if buyout and buyout > 0:
        if   price <= buyout * 0.92: score += 34
        elif price <= buyout:        score += 22
        elif price <= buyout * 1.08: score += 8
        elif price >  buyout * 1.20: score -= 15

    # 3) Ниже 20-го перцентиля живого рынка — реально дёшево среди ТЕКУЩИХ
    if price <= stats.p20: score += 12

    # 4) Состояние — критично для перекупа (ok:+12/+18, suspect:-25)
    score += condition.score_delta

    # 5) Доверие к рынку: чем больше живых сопоставимых, тем надёжнее вывод
    if   stats.n >= 12: score += 8
    elif stats.n >= 6:  score += 4

    # 6) Продавец / гео / свежесть
    if is_private:           score += 8
    if is_moscow:            score += 6
    if minutes_ago <= 60:    score += 8
    elif minutes_ago <= 180: score += 4

    # 7) Антифрод: слишком дёшево БЕЗ подтверждённой чистоты = подмена цены/скам
    if assess.is_suspicious and not condition.positives:
        score -= 50

    # 8) Перекупщик: торг не работает, частник предпочтительнее
    if reseller:
        score -= 10

    return max(0, min(score, 100))


# ─── Co-pilot: готовое первое сообщение продавцу ─────────────────────────────
# ─── Определение локации ─────────────────────────────────────────────────────
def is_moscow(location):
    loc = location.lower()
    return any(m in loc for m in MOSCOW_MARKERS)


def is_moscow_source(source_url):
    """Карточка пришла со страницы московской выдачи (moskva_i_mo или moskva) —
    так обход цен узнаётся надёжно, даже если Авито переписал адрес страницы."""
    try:
        path = urlsplit(source_url or '').path
    except ValueError:
        return False
    return path.startswith('/moskva_i_mo/') or path.startswith('/moskva/')


def listing_msk(url):
    """Регион объявления по его ссылке: 1 — Москва и область, 0 — другой город,
    None — ссылка не на объявление Авито (регион неизвестен).

    Ссылка объявления начинается с города (/moskva/…, /sankt-peterburg/…). Это
    надёжнее страницы выдачи: московский поиск подмешивает лоты с доставкой из
    регионов, и без этой проверки 40 % «московских» цен обхода были не московскими."""
    try:
        parts = urlsplit(url or '')
    except ValueError:
        return None
    if parts.hostname != 'avito.ru' and not (parts.hostname or '').endswith('.avito.ru'):
        return None
    segs = [x for x in parts.path.split('/') if x]
    if len(segs) < 3:                      # город / категория / слаг_id
        return None
    city = segs[0].lower()
    return 1 if (city in MOSCOW_REGION_CITY_SLUGS or city.startswith('moskovskaya_oblast')) else 0


# В всероссийской выдаче Авито дописывает город в конец заголовка: «… в Казани»
_TITLE_CITY_RE = re.compile(r'\sв\s([А-ЯЁ][А-Яа-яЁё-]*(?:\s[А-ЯЁа-яё][А-Яа-яЁё-]*)?)\s*$')


def title_city(title):
    """Город из хвоста заголовка карточки («… в Нижнем Новгороде» → «Нижнем Новгороде»).
    Пусто, если города в заголовке нет (тогда регион неизвестен)."""
    m = _TITLE_CITY_RE.search(title or '')
    return m.group(1) if m else ''


def _norm_raw_entry(e, now_ts=None):
    """Запись накопителя → [цена, unix_ts, москва(1/0/None)] или с 4-м полем —
    ссылкой на объявление (для дедупа повторных обходов).
    Легаси-формат (голое число) получает текущее время и неизвестный регион."""
    if isinstance(e, list) and len(e) >= 4 and e[3]:
        # Регион пересчитываем по ссылке: так чинятся и записи, накопленные до
        # проверки города (обход метил «Москвой» всё со страницы moskva_i_mo).
        url_msk = listing_msk(str(e[3]))
        return [int(e[0]), int(e[1]), e[2] if url_msk is None else url_msk, str(e[3])]
    if isinstance(e, list) and len(e) >= 3:
        return [int(e[0]), int(e[1]), e[2]]
    return [int(e[0] if isinstance(e, list) else e), int(now_ts or time.time()), None]


def extract_location(soup):
    """Извлекает город из страницы объявления."""
    for selector in [
        '[data-marker="item-address"]',
        '[class*="geo"]',
        '[class*="address"]',
        '[class*="location"]',
    ]:
        el = soup.select_one(selector)
        if el:
            return el.get_text(strip=True)
    return ""


class AvitoScannerV2:
    def __init__(self, playwright_instance):
        self.pw = playwright_instance
        self.browser = None
        self.context = None
        self.page = None
        # Разбор DeepSeek: None — настоящий вызов (ключ DEEPSEEK_API_KEY), в тестах — заглушка.
        self.ai_call = None
        self.crawl_keys = _load_crawl_keys()

        # База цен — фолбэк рыночной медианы и выкупа, когда живых сопоставимых мало.
        # Индексируем по live_key через тот же классификатор: надёжнее точной сверки
        # строки model_name (в базе и у классификатора она форматируется по-разному).
        self.prices: dict = {}
        self.prices_by_livekey: dict = {}
        self.prices_generated_at = None
        if PRICES_FILE.exists():
            with open(PRICES_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
                self.prices_generated_at = data.get('generated_at')
                for s in data.get('stats', []):
                    key = (
                        s['model_name'].lower(),
                        s.get('processor', 'Apple'),
                        int(s.get('ram', 0)),
                        int(s.get('ssd', 0)),
                    )
                    self.prices[key] = s
                    # GST-77: идентичность по правилу price_identity. Раньше имя шло
                    # первым, и строка «Mac Studio m1» с процессором M4 Max вставала
                    # на ключ M1: сканер брал цену M4 Max за рынок M1.
                    try:
                        ident = row_identity(s)
                        if ident is not None:
                            self.prices_by_livekey[ident] = s
                    except Exception:
                        pass
            logger.info(f"📊 База-фолбэк: {len(self.prices)} конфигов, "
                        f"{len(self.prices_by_livekey)} по live-ключу")
        else:
            logger.warning("⚠️ База цен не найдена — рынок только из живой выдачи")

        # История просмотренных
        self.seen = set()
        self.last_prices = {}
        if SEEN_FILE.exists():
            try:
                with open(SEEN_FILE, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    self.seen = set(clean_url(u) for u in data.get('seen_urls', []))
                    self.last_prices = data.get('last_prices', {})
                logger.info(f"👁 История: {len(self.seen)} объявлений")
            except Exception:
                pass

        # История цен
        self.price_history = {}
        if HISTORY_FILE.exists():
            try:
                with open(HISTORY_FILE, 'r', encoding='utf-8') as f:
                    self.price_history = json.load(f)
            except Exception:
                pass

        # Реестр объявлений (для охотника за залежавшимися)
        self.registry = {}
        if REGISTRY_FILE.exists():
            try:
                with open(REGISTRY_FILE, 'r', encoding='utf-8') as f:
                    self.registry = json.load(f)
                logger.info(f"🗃 Реестр объявлений: {len(self.registry)}")
            except Exception:
                pass

        # Кэш накопителя цен коллектора (живые компы для intake); грузится лениво
        self._raw_prices_cache = None
        # Подписки владельца (GST-73); заполняются в начале прогона run_intake
        self.subscriptions = {}

    def _start_browser(self):
        """Запускает Playwright-браузер."""
        self.browser = self.pw.chromium.launch(
            headless=True,
            args=['--no-sandbox', '--disable-setuid-sandbox',
                  '--disable-blink-features=AutomationControlled'],
        )
        # GST-74: переиспользуем куки прошлого прогона. Раньше контекст был
        # девственно чистым каждый раз, поэтому каждый прогон в сутки заново
        # платил за прогрев, даже если предыдущий закончился 30 минут назад.
        # Битый файл сессии не должен ронять прогон — просто стартуем чистыми.
        state = None
        if SESSION_FILE.exists():
            try:
                json.loads(SESSION_FILE.read_text(encoding='utf-8'))
                state = str(SESSION_FILE)
                logger.info("🍪 Сессия прошлого прогона найдена — пробуем без прогрева")
            except (OSError, ValueError):
                logger.warning("⚠️ Файл сессии битый — стартуем с чистого листа")
        self.context = self.browser.new_context(
            storage_state=state,
            viewport={'width': 1440, 'height': 900},
            user_agent=USER_AGENT,
            locale='ru-RU',
            timezone_id='Europe/Moscow',
            extra_http_headers={'Accept-Language': 'ru-RU,ru;q=0.9'},
        )
        self.context.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
            Object.defineProperty(navigator, 'plugins',   { get: () => [1, 2, 3] });
            window.chrome = { runtime: {} };
        """)
        self.page = self.context.new_page()

    def _warmup(self):
        """Прогрев: заходим на avito.ru, решаем капчу один раз."""
        logger.info("🌐 Прогрев: avito.ru...")
        ok = navigate_with_captcha(self.page, "https://www.avito.ru")
        if ok:
            logger.info("✅ Прогрев пройден")
            self._save_session()
        else:
            logger.warning("⚠️ Прогрев не удался, продолжаем...")
            # Протухшая сессия хуже отсутствия: с ней следующий прогон снова
            # упрётся в ту же стену. Выбрасываем, чтобы стартовать начисто.
            self._drop_session()
        self.page.wait_for_timeout(random.randint(2000, 4000))

    def _save_session(self):
        """Складывает куки после успешно пройденной капчи для следующего прогона."""
        try:
            SESSION_FILE.parent.mkdir(parents=True, exist_ok=True)
            self.context.storage_state(path=str(SESSION_FILE))
        except Exception as e:   # noqa: BLE001 — сессия это оптимизация, не цель
            logger.warning(f"сессия не сохранилась: {e}")

    def _drop_session(self):
        try:
            SESSION_FILE.unlink(missing_ok=True)
        except OSError:
            pass

    def _ensure_browser(self):
        """Поднимает браузер и прогревает сессию, если это ещё не сделано.

        Intake: прогрев avito.ru с IP датацентра — это платная капча. Раньше
        process_cards платил её на КАЖДОЙ пачке от расширения, хотя браузер нужен
        только кандидатам (описание для гейта состояния): ~200 капч в сутки при
        10–40 кандидатах. Теперь браузер поднимается при первой загрузке страницы.
        """
        if self.page is None:
            self._start_browser()
            self._warmup()

    def _load_page(self, url):
        """Загружает страницу через Playwright с обходом капчи. Возвращает HTML или None.

        GST-72: page.content() может упасть с "Unable to retrieve content because
        the page is navigating and changing the content" — та же гонка навигации,
        что роняла is_captcha_page (клиентский редирект ещё не устаканился сразу
        после navigate_with_captcha). Раньше это было необработанным исключением
        и убивало весь многочасовой прогон; один короткий ретрай почти всегда
        достаточен, иначе — None (вызывающий код уже трактует None как «стр. пустая»
        и сам решает, ретраить ли через _warmup()).
        """
        self._ensure_browser()
        ok = navigate_with_captcha(self.page, url)
        if not ok:
            return None
        try:
            return self.page.content()
        except Exception as e:
            logger.warning(f"⚠️ page.content() упал ({e}), жду и пробую ещё раз")
            self.page.wait_for_timeout(1500)
            try:
                return self.page.content()
            except Exception as e2:
                logger.warning(f"⚠️ page.content() снова упал: {e2}")
                return None

    def _close(self):
        if self.context:
            self.context.close()
        if self.browser:
            self.browser.close()

    def _fetch_item_soup(self, url):
        """Грузит карточку лота → (soup | None, удалось_ли_прочитать_описание).

        GST-73: одна повторная попытка, если страница не пришла или в ней нет
        блока описания (капча, недогруз, смена вёрстки Avito). Раньше такой
        промах молча превращался в «дефектов не найдено»; теперь мы пробуем
        ещё раз, а факт неудачи уезжает наверх отдельным флагом, а не пустой
        строкой, неотличимой от чистого описания.

        GST-74: повтор стал УСЛОВНЫМ. Загрузка страницы на Avito почти всегда
        означает платную капчу, поэтому безусловный второй заход удваивал
        расход на каждом разбираемом лоте. Повторяем, только если есть запас
        бюджета — иначе честно возвращаем «не прочитано»: карточка и так
        скажет об этом вслух, а деньги дороже одного описания.
        """
        soup = None
        for attempt in (1, 2):
            html = self._load_page(url)
            if html:
                soup = BeautifulSoup(html, 'lxml')
                if soup.find('div', attrs={'data-marker': 'item-description'}):
                    return soup, True
            if attempt == 1:
                if not CAPTCHA_BUDGET.allow():
                    logger.info("   ↻ повтор пропущен — бюджет капчи на исходе")
                    break
                logger.info(f"   ↻ описание не прочиталось — вторая попытка: {url[:60]}")
                time.sleep(random.uniform(2, 4))
        logger.warning(f"   ⚠️ описание так и не прочитано: {url[:60]}")
        return soup, False

    def deep_analyze(self, url):
        """Заходит в объявление, собирает детали (включая полное описание для анализа состояния)."""
        result = {
            "cycles": None,
            "is_urgent": False,
            "specs": {},
            "price_reduced": False,
            "is_private": False,
            "seller_reviews": None,
            "seller_type": "?",
            "location": "",
            "desc_text": "",   # полный текст описания продавца (для анализа состояния)
            "desc_ok": False,  # описание реально прочитано (а не «пусто из-за капчи»)
        }
        soup, desc_ok = self._fetch_item_soup(url)
        if soup is None:
            return result
        result["desc_ok"] = desc_ok

        try:
            # Описание
            desc_tag = soup.find('div', attrs={'data-marker': 'item-description'})
            desc_text = desc_tag.get_text(' ').lower() if desc_tag else ""
            result["desc_text"] = desc_text

            c_match = re.search(r'(\d+)\s*(?:цикл|cycle|ц\.|cyc)', desc_text)
            if c_match:
                result["cycles"] = int(c_match.group(1))

            result["is_urgent"] = any(w in desc_text for w in URGENT_KEYWORDS)

            # Снижение цены
            page_text = soup.get_text().lower()
            result["price_reduced"] = any(x in page_text for x in [
                'снижена', 'цена снижена', 'снижал цену', 'понизил цену',
            ])

            # Характеристики
            specs = {}
            params_items = []
            for sel in [
                'li[class*="params-paramsList__item"]',
                '[data-marker="item-view/item-params"] li',
                'ul[class*="params"] li',
                'li[class*="param"]',
            ]:
                params_items = soup.select(sel)
                if params_items:
                    break

            for li in params_items:
                text = li.get_text(separator='|||').strip()
                if '|||' in text:
                    parts = [p.strip() for p in text.split('|||') if p.strip()]
                    if len(parts) >= 2:
                        specs[parts[0].lower()] = parts[-1]

            if specs:
                for key_ru, field in [
                    ('оперативная память, гб', 'ram'),
                    ('объем накопителей, гб', 'ssd'),
                    ('модель', 'model'),
                    ('диагональ, дюйм', 'diagonal'),
                ]:
                    raw = specs.get(key_ru, '')
                    if raw:
                        if field in ('ram', 'ssd'):
                            try: result["specs"][field] = int(float(raw))
                            except ValueError: pass
                        elif field == 'diagonal':
                            try: result["specs"][field] = float(raw)
                            except ValueError: pass
                        else:
                            result["specs"][field] = raw

            # Продавец
            seller_block = (
                soup.find('div', attrs={'data-marker': 'seller-info'}) or
                soup.find('div', attrs={'data-marker': 'contacts'}) or
                soup.find('[class*="seller-info"]')
            )
            if seller_block:
                seller_text = seller_block.get_text().lower()
                if any(x in seller_text for x in ['частное лицо', 'частный']):
                    result["is_private"] = True
                    result["seller_type"] = "Частное лицо"
                elif any(x in seller_text for x in ['магазин', 'компания']):
                    result["seller_type"] = "Магазин"

                rev_match = re.search(r'(\d+)\s*отзыв', seller_text)
                if rev_match:
                    result["seller_reviews"] = int(rev_match.group(1))

            # Локация
            result["location"] = extract_location(soup)

        except Exception as e:
            logger.error(f"   Ошибка deep_analyze: {e}")

        return result

    def match_to_db(self, config):
        """Ищет конфигурацию в базе цен (для фолбэка выкупной цены)."""
        key = config_to_db_key(config)
        if not key:
            return None
        return self.prices.get(key)

    def _skip_repeat(self, url, price):
        # Старые seen без цены получают базовую отметку без повторной рассылки.
        key = listing_id(url)
        previous = self.last_prices.pop(key, None)
        self.last_prices[key] = price
        if previous is None:
            return url in self.seen
        return price >= previous

    def _save_seen(self):
        try:
            SEEN_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = SEEN_FILE.with_suffix(f'.{os.getpid()}.tmp')
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump({
                    "updated_at": datetime.now().isoformat(),
                    "seen_urls": list(self.seen)[-5000:],
                    "last_prices": dict(list(self.last_prices.items())[-20000:]),
                }, f)
            os.replace(tmp, SEEN_FILE)
        except Exception as e:
            logger.warning(f"⚠️ Не удалось сохранить seen: {e}")

    # ─── Telegram уведомления ─────────────────────────────────────────────────

    def notify(self, c):
        """Единое уведомление о лоте ниже ЖИВОГО рынка.

        Показывает живую медиану/P20 и число сопоставимых лотов (а не низ
        замороженного снимка), плюс резюме состояния из описания.
        """
        if not TELEGRAM_URL:
            return

        kind = c['kind']
        headers = {
            'fire':     "🔥 <b>НИЖЕ РЫНКА</b>",
            'delivery': "📦 <b>НИЖЕ РЫНКА | ДОСТАВКА</b>",
        }
        header = headers.get(kind, "🔥 <b>НИЖЕ РЫНКА</b>")
        # Тег источника: лот пришёл от домашнего браузера-коллектора (Chrome) или от VPS-сканера
        src_tag = "\n🌐 <i>из браузера (Chrome-коллектор)</i>" if c.get('source_kind') == 'browser' else ""

        price  = c['price']
        median = c['median']
        p20    = c['p20']
        n      = c['n_comps']
        buyout = c['buyout']
        cond   = c['condition']
        diag   = f" {c['diagonal']}\"" if c.get('diagonal') else ""
        disc   = round((1 - price / median) * 100) if median else 0

        seller = c.get('seller_type') or "?"
        if c.get('seller_reviews') is not None:
            seller = f"{seller}, {c['seller_reviews']} отз."
        if c.get('reseller'):
            seller += " ⚠️ перекуп — торг вряд ли"

        urgent = " 🚨 торг/срочно" if c.get('urgent') else ""

        if c.get('quick_sale'):
            # Правило заработка: сколько получим на быстрой продаже и потолок торга
            money = (
                f"💰 Цена: <b>{price:,} ₽</b>\n"
                f"📈 Быстрая продажа: ~{c['quick_sale']:,} ₽ ({c['quick_label']} • {c['quick_n']} лотов)\n"
                f"💵 Заработок: <b>~{c['profit']:,} ₽</b> ({c['profit']/price:.1%} к закупке)\n"
                f"🤝 Покупать не дороже: <b>{buyout:,} ₽</b>\n"
                f"📊 Медиана рынка: {median:,} ₽\n"
            )
        else:   # карточки без расчёта заработка (дайджест, старые записи)
            money = (
                f"💰 Цена: <b>{price:,} ₽</b> <b>(−{disc}% к медиане)</b>\n"
                f"📊 Рынок сейчас: медиана {median:,} ₽ • P20 {p20:,} ₽ (по {n} лотам)\n"
                f"🤝 Выкуп-цель: <b>{buyout:,} ₽</b>\n"
            )

        text = (
            f"{header} [{c['score']}/100]{urgent}{src_tag}\n\n"
            f"💻 {c['title']}\n"
            f"⚙️ <b>{c['ram']}GB / {c['ssd']}GB{diag}</b>\n"
            + money +
            f"🩺 Состояние: {cond.summary()}\n"
        )
        if c.get('fake'):
            text += "⚠️ Возможен фейк: " + "; ".join(c['fake']) + "\n"
        if kind == 'delivery' and c.get('location'):
            text += f"📍 {c['location']} (доставка)\n"
        elif c.get('location'):
            text += f"📍 {c['location']}\n"
        text += f"👤 {seller}\n"
        text += f"⏱ {c['age_str']}\n"
        text += f"🔗 <a href='{c['url']}'>Открыть на Avito</a>"
        text = text.replace(',', ' ')
        # Блок DeepSeek — после замены запятых: в нём живой текст модели
        if c.get('ai'):
            text += "\n\n" + format_block(c['ai'])

        self._send_telegram(text, f"[{c['score']}] {c['title'][:40]}")

    def _send_telegram(self, text, log_msg):
        """Отправка с проверкой ответа Telegram и повторами (сеть/троттлинг)."""
        for attempt in range(1, 4):
            try:
                r = std_requests.post(
                    TELEGRAM_URL,
                    json={"text": text, "parse_mode": "HTML"},
                    timeout=15,
                )
                ok = True
                try:
                    ok = r.json().get("ok", True)
                except Exception:
                    ok = getattr(r, "ok", True)
                if ok:
                    logger.info(f"✅ {log_msg}")
                    return True
                logger.warning(f"⚠️ Telegram отклонил (попытка {attempt}): {str(r.text)[:160]}")
            except Exception as e:
                logger.warning(f"⚠️ Telegram сбой отправки (попытка {attempt}): {e}")
            time.sleep(2 * attempt)
        logger.error(f"❌ Telegram НЕ доставлено: {log_msg}")
        return False

    def _save_digest(self, items):
        """Копит лоты средней привлекательности (40..74) для вечернего дайджеста."""
        try:
            existing = []
            if DIGEST_FILE.exists():
                with open(DIGEST_FILE, encoding="utf-8") as f:
                    existing = json.load(f) or []
            incoming = {listing_id(c["url"]) for c in items}
            existing = [x for x in existing if listing_id(x["url"]) not in incoming]
            for c in items:
                existing.append({
                    "score": c["score"], "title": c["title"], "price": c["price"],
                    "median": c["median"], "p20": c["p20"], "buyout": c["buyout"],
                    "margin": round(c.get("margin", 0), 3),
                    "condition": c["condition"].summary() + (
                        " • ⚠️ мало свежих аналогов Москвы" if c.get("low_conf") else ""),
                    "url": c["url"], "location": c.get("location", ""),
                    "ts": datetime.now().isoformat(timespec="seconds"),
                })
            DIGEST_FILE.parent.mkdir(parents=True, exist_ok=True)
            with open(DIGEST_FILE, "w", encoding="utf-8") as f:
                json.dump(existing[-200:], f, ensure_ascii=False)
            logger.info(f"🗂 В дайджест добавлено: {len(items)}")
        except Exception as e:
            logger.error(f"❌ Не удалось сохранить дайджест: {e}")

    def _enqueue_lead(self, c, motivation=None, lead_id=None, label=None):
        """Кладёт лот в очередь бота переговоров с оценкой мотивации продавца.
        target — стартовый якорь, walk_away — потолок (выкуп-цель).
        motivation — готовый MotivationReport; lead_id/label — переопределение
        (для повторного показа из вотчлиста)."""
        try:
            url = c['url']
            lid = lead_id or hashlib.sha1(url.encode('utf-8')).hexdigest()[:10]

            walk_away = int(c['buyout']) if c.get('buyout') else int(c['median'] * BUYOUT_FACTOR)
            anchor_base = min(int(c['price']), walk_away)
            target = max(1, int(anchor_base * 0.95))

            if motivation is not None:
                mot = motivation
            else:
                days_listed = int(c['minutes_ago'] / 1440) if c.get('minutes_ago') else None
                urgent_words = ["срочно/торг"] if c.get('urgent') else []
                mot = motivation_score(
                    days_listed=days_listed,
                    price_reduced=bool(c.get('urgent')),
                    urgent_words=urgent_words,
                    asking=c['price'], median=c['median'],
                )

            lead = {
                "id": lid,
                "title": c['title'],
                "asking": int(c['price']),
                "target": target,
                "walk_away": walk_away,
                "location": c.get('location', ''),
                "url": url,
                "source": c.get('source_kind', 'deal'),
                "motivation_score": mot.score,
                "motivation_label": label or mot.label,
                "motivation_signals": mot.signals,
                "history": [],
                "ts": datetime.now().isoformat(timespec="seconds"),
            }

            queue = []
            if QUEUE_FILE.exists():
                try:
                    with open(QUEUE_FILE, encoding="utf-8") as f:
                        queue = json.load(f) or []
                except Exception:
                    queue = []
            if any(x.get("id") == lid for x in queue):
                return
            queue.append(lead)
            QUEUE_FILE.parent.mkdir(parents=True, exist_ok=True)
            with open(QUEUE_FILE, "w", encoding="utf-8") as f:
                json.dump(queue[-100:], f, ensure_ascii=False, indent=2)
            logger.info(f"🧲 В очередь торга: {c['title'][:40]} (мотивация {mot.score})")
        except Exception as e:
            logger.error(f"❌ Не удалось добавить лид в очередь: {e}")

    # ─── Реестр объявлений (охотник за залежавшимися) ─────────────────────────

    def _registry_touch(self, L):
        """Обновляет реестр: первая дата, история цены, сколько раз видели."""
        url, price = L['url'], L['price']
        now_iso = datetime.now().isoformat(timespec='seconds')
        disp_days = int(L.get('minutes_ago', 0) // 1440)
        e = self.registry.get(url)
        if not e:
            self.registry[url] = {
                'first_seen': now_iso, 'last_seen': now_iso,
                'first_price': price, 'last_price': price, 'min_price': price,
                'times_seen': 1, 'title': L['title'], 'max_age_days': disp_days,
            }
        else:
            e['last_seen'] = now_iso
            e['last_price'] = price
            e['min_price'] = min(int(e.get('min_price', price)), price)
            e['times_seen'] = int(e.get('times_seen', 1)) + 1
            e['max_age_days'] = max(int(e.get('max_age_days', 0)), disp_days)
            e['title'] = L['title']

    def _save_registry(self):
        try:
            items = sorted(self.registry.items(),
                           key=lambda kv: kv[1].get('last_seen', ''), reverse=True)[:REGISTRY_MAX]
            self.registry = dict(items)
            REGISTRY_FILE.parent.mkdir(parents=True, exist_ok=True)
            with open(REGISTRY_FILE, 'w', encoding='utf-8') as f:
                json.dump(self.registry, f, ensure_ascii=False)
        except Exception as e:
            logger.warning(f"⚠️ Реестр не сохранён: {e}")

    @staticmethod
    def _entry_days(e, now):
        d = int(e.get('max_age_days', 0))
        try:
            d = max(d, (now - datetime.fromisoformat(e['first_seen'])).days)
        except Exception:
            pass
        return d

    @staticmethod
    def _entry_drop(e):
        fp = int(e.get('first_price', 0) or 0)
        lp = int(e.get('last_price', fp) or fp)
        return max(0.0, (fp - lp) / fp) if fp > 0 else 0.0

    def run_stale_sweep(self):
        """Проход «охотника»: залежавшихся/снизивших цену продавцов → в очередь торга."""
        self._start_browser()
        self._warmup()
        now = datetime.now()
        logger.info(f"🕰 Охота за залежавшимися (>= {STALE_LISTING_DAYS} дн или снижение цены)...")

        # 1) Обход выдачи (глубже обычного) — обновляем реестр, ловим возраст из выдачи
        seen_now = {}
        for scan_info in self._get_scan_urls():
            label, base_url = scan_info['label'], scan_info['url']
            for page_num in range(1, STALE_SCAN_PAGES + 1):
                time.sleep(random.uniform(2, 5))
                page_html = self._load_page(self._page_url(base_url, page_num))
                page_listings, n_items = self._collect_listings(page_html) if page_html else ([], 0)
                if page_num == 1 and n_items == 0:
                    self._warmup()
                    time.sleep(random.uniform(2, 4))
                    page_html = self._load_page(self._page_url(base_url, page_num))
                    page_listings, n_items = self._collect_listings(page_html) if page_html else ([], 0)
                for L in page_listings:
                    if self._passes_prefilter(L) is not None:
                        self._registry_touch(L)
                        seen_now[L['url']] = L
                logger.info(f"   🕰 {label} стр.{page_num}: {n_items}")
                if n_items < 10:
                    break

        # 2) Кандидаты: возраст или снижение цены (в seen_now — приоритет, точно живые)
        cands = []
        for url, e in self.registry.items():
            days = self._entry_days(e, now)
            drop = self._entry_drop(e)
            if days >= STALE_LISTING_DAYS or drop >= STALE_MIN_DROP:
                cands.append((url, e, days, drop, url in seen_now))
        cands.sort(key=lambda x: (x[4], x[2] + x[3] * 50), reverse=True)

        existing = set()
        if QUEUE_FILE.exists():
            try:
                existing = {x.get('id') for x in (json.load(open(QUEUE_FILE, encoding='utf-8')) or [])}
            except Exception:
                pass

        enqueued = 0
        for url, e, days, drop, is_live in cands:
            if enqueued >= STALE_MAX_LEADS:
                break
            lid = hashlib.sha1(url.encode('utf-8')).hexdigest()[:10]
            if lid in existing:
                continue
            L = seen_now.get(url)
            time.sleep(random.uniform(1.5, 3.5))
            analysis = self.deep_analyze(url)
            # лот снят/недоступен → пустой разбор, пропускаем
            if not (analysis.get('desc_text') or analysis.get('specs') or analysis.get('location') or L):
                continue
            title = L['title'] if L else e.get('title', '')
            cfg = classify(title, analysis.get('specs'))
            if not cfg.is_valid:
                continue
            if cfg.family in EXCLUDE_INTEL_FAMILIES and cfg.chip_gen == 'Intel':
                continue
            min_year = MIN_YEARS.get(cfg.family, 2020)
            if cfg.year and cfg.year < min_year:
                continue
            cond = analyze_condition(' '.join([title, analysis.get('desc_text', '')]),
                                     desc_available=bool(analysis.get('desc_ok')
                                                         or analysis.get('desc_text')),
                                     battery_hard=BATTERY_HARD, battery_soft=BATTERY_SOFT,
                                     cycles_hard=CYCLES_HARD, cycles_soft=CYCLES_SOFT)
            if cond.is_reject:
                continue
            if is_reseller(analysis.get('seller_reviews'), analysis.get('seller_type')):
                continue   # перекуп — торг бесполезен
            market, _ = self._market_for(cfg, [])
            if not market:
                continue
            asking = int(e.get('last_price') or (L['price'] if L else 0))
            loc = analysis.get('location', '')
            if loc and not is_moscow(loc) and asking > DELIVERY_MAX_PRICE:
                continue   # регион дороже лимита Авито Доставки — не выкупить
            stat_db = self._db_stat(cfg)
            buyout = (int(stat_db['buyout_price']) if stat_db and stat_db.get('buyout_price')
                      else int(market.median * BUYOUT_FACTOR))
            # нужна комната для торга вниз и не абсурдно переоценено
            if asking <= 0 or asking <= buyout or asking > market.median * 1.20:
                continue
            mot = motivation_score(days_listed=days, price_reduced=drop >= 0.03,
                                   num_reductions=(1 if drop > 0 else 0),
                                   reposted=int(e.get('times_seen', 1)) >= 5,
                                   asking=asking, median=market.median)
            self._enqueue_lead({
                'url': url, 'title': title, 'price': asking,
                'median': market.median, 'buyout': buyout,
                'location': analysis.get('location', ''), 'source_kind': 'stale',
            }, motivation=mot)
            existing.add(lid)
            enqueued += 1
            logger.info(f"   🧲 Залежавшийся: {title[:40]} | {asking}₽ | "
                        f"{days}дн drop {drop*100:.0f}% | мот {mot.score}")

        self._save_registry()
        self._close()
        if TELEGRAM_URL and enqueued:
            self._send_telegram(
                f"🕰 <b>Залежавшиеся продавцы</b>: {enqueued} новых лидов на торг.\n"
                f"Открой бота — лоты с кнопкой «▶️ Веду торг».",
                f"🕰 stale leads: {enqueued}")
        logger.info(f"🏁 Охота завершена. Новых лидов: {enqueued}")

    # ─── Сбор объявлений со страницы выдачи ───────────────────────────────────

    def _collect_listings(self, html_content):
        """Парсит карточки на странице выдачи в список словарей."""
        soup = BeautifulSoup(html_content, 'lxml')
        items = soup.select('[data-marker="item"]')
        out = []
        for item in items:
            try:
                link_tag = item.select_one('[data-marker="item-title"]')
                if not link_tag or not link_tag.get('href'):
                    continue
                raw_url = urljoin("https://www.avito.ru", link_tag['href'])
                url_clean = clean_url(raw_url)
                raw_title = link_tag.get('title', '') or link_tag.get_text(strip=True)

                price_tag = item.select_one('[itemprop="price"]')
                if not price_tag or not price_tag.get('content'):
                    continue
                try:
                    price = int(price_tag['content'])
                except (ValueError, TypeError):
                    continue

                snippet_tag = item.select_one('[data-marker="item-description"]')
                snippet = snippet_tag.get_text(' ').lower() if snippet_tag else ""
                age_str, minutes_ago = parse_item_age(item)

                out.append({
                    'raw_url': raw_url,
                    'url': url_clean,
                    'title': raw_title,
                    'snippet': snippet,
                    'price': price,
                    'age_str': age_str,
                    'minutes_ago': minutes_ago,
                    'item_text': item.get_text(' ').lower(),
                })
            except Exception:
                continue
        return out, len(items)

    # ─── Основной цикл ───────────────────────────────────────────────────────

    def _get_scan_urls(self):
        """Возвращает список URL для сканирования."""
        if SCAN_URL:
            return [{"label": "SCAN_URL", "url": SCAN_URL}]
        return [
            {"label": fam['label'], "url": fam['url']}
            for fam in SCAN_FAMILIES.values()
        ]

    def _page_url(self, base_url, page_num):
        if page_num <= 1:
            return base_url
        sep = '&' if '?' in base_url else '?'
        return f"{base_url}{sep}p={page_num}"

    def _listing_status(self, url):
        """Открывает объявление: возвращает (status, price).
        status: 'active' (цена считана) / 'removed' (снято/продано — явный маркер) /
        'unknown' (страница не загрузилась или цену не распарсили). 'unknown' НЕ значит
        «снято» — лот остаётся в наблюдении, чтобы временный сбой не выкинул трекинг."""
        html_content = self._load_page(url)
        if not html_content:
            return 'unknown', None
        try:
            soup = BeautifulSoup(html_content, 'lxml')
            low = soup.get_text(' ').lower()
            # Только однозначные статус-фразы закрытого объявления. НЕ слово 'продано'
            # отдельно — оно встречается в описаниях и блоке «похожие» (ложные
            # срабатывания → лот молча выпадал бы из вотчлиста).
            if any(x in low for x in ['снято с публикации', 'объявление снято',
                                      'снято с продажи', 'больше не доступно']):
                return 'removed', None
            price = None
            tag = soup.select_one('[itemprop="price"]')
            if tag and tag.get('content'):
                try:
                    price = int(tag['content'])
                except (ValueError, TypeError):
                    price = None
            if price is None:                       # фолбэк на видимую цену
                t2 = soup.select_one('[data-marker="item-price"]')
                if t2:
                    digits = re.sub(r'[^0-9]', '', t2.get_text())
                    price = int(digits) if digits else None
            if price is not None:
                return 'active', price
            return 'unknown', None                  # жив, но цену не достали — не выкидываем
        except Exception:
            return 'unknown', None

    def _enqueue_watch_relead(self, e, current_price, reason):
        """Кладёт отслеживаемый лот обратно в очередь бота как 🔔-напоминание."""
        url = e['url']
        tag = 'снижение' if reason == 'drop' else '2 недели'
        lid = hashlib.sha1(f"{url}|{reason}|{current_price}".encode()).hexdigest()[:10]
        if reason == 'drop':
            label = f"🔔 цена снизилась {e.get('last_alert_price', e.get('watch_price'))}→{current_price} ₽"
        else:
            label = "🔔 висит 2 недели — продавец дозрел"
        c = {
            'url': url, 'title': e.get('title', '?'), 'price': int(current_price),
            'median': 0, 'buyout': int(e.get('walk_away') or int(current_price * 0.85)),
            'location': e.get('location', ''), 'source_kind': 'watch',
        }
        mot = MotivationReport(score=80, signals=[tag], is_stale=(reason == '2wk'))
        # id переопределяем уникальным (повторный показ того же url), label — кастомный
        self._enqueue_lead({**c}, motivation=mot, lead_id=lid, label=label)

    def run_watch_check(self):
        """Проверяет отслеживаемые («⭐ Слежу») лоты: снижение цены или 2 недели →
        снова кладёт в очередь бота. Снятые/проданные — убирает из вотчлиста."""
        wl = {}
        if WATCHLIST_FILE.exists():
            try:
                wl = json.load(open(WATCHLIST_FILE, encoding='utf-8')) or {}
            except Exception:
                wl = {}
        if not wl:
            logger.info("⭐ Вотчлист пуст")
            return

        self._start_browser()
        self._warmup()
        now = datetime.now()
        changed, refired, dropped = False, 0, 0
        dropped_urls = set()   # снятые/проданные — для слияния в конце

        for url, e in list(wl.items()):
            try:
                time.sleep(random.uniform(1.5, 3.5))
                status, price = self._listing_status(url)
                if status == 'removed':
                    dropped_urls.add(url); del wl[url]; dropped += 1; changed = True
                    continue
                if status != 'active':
                    continue   # 'unknown' — оставляем в наблюдении, проверим позже
                for reason in watch_triggers(e, price, now):
                    self._enqueue_watch_relead(e, price, reason)
                    refired += 1
                    if reason == 'drop':
                        e['last_alert_price'] = int(price); changed = True
                    if reason == '2wk':
                        e['alerted_2wk'] = True; changed = True
            except Exception as ex:
                logger.error(f"watch {url[:40]}: {ex}")

        if changed:
            # Сливаемся с актуальным состоянием на диске, а не перезаписываем снимок
            # (бот мог добавить/удалить лоты за время прогона). См. merge_watchlist.
            disk = {}
            if WATCHLIST_FILE.exists():
                try:
                    disk = json.load(open(WATCHLIST_FILE, encoding='utf-8')) or {}
                except Exception:
                    disk = dict(wl)
            final = merge_watchlist(wl, dropped_urls, disk)
            try:
                WATCHLIST_FILE.write_text(json.dumps(final, ensure_ascii=False, indent=2), encoding='utf-8')
                wl = final
            except Exception as ex:
                logger.warning(f"watchlist save: {ex}")
        self._close()
        logger.info(f"⭐ Вотчлист: {len(wl)} в наблюдении, повторно показано {refired}, снято {dropped}")

    def _check_prices_freshness(self):
        """Дохлый-выключатель: если база цен застряла — предупреждаем в Telegram.
        Кулдаун защищает от спама (сканер запускается каждые 15 мин)."""
        if not TELEGRAM_URL:
            return
        now = datetime.now()

        parsed = parse_generated_at(self.prices_generated_at) if PRICES_FILE.exists() else None
        if PRICES_FILE.exists() and parsed is None:
            return  # формат generated_at не распознан — не паникуем зря

        age_hours = None if parsed is None else max(0.0, (now - parsed).total_seconds() / 3600)

        # Свежо — выходим
        if age_hours is not None and age_hours < STALE_PRICES_HOURS:
            return

        # Кулдаун
        last_alert = None
        if HEALTH_FILE.exists():
            try:
                with open(HEALTH_FILE, encoding='utf-8') as f:
                    last_alert = json.load(f).get('last_stale_alert')
            except Exception:
                pass

        age_for_check = age_hours if age_hours is not None else float('inf')
        if not should_alert_stale(age_for_check, last_alert, now,
                                  STALE_PRICES_HOURS, STALE_ALERT_COOLDOWN_HOURS):
            return

        if age_hours is None:
            body = "база цен не найдена — парсер ни разу не создал файл"
            age_label = "∞"
        else:
            body = (f"база цен не обновлялась <b>{int(age_hours)} ч</b> "
                    f"(с {self.prices_generated_at} UTC)")
            age_label = f"{int(age_hours)}ч"

        text = (
            "⚠️ <b>Парсер цен встал</b>\n"
            f"{body}.\n"
            "Проверь GitHub Actions → «Avito Price Parser v2» (логи запусков, секреты, лимит минут).\n"
            "ℹ️ Детектор «ниже рынка» работает (живой рынок), но выкуп-цель считается "
            "от живой медианы вместо курируемой."
        )
        self._send_telegram(text, f"⚠️ parser stale {age_label}")

        try:
            HEALTH_FILE.parent.mkdir(parents=True, exist_ok=True)
            with open(HEALTH_FILE, 'w', encoding='utf-8') as f:
                json.dump({"last_stale_alert": now.isoformat(timespec='seconds')}, f)
        except Exception as e:
            logger.warning(f"⚠️ Не удалось записать parser-health: {e}")

    def _passes_prefilter(self, listing):
        """Дешёвый фильтр: цена в диапазоне, не мусор, валидный конфиг, год ок.
        Возвращает config или None."""
        full_preview = (listing['title'] + ' ' + listing['snippet']).lower()
        preview = defect_text(full_preview)
        if any(w in preview for w in JUNK_KEYWORDS) or analyze_condition(preview).is_reject:
            return None
        # Новые/запечатанные — не б/у: искажают медиану рынка → вон из базы и кандидатов
        if any(w in full_preview for w in NEW_SEALED_KEYWORDS):
            return None
        if not (MIN_PRICE <= listing['price'] <= MAX_PRICE):
            return None
        cfg = classify(listing['title'])
        if not cfg.is_valid:
            return None
        # Перекуп: MacBook на Intel не берём (только Apple Silicon)
        if cfg.family in EXCLUDE_INTEL_FAMILIES and cfg.chip_gen == 'Intel':
            return None
        min_year = MIN_YEARS.get(cfg.family, 2020)
        if cfg.year and cfg.year < min_year:
            return None
        return cfg

    def _db_stat(self, cfg):
        """Запись базы по live_key (надёжный матч), иначе по точной строке (фолбэк)."""
        return self.prices_by_livekey.get(live_key(cfg)) or self.match_to_db(cfg)

    def _raw_comps(self, cfg, days=None, exclude=''):
        """Живые компы из накопителя коллектора (intake-raw-prices.json) — цены,
        собранные домашним браузером без троттлинга. Используются в intake, где
        страниц выдачи нет: закрывают конфиги без базы (новые M5) и протухшую базу."""
        if self._raw_prices_cache is None:
            try:
                data = json.loads(RAW_PRICES_FILE.read_text(encoding='utf-8')) if RAW_PRICES_FILE.exists() else {}
                self._raw_prices_cache = data if isinstance(data, dict) else {}
            except Exception:
                self._raw_prices_cache = {}
        entries = self._raw_prices_cache.get(str(live_key(cfg)))
        if not isinstance(entries, list):
            return []
        if days is None:
            return [int(e[0]) if isinstance(e, list) else int(e) for e in entries]
        now = time.time()
        prices = {}
        for i, entry in enumerate(entries):
            if not isinstance(entry, list) or len(entry) < 3:
                continue
            row = _norm_raw_entry(entry)
            if row[2] != 1 or not now - days * 86400 <= row[1] <= now:
                continue
            key = listing_id(row[3]) if len(row) > 3 else i
            if exclude and key == listing_id(exclude):
                continue
            if key not in prices or row[1] >= prices[key][1]:
                prices[key] = row
        return [r[0] for r in prices.values()]

    def _quick_sale(self, cfg, market, exclude=''):
        fresh = robust_stats(self._raw_comps(cfg, days=QUICK_SALE_DAYS, exclude=exclude))
        if fresh and fresh.n >= MIN_COMPS:
            return fresh.p10, fresh.n, f"Москва и МО, P10 за {QUICK_SALE_DAYS} дн."
        if market:
            return market.p10, market.n, "нижний край выбранного рынка"
        return None, 0, ''

    def _market_for(self, cfg, comps):
        """Слабая или старая база годится только для дайджеста."""
        db = self._db_stat(cfg)
        live = robust_stats(comps)
        if db and db.get('median_price'):
            n = int(db.get('samples_count') or 0)
            manual = db.get('manual_override')
            region_ok = not db.get('collector_synced') or db.get('market_region') == 'msk'
            trusted = manual or (region_ok and n >= MIN_COMPS and
                                 not db_entry_is_stale(db.get('updated_at')))
            if trusted or not live or live.n < MIN_COMPS:
                med = int(db['median_price'])
                lo = int(db.get('min_price') or med * 0.85)
                hi = int(db.get('max_price') or med * 1.15)
                return MarketStats(n=n, median=med, p20=int(lo + (med - lo) * 0.4),
                                   p10=lo, low=lo, high=hi), 'db' if trusted else 'db-weak'
        if live and live.n >= MIN_COMPS:
            return live, 'live'
        if live and live.n >= 3:
            return live, 'live-thin'
        return None, None

    def _check_captcha_balance(self):
        """GST-74: предупреждаем о кончающемся балансе ДО скана.

        Раньше баланс попадал только в суточную сводку здоровья — счёт ушёл
        в минус, сканер перестал проходить капчу и двое суток молчал, а узнать
        об этом можно было только заглянув в статистику руками. Прогон НЕ
        останавливаем: пусть работает, пока Avito пускает.
        """
        bal = _rucaptcha_balance()
        if bal is None:
            return
        try:
            state = json.loads(CAPTCHA_STATE_FILE.read_text(encoding='utf-8'))
            if not isinstance(state, dict):
                state = {}
        except (OSError, ValueError):
            state = {}
        text, patch = low_balance_alert(bal, state, time.time())
        logger.info(f"💳 Баланс капчи: {bal:.2f} ₽")
        if text:
            self._send_telegram(text, f"баланс капчи {bal:.2f}")
        if patch:
            state.update(patch)
            try:
                CAPTCHA_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
                CAPTCHA_STATE_FILE.write_text(json.dumps(state, ensure_ascii=False),
                                              encoding='utf-8')
            except OSError:
                pass

    def run(self):
        # Дохлый-выключатель: проверяем свежесть базы цен ДО скана
        # (не требует браузера; алерт уйдёт, даже если потом скан упадёт)
        self._check_prices_freshness()

        # Резерв: пока домашний коллектор жив, серверный скан не запускаем —
        # он бы платил капчей за ту же работу. Проверка идёт ДО браузера и
        # до обращения к rucaptcha, чтобы холостой прогон не стоил ничего.
        try:
            rx = json.loads(INTAKE_STATS_FILE.read_text(encoding='utf-8'))
            last_at = rx.get('last_at') if isinstance(rx, dict) else None
        except (OSError, ValueError):
            last_at = None
        need_scan, why = should_run_scan(last_at, time.time())
        if not need_scan:
            logger.info(f"😴 {why}")
            return
        logger.info(f"🚨 {why}")

        self._check_captcha_balance()
        self._start_browser()
        self._warmup()

        scan_urls = self._get_scan_urls()
        logger.info(f"🎬 Запуск сканера v2 ({len(scan_urls)} семейств, "
                    f"{SCAN_PAGES_PER_FAMILY} стр/семейство, живой рынок)...")

        total_notifications = 0

        for scan_info in scan_urls:
            label = scan_info['label']
            base_url = scan_info['url']
            logger.info(f"\n{'─'*40}")
            logger.info(f"🔍 {label}: {base_url[:60]}...")

            # ── 1) Грузим N страниц выдачи, собираем все объявления ──────────
            listings = []
            for page_num in range(1, SCAN_PAGES_PER_FAMILY + 1):
                time.sleep(random.uniform(2, 5))
                page_html = self._load_page(self._page_url(base_url, page_num))
                page_listings, n_items = self._collect_listings(page_html) if page_html else ([], 0)

                # Пустая 1-я страница = мягкий бан Авито (троттлинг) → пере-прогрев
                # (заново решаем капчу, сбрасываем сессию) и одна повторная попытка.
                if page_num == 1 and n_items == 0:
                    logger.warning(f"   ⚠️ {label}: 0 объявл. — похоже на троттлинг, пере-прогрев и повтор")
                    self._warmup()
                    time.sleep(random.uniform(2, 4))
                    page_html = self._load_page(self._page_url(base_url, page_num))
                    page_listings, n_items = self._collect_listings(page_html) if page_html else ([], 0)

                if n_items == 0 and not page_listings:
                    logger.error(f"❌ {label}: стр. {page_num} пуста даже после повтора")
                    break
                listings.extend(page_listings)
                logger.info(f"   📄 стр.{page_num}: {n_items} объявл.")
                if n_items < 10:
                    break

            if not listings:
                continue

            # ── 2) Строим ЖИВОЙ рынок: цены сопоставимых лотов прямо сейчас ──
            buckets = {}              # live_key -> [prices]
            cfg_cache = {}            # url -> config
            for L in listings:
                cfg = self._passes_prefilter(L)
                cfg_cache[L['url']] = cfg
                if cfg is not None:
                    if listing_msk(L['url']) == 1:
                        buckets.setdefault(live_key(cfg), []).append(L['price'])
                    self._registry_touch(L)   # копим историю для охотника за залежавшимися
            logger.info(f"   📊 {label}: {len(listings)} лотов → {len(buckets)} живых конфигов")

            # ── 3) Детектим сделки против живого рынка ──────────────────────
            candidates = []
            for L in listings:
                try:
                    url_clean = L['url']
                    if self._skip_repeat(url_clean, L['price']):
                        continue

                    cfg = cfg_cache.get(url_clean)
                    if cfg is None:
                        # не прошёл префильтр (мусор / не та цена / невалидный конфиг)
                        self.seen.add(url_clean)
                        continue

                    price = L['price']
                    comps = list(buckets.get(live_key(cfg), []))
                    if listing_msk(url_clean) == 1 and price in comps:
                        comps.remove(price)   # не сравниваем лот сам с собой
                    market, source = self._market_for(cfg, comps)
                    if not market:
                        self.last_prices.pop(listing_id(url_clean), None)
                        # ни живого рынка, ни базы — судить не можем, пропускаем тихо
                        continue

                    assess = assess_deal(price, market, min_margin=MIN_MARGIN, scam_floor=SCAM_FLOOR)

                    # Углублённый анализ только если есть запас ниже рынка
                    quick = self._quick_sale(cfg, market, url_clean)[0]
                    if not quick or not resale_limits(price, quick)[2]:
                        self.seen.add(url_clean)
                        continue

                    cand = self._build_candidate(
                        L, cfg, market, source, assess,
                        comps_for=lambda c: list(buckets.get(live_key(c), [])))
                    if cand:
                        candidates.append(cand)

                except Exception as e:
                    logger.error(f"Ошибка: {e}")
                    continue

            # ── 4) Рассылка ─────────────────────────────────────────────────
            total_notifications += self._dispatch_candidates(candidates)

        # Финальное сохранение
        self._save_seen()
        self._save_registry()

        HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(HISTORY_FILE, 'w', encoding='utf-8') as f:
            json.dump(self.price_history, f, ensure_ascii=False)

        self._close()

        logger.info(f"\n🏁 Готово. Уведомлений: {total_notifications}")

    def _build_candidate(self, L, cfg, market, source, assess, comps_for):
        """Общий хвост оценки кандидата для run() и process_cards: помечает seen,
        дозаходит в карточку (deep_analyze), уточняет конфиг спеками и пересчитывает
        рынок (comps_for(cfg) — живые компы: из buckets в run(), [] в intake), гейт
        состояния, регион/доставка, выкуп, перекуп, скоринг.
        Возвращает dict кандидата или None (отсев)."""
        url_clean = L['url']
        price = L['price']
        # Помечаем seen до сетевого вызова (защита от повторов при сбое)
        self.seen.add(url_clean)
        self._save_seen()

        time.sleep(random.uniform(2, 5))
        analysis = self.deep_analyze(L['raw_url'])

        # Уточняем конфиг спеками из карточки и пересчитываем рынок
        if analysis['specs']:
            cfg2 = classify(L['title'], analysis['specs'])
            if cfg2.is_valid:
                comps2 = comps_for(cfg2)
                if not L.get('intake') and listing_msk(url_clean) != 0 and price in comps2:
                    comps2.remove(price)
                market2, source2 = self._market_for(cfg2, comps2)
                if not market2 and live_key(cfg2) != live_key(cfg):
                    return None
                if market2:
                    cfg, market, source = cfg2, market2, source2
                    assess = assess_deal(price, market, min_margin=MIN_MARGIN, scam_floor=SCAM_FLOOR)

        quick, quick_n, quick_label = self._quick_sale(cfg, market, url_clean)
        if not quick:
            return None
        profit, max_buy, profit_ok = resale_limits(price, quick)
        if not profit_ok:
            return None

        # ── Гейт состояния по ПОЛНОМУ описанию ──────────────────
        cond_text = ' '.join([L['title'], L['snippet'], analysis.get('desc_text', '')])
        condition = analyze_condition(
            cond_text,
            desc_available=bool((analysis.get('desc_text') or '').strip()),
            battery_hard=BATTERY_HARD, battery_soft=BATTERY_SOFT,
            cycles_hard=CYCLES_HARD, cycles_soft=CYCLES_SOFT,
        )
        if condition.cycles is None and analysis.get('cycles'):
            condition.cycles = analysis['cycles']
        if condition.is_reject:
            logger.info(f"   ⛔ {L['title'][:45]} | {price:,}₽ | {condition.summary()}")
            return None

        location = analysis['location']
        region = listing_msk(url_clean)
        moscow = region == 1 if region is not None else is_moscow(location or '')
        # Региональный лот дороже лимита Авито Доставки выкупить нельзя
        if not moscow and price > DELIVERY_MAX_PRICE:
            return None

        # Потолок по порогу заработка и доходности. Он же цель торга:
        # старая «выкуп-цель» (медиана × 0.8 / выкуп из базы) — цифра для клиентов
        # сайта, к заработку перекупа отношения не имеет.
        buyout = max_buy

        # ── Разбор DeepSeek: явные проблемы (залит, экран, MDM…) — отсев ──
        ai = self._ai_review(L['title'], price, market.median, buyout, analysis.get('desc_text', ''))
        if ai and ai.is_reject:
            logger.info(f"   🧠⛔ {L['title'][:45]} | {price:,}₽ | {ai.reason()}")
            return None

        full_preview = (L['title'] + ' ' + L['snippet']).lower()
        urgent = (analysis['is_urgent'] or analysis['price_reduced']
                  or any(w in full_preview for w in URGENT_KEYWORDS))
        reseller = is_reseller(analysis['seller_reviews'], analysis['seller_type'])
        score = score_deal(price, market, buyout, condition,
                           analysis['is_private'], moscow,
                           L['minutes_ago'], assess, reseller=reseller)

        logger.info(f"   ✅ [{score}] {L['title'][:45]} | {price:,}₽ | "
                    f"−{assess.margin*100:.0f}% к медиане ({source}) | {condition.verdict}")
        return {
            'kind': 'fire' if moscow else 'delivery',
            'score': score,
            'title': L['title'],
            'price': price,
            'median': market.median,
            'p20': market.p20,
            'n_comps': market.n,
            'source': source,
            'low_conf': source in ('live-thin', 'db-weak'),
            'margin': assess.margin,
            'buyout': buyout,
            'ram': cfg.ram,
            'ssd': cfg.ssd,
            'diagonal': analysis['specs'].get('diagonal'),
            'url': url_clean,
            'age_str': L['age_str'],
            'minutes_ago': L['minutes_ago'],
            'location': location,
            'seller_type': analysis['seller_type'],
            'seller_reviews': analysis['seller_reviews'],
            'is_private': analysis['is_private'],
            'reseller': reseller,
            'condition': condition,
            'ai': ai,
            'quick_sale': quick,
            'quick_n': quick_n,
            'quick_label': quick_label,
            'profit': profit,
            'fake': fake_signals(' '.join([L['title'], L['snippet'], analysis.get('desc_text', '')]),
                                 price, quick),
            'urgent': urgent,
            'suspicious': assess.is_suspicious,
        }

    def _ai_review(self, title, price, median, buyout, desc):
        """Разбор описания DeepSeek; None — разбора нет, лот идёт по правилам."""
        return review_lot(title=title, price=price, median=median, buyout=buyout,
                          desc=desc, llm_call=self.ai_call)

    def _notify_subscription(self, L, cfg, hits):
        """GST-73: алерт по подписке «эта конфигурация дешевле моей цены».

        Отдельное сообщение, а не карточка сделки: вопрос здесь другой. Сделка
        отвечает «рынок ошибся», подписка — «появилось то, что я просил». Поэтому
        ни маржа, ни MIN_NOTIFY_SCORE тут не спрашиваются: критерий задал человек.
        Гейт состояния остаётся — аппарат с заменой экрана не нужен и за полцены.

        Возвращает True, если сообщение ушло (тогда обычный путь пропускаем).
        """
        analysis = self.deep_analyze(L['raw_url'])
        cond = analyze_condition(
            ' '.join([L['title'], analysis.get('desc_text', '')]),
            desc_available=bool((analysis.get('desc_text') or '').strip()),
            battery_hard=BATTERY_HARD, battery_soft=BATTERY_SOFT,
            cycles_hard=CYCLES_HARD, cycles_soft=CYCLES_SOFT,
        )
        if cond.is_reject:
            logger.info(f"   🔔⛔ по подписке, но брак: {L['title'][:40]} | {cond.summary()}")
            return True   # лот разобран и отброшен — обычному пути делать нечего

        price = L['price']
        best = min(hits, key=lambda s: int(s.get('max_price') or 0))
        margin_txt = ""
        gap = int(best.get('max_price') or 0) - price
        if gap > 0:
            margin_txt = f" (на {gap:,} ₽ ниже твоего потолка)".replace(',', ' ')

        # Рыночный контекст — справочно, если он вообще известен: подписка от
        # него не зависит, но цифра помогает решить, торговаться ли.
        market, _src = self._market_for(cfg, self._raw_comps(cfg, QUICK_SALE_DAYS, L['url']))
        market_line = ""
        if market and _src not in ('db-weak', 'live-thin'):
            market_line = (f"📊 Рынок: медиана {market.median:,} ₽ "
                           f"(по {market.n} лотам)\n").replace(',', ' ')

        ai = self._ai_review(L['title'], price, market.median if market else None,
                             int(best.get('max_price') or 0), analysis.get('desc_text', ''))
        if ai and ai.is_reject:
            logger.info(f"   🔔🧠⛔ по подписке, но {ai.reason()}: {L['title'][:40]}")
            return True

        diag = f" {cfg.screen}\"" if cfg.screen else ""
        loc = analysis.get('location') or ''
        sub_model = html.escape(best.get('model') or '')
        sub_label = html.escape(best.get('label') or '')
        title = html.escape(L['title'])
        text = (
            "🔔 <b>ПО ПОДПИСКЕ</b>\n"
            f"🎯 {sub_model} — {sub_label} "
            f"• до {int(best.get('max_price') or 0):,} ₽\n\n".replace(',', ' ') +
            f"💻 {title}\n"
            f"⚙️ <b>{cfg.ram}GB / {cfg.ssd}GB{diag}</b>\n"
            f"💰 Цена: <b>{price:,} ₽</b>{margin_txt}\n".replace(',', ' ') +
            market_line +
            f"🩺 Состояние: {cond.summary()}\n"
            + (f"📍 {html.escape(loc)}\n" if loc else "")
            + f"⏱ {L['age_str']}\n"
            f"🔗 <a href='{L['url']}'>Открыть на Avito</a>"
        )
        if ai:
            text += "\n\n" + format_block(ai)
        if self._send_telegram(text, f"[подписка] {L['title'][:40]}"):
            record_hits([s.get('id') for s in hits])
            return True
        return False

    def _dispatch_candidates(self, candidates):
        """Сортировка + рассылка кандидатов (общая для сканера и intake). Возвращает кол-во алертов."""
        candidates.sort(key=lambda x: x['score'], reverse=True)
        digest_items, sent = [], 0
        for c in candidates:
            cond = c['condition']
            block_realtime = ((c['suspicious'] and not cond.positives)
                              or c.get('low_conf') or cond.desc_missing or not cond.is_ok)
            if c['score'] >= MIN_NOTIFY_SCORE and not block_realtime:
                self.notify(c)
                if not c.get('reseller'):
                    self._enqueue_lead(c)
                sent += 1
            elif c['score'] >= DIGEST_MIN_SCORE:
                digest_items.append(c)
        if digest_items:
            self._save_digest(digest_items)
        return sent

    def process_cards(self, cards):
        """Обрабатывает карточки от домашнего расширения (intake): без сканирования
        поиска — классификация → рынок (база, Москва) → маржа → deep_analyze →
        состояние/перекуп → скоринг → рассылка. Поиск делает домашний браузер, а
        VPS только оценивает кандидатов (мало → троттлинг не страшен).
        Браузер не запускаем заранее: его поднимет первая загрузка страницы
        (_ensure_browser), а пачка без кандидатов обойдётся без капчи."""
        candidates = []
        raw_batch = {}   # live_key -> [цены] для накопителя (--modal-report)
        # Фильтры Авито из бота (/filter): карточки их вкладок идут своим путём —
        # каждое новое объявление владельцу, без классификатора Mac и рынка.
        watches = load_watches(URL_WATCHES_FILE)
        baseline_ids = {wid for wid, w in watches.items() if not w.get('baseline_done')}
        touched = set()
        # Подписки читаем один раз на прогон: бот мог их поменять с прошлого раза.
        self.subscriptions = load_subscriptions()
        sub_hits = 0
        if self.subscriptions:
            logger.info(f"🔔 Подписок активно: {len(self.subscriptions)}")
        for card in cards:
            try:
                w = find_watch(watches, card.get('source_url') or '') if watches else None
                if w is not None:
                    touched.add(w['id'])
                    self._watch_card(w, card, baseline=w['id'] in baseline_ids)
                    continue
                raw_url = card.get('url') or ''
                url = clean_url(raw_url)
                if not url or not card.get('price'):
                    continue
                # Повторный обход обновляет выборку даже при неизменной цене.
                src_norm = normalize_url(card.get('source_url') or '') if self.crawl_keys else None
                is_crawl = ((bool(src_norm) and src_norm[1] in self.crawl_keys)
                            or is_moscow_source(card.get('source_url') or ''))
                repeat = self._skip_repeat(url, int(card['price']))
                if repeat and not is_crawl:
                    continue
                L = {'url': url, 'raw_url': raw_url, 'title': card.get('title', ''),
                     'snippet': '', 'price': int(card['price']), 'intake': True,
                     'minutes_ago': parse_age_text(card.get('date'))[1], 'age_str': card.get('date') or '?',
                     'item_text': str(card.get('title', '')).lower()}
                cfg = self._passes_prefilter(L)
                if cfg is None:
                    self.seen.add(url); continue
                # Копим цену по конфигу (все валидные б/у лоты, без троттлинга):
                # [цена, время, москва] — для модальной и автосинка базы
                # Регион — по городу в ссылке объявления; заголовок — запасной путь.
                loc = title_city(L['title'])
                msk = listing_msk(url)
                if msk is None:
                    msk = 1 if is_crawl else (1 if (loc and is_moscow(loc)) else (0 if loc else None))
                raw_batch.setdefault(str(live_key(cfg)), []).append(
                    [L['price'], int(time.time()), msk, url])
                if repeat:
                    continue   # обход: цену взяли, лот уже оценивали раньше
                # GST-73: подписка владельца проверяется ДО рыночных гейтов.
                # «Нужная модель по моей цене» — его собственный критерий, и он
                # не обязан совпадать с выгодой относительно медианы; лот может
                # и вовсе не иметь рынка (база пуста, компов мало), но владельца
                # он всё равно интересует. Гейт состояния при этом остаётся.
                hits = find_matches(self.subscriptions, cfg, L['price'])
                if hits and self._notify_subscription(L, cfg, hits):
                    self.seen.add(url)
                    sub_hits += 1
                    continue   # один лот — одно сообщение, обычный путь пропускаем
                # Оцениваем относительно московского рынка, исключая сам лот.
                price = L['price']
                comps = self._raw_comps(cfg, QUICK_SALE_DAYS, url)
                market, source = self._market_for(cfg, comps)
                if not market:
                    self.last_prices.pop(listing_id(url), None)
                    logger.info(f"   ∅ нет рынка (база пуста, компов коллектора {len(comps)}): "
                                f"{live_key(cfg)} | {L['title'][:45]}")
                    continue
                assess = assess_deal(price, market, min_margin=MIN_MARGIN, scam_floor=SCAM_FLOOR)
                # Проверяем потолок закупки до загрузки полного описания.
                quick, _n, _lbl = self._quick_sale(cfg, market, url)
                if not quick or not resale_limits(price, quick)[2]:
                    self.seen.add(url); continue
                # Тот же хвост оценки, что и в run(); компы — из накопителя коллектора
                cand = self._build_candidate(L, cfg, market, source, assess,
                                             comps_for=lambda c: self._raw_comps(c, QUICK_SALE_DAYS, url))
                if cand:
                    cand['source_kind'] = 'browser'   # лот от домашнего расширения → тег в уведомлении
                    candidates.append(cand)
            except Exception as e:
                logger.error(f"intake card: {e}")
        sent = self._dispatch_candidates(candidates)
        if touched:
            for wid in touched & baseline_ids:
                watches[wid]['baseline_done'] = True
            # Бот мог добавить или удалить фильтр за время прогона — диск решает состав
            save_watches(merge_state(watches, load_watches(URL_WATCHES_FILE)), URL_WATCHES_FILE)
        self._save_seen()
        self._close()
        self._write_proc_stats(len(cards), len(candidates), sent)
        self._accumulate_raw(raw_batch)
        sub_tail = f", по подписке {sub_hits}" if sub_hits else ""
        logger.info(f"🏁 Intake: карточек {len(cards)}, кандидатов {len(candidates)}, "
                    f"алертов {sent}{sub_tail}")

    def _watch_card(self, watch, card, *, baseline):
        """Карточка из вкладки фильтра: первая пачка — молча, дальше каждое новое
        объявление не дороже потолка — владельцу (docs/avito-filter-watch.md)."""
        if '/avtomobili' not in watch.get('url', '') and analyze_condition(card.get('title', '')).is_reject:
            return
        verdict = decide(watch, card, time.time(), baseline=baseline)
        if verdict == 'send':
            self._send_telegram(watch_alert_text(watch, card),
                                f"[фильтр {watch.get('label')}] {str(card.get('title'))[:40]}")
        elif verdict == 'rate_warn':
            self._send_telegram(rate_warn_text(watch), f"[фильтр {watch.get('label')}] слишком широкий")

    def _accumulate_raw(self, raw_batch):
        """Дописывает цены партии в intake-raw-prices.json (скользящее окно RAW_CAP на конфиг)."""
        if not raw_batch:
            return
        try:
            store = json.loads(RAW_PRICES_FILE.read_text(encoding='utf-8')) if RAW_PRICES_FILE.exists() else {}
            if not isinstance(store, dict):
                store = {}
        except Exception:
            store = {}
        now_ts = int(time.time())
        for key, entries in raw_batch.items():
            cur = store.get(key) if isinstance(store.get(key), list) else []
            cur = [_norm_raw_entry(e, now_ts) for e in cur]   # миграция легаси-чисел
            # Одно объявление — одна запись: повторный обход обновляет цену и время
            pos = {e[3]: i for i, e in enumerate(cur) if len(e) > 3 and e[3]}
            for e in (_norm_raw_entry(x, now_ts) for x in entries):
                u = e[3] if len(e) > 3 else None
                if u and u in pos:
                    cur[pos[u]] = e
                else:
                    if u:
                        pos[u] = len(cur)
                    cur.append(e)
            store[key] = cur[-RAW_CAP:]
        try:
            RAW_PRICES_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = RAW_PRICES_FILE.parent / (RAW_PRICES_FILE.name + '.tmp')
            tmp.write_text(json.dumps(store, ensure_ascii=False), encoding='utf-8')
            os.replace(tmp, RAW_PRICES_FILE)
        except Exception as e:
            logger.warning(f"raw-prices save: {e}")

    def _write_proc_stats(self, n_cards, n_cand, n_alerts):
        """Пульс обработчика для кнопки «Статус» в боте."""
        try:
            s = json.loads(PROC_STATS_FILE.read_text(encoding='utf-8')) if PROC_STATS_FILE.exists() else {}
            if not isinstance(s, dict):
                s = {}
        except Exception:
            s = {}
        now = time.time()
        s.update({'last_run_at': now, 'last_cards': n_cards,
                  'last_candidates': n_cand, 'last_alerts': n_alerts})
        s['alerts_total'] = int(s.get('alerts_total', 0)) + n_alerts
        if n_alerts > 0:
            s['last_alert_at'] = now
        try:
            PROC_STATS_FILE.parent.mkdir(parents=True, exist_ok=True)
            PROC_STATS_FILE.write_text(json.dumps(s, ensure_ascii=False), encoding='utf-8')
        except Exception:
            pass


def modal_report(min_n=None):
    """Печатает модальную медиану по данным коллектора (без троттлинга) против базы.
    Помогает вручную выставить оверрайды, не завися от парсера с капчей."""
    min_n = min_n if min_n is not None else MIN_COMPS
    if not RAW_PRICES_FILE.exists():
        print("Накопитель пуст — коллектор ещё не собрал цены (нужно ~час сбора).")
        return
    try:
        raw = json.loads(RAW_PRICES_FILE.read_text(encoding='utf-8')) or {}
    except Exception:
        print("Не прочитать intake-raw-prices.json")
        return
    # индекс медиан базы по str(live_key)
    dbidx = {}
    if PRICES_FILE.exists():
        try:
            d = json.load(open(PRICES_FILE, encoding='utf-8'))
            for s in d.get('stats', []):
                c = classify(f"{s['model_name']} {s.get('processor', '')}",
                             {'ram': int(s.get('ram', 0)), 'ssd': int(s.get('ssd', 0))})
                if c.is_valid:
                    dbidx[str(live_key(c))] = s
        except Exception:
            pass
    rows = []
    for key, entries in raw.items():
        if not isinstance(entries, list) or len(entries) < min_n:
            continue
        prices = [int(e[0]) if isinstance(e, list) else int(e) for e in entries]
        n_msk = sum(1 for e in entries if isinstance(e, list) and len(e) >= 3 and e[2] == 1)
        med = int(statistics.median(sorted(prices)))
        mod = modal_center(prices)
        db_med = dbidx.get(key, {}).get('median_price')
        rows.append((len(prices), n_msk, key, med, mod, db_med))
    rows.sort(key=lambda r: -r[0])
    print(f"{'n':>4} {'мск':>4}  {'конфиг (live_key)':46} {'медиана':>8} {'модальн.':>9} {'база':>8}")
    for n, n_msk, key, med, mod, db_med in rows:
        dbs = str(db_med) if db_med else "—"
        print(f"{n:>4} {n_msk:>4}  {key:46} {med:>8} {mod:>9} {dbs:>8}")
    print(f"\nКонфигов с ≥{min_n} ценами: {len(rows)}  (окно кластера ~12% медианы)")
    print("Чтобы закрепить: добавь в price-overrides.json 'model|ram|ssd': {\"median\": N}")


def send_digest():
    """Отправляет накопленный дайджест (лоты 40..74) одним сообщением и очищает файл.
    Запускать кроном раз в день (напр. 20:00 МСК): python scanner_v2.py --digest"""
    if not DIGEST_FILE.exists():
        logger.info("Дайджест пуст")
        return
    try:
        with open(DIGEST_FILE, encoding="utf-8") as f:
            items = json.load(f) or []
    except Exception:
        items = []
    if not items:
        logger.info("Дайджест пуст")
        return

    items.sort(key=lambda x: x.get("score", 0), reverse=True)
    top = items[:int(os.environ.get('DIGEST_TOP', '5'))]
    lines = [f"👀 <b>Лоты на радаре за сутки</b> (всего {len(items)}, показаны лучшие {len(top)})\n"]
    for x in top:
        loc = f" • {x['location']}" if x.get("location") else ""
        cond = f" • {x['condition']}" if x.get("condition") else ""
        median = x.get("median", 0)
        block = (
            f"[{x['score']}] {x['title'][:60]}\n"
            f"   {x['price']:,} ₽ (медиана рынка {median:,} ₽){loc}{cond}\n"
            f"   <a href=\"{x['url']}\">Открыть на Avito</a>"
        ).replace(",", " ")
        lines.append(block)
    text = "\n".join(lines)

    try:
        std_requests.post(TELEGRAM_URL, json={"text": text, "parse_mode": "HTML"}, timeout=10)
        logger.info(f"✅ Дайджест отправлен ({len(top)} из {len(items)})")
        DIGEST_FILE.write_text("[]", encoding="utf-8")
    except Exception as e:
        logger.error(f"❌ Дайджест не отправлен: {e}")


# ─── Дашборд здоровья (--health, крон раз в сутки) ───────────────────────────
def _read_recent_log(path, hours=24, max_lines=60000):
    p = Path(path)
    if not p.exists():
        return []
    try:
        lines = p.read_text(encoding='utf-8', errors='ignore').splitlines()[-max_lines:]
    except Exception:
        return []
    cutoff = datetime.now() - timedelta(hours=hours)
    out, keep = [], False
    for ln in lines:
        try:
            t = datetime.strptime(ln[:19], "%Y-%m-%d %H:%M:%S")
            keep = t >= cutoff
        except ValueError:
            pass  # строка-продолжение: наследует keep предыдущей
        if keep:
            out.append(ln)
    return out


def compute_health(lines):
    """Считает метрики из строк лога сканера за период. Чистая функция (тестируемо)."""
    h = {"runs": 0, "notif": 0, "cands": 0, "rejects": 0, "throttle": 0,
         "captcha": 0, "faildeliv": 0, "fam": {}}
    for l in lines:
        if "🏁 Готово" in l:
            h["runs"] += 1
        m = re.search(r"Уведомлений:\s*(\d+)", l)
        if m:
            h["notif"] += int(m.group(1))
        if "✅" in l and "к медиане" in l:
            h["cands"] += 1
        if "⛔" in l:
            h["rejects"] += 1
        if "троттлинг" in l:
            h["throttle"] += 1
        if "RuCaptcha ответила" in l:
            h["captcha"] += 1
        if "НЕ доставлено" in l:
            h["faildeliv"] += 1
        fm = re.search(r"📊 (MacBook Air|MacBook Pro|iMac|Mac mini|Mac Studio):", l)
        if fm:
            h["fam"][fm.group(1)] = h["fam"].get(fm.group(1), 0) + 1
    return h


def count_captcha(lines):
    """Сколько капч решено по строкам лога (чистая функция, тестируемо)."""
    return sum(1 for l in lines if "RuCaptcha ответила" in l)


def _journal_lines(unit, hours=24):
    """Строки journald юнита за период. Разбор карточек (bestmac-intake-proc)
    пишет только в журнал, и дашборд его капчу раньше не видел — а это был
    главный расход. Нет прав или journalctl — пустой список, дашборд не падает."""
    try:
        r = subprocess.run(
            ["journalctl", "-u", unit, "--since", f"-{hours}h", "-o", "cat", "--no-pager"],
            capture_output=True, text=True, timeout=30)
        return r.stdout.splitlines() if r.returncode == 0 else []
    except Exception:
        return []


def _rucaptcha_balance():
    if not RUCAPTCHA_API_KEY:
        return None
    try:
        r = std_requests.get("https://rucaptcha.com/res.php",
                             params={"key": RUCAPTCHA_API_KEY, "action": "getbalance"},
                             timeout=15)
        return float(r.text.strip().split("|")[-1])
    except Exception:
        return None


def send_health():
    """Шлёт суточную сводку здоровья сканера в Telegram."""
    scn_lines = _read_recent_log(os.environ.get('SCANNER_LOG_PATH', '/var/log/bestmac-scanner.log'))
    h = compute_health(scn_lines)
    # капчу решают и охотник за залежавшимися, и разбор карточек от коллектора
    h["captcha"] += count_captcha(_read_recent_log(
        os.environ.get('STALE_LOG_PATH', '/var/log/bestmac-stale.log')))
    h["captcha"] += count_captcha(_journal_lines(os.environ.get('INTAKE_UNIT', 'bestmac-intake-proc')))
    stale_leads = sum(int(m.group(1)) for l in _read_recent_log(
        os.environ.get('STALE_LOG_PATH', '/var/log/bestmac-stale.log'))
        for m in [re.search(r"Новых лидов:\s*(\d+)", l)] if m)

    def _len(path):
        try:
            with open(path, encoding='utf-8') as f:
                return len(json.load(f))
        except Exception:
            return 0

    # Лиды: показываем НЕ показанные ботом (pending), а не всю накопленную очередь
    try:
        with open(QUEUE_FILE, encoding='utf-8') as f:
            queue_list = json.load(f) or []
    except Exception:
        queue_list = []
    state_path = os.environ.get('NEGOTIATION_STATE_PATH', 'public/data/negotiation-state.json')
    try:
        with open(state_path, encoding='utf-8') as f:
            posted = set(json.load(f).get('posted_leads', []))
    except Exception:
        posted = set()
    leads_total = len(queue_list)
    leads_pending = sum(1 for x in queue_list if x.get('id') not in posted)
    reg = _len(REGISTRY_FILE)
    bal = _rucaptcha_balance()
    fams = ", ".join(f"{k.split()[-1]}:{v}" for k, v in sorted(h["fam"].items())) or "—"

    text = (
        "🩺 <b>Дашборд за 24 ч</b>\n"
        f"🔄 Прогонов сканера: <b>{h['runs']}</b>\n"
        f"🔥 Сделок отправлено: <b>{h['notif']}</b>"
        + (f" • ❌ не доставлено: {h['faildeliv']}" if h['faildeliv'] else "") + "\n"
        f"🎯 Кандидатов ниже рынка: {h['cands']} • ⛔ отсеяно по состоянию: {h['rejects']}\n"
        f"🕰 Лидов-залежавшихся за сутки: {stale_leads}\n"
        f"📊 Семейства с данными (прогонов): {fams}\n"
        f"🛡 Троттлинг (пере-прогревов): {h['throttle']}\n"
        f"🧩 Капча решена: {h['captcha']}"
        + (f" • баланс RuCaptcha: {bal:.0f} ₽" if bal is not None else "") + "\n"
        f"🧲 Лиды боту: {leads_pending} ждут ответа • {leads_total} всего за период • 🗃 реестр: {reg}"
    )
    if h['runs'] == 0:
        text += "\n\n⚠️ <b>0 прогонов за сутки — сканер мог встать!</b>"

    if not TELEGRAM_URL:
        print(text)
        return
    for attempt in range(1, 4):
        try:
            r = std_requests.post(TELEGRAM_URL, json={"text": text, "parse_mode": "HTML"}, timeout=15)
            if r.json().get("ok", True):
                logger.info("✅ Дашборд здоровья отправлен")
                return
        except Exception as e:
            logger.warning(f"⚠️ Дашборд (попытка {attempt}): {e}")
        time.sleep(2 * attempt)
    logger.error("❌ Дашборд здоровья не отправлен")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--digest", action="store_true",
                    help="Отправить дайджест лотов 40..74 и выйти (крон в 20:00 МСК)")
    ap.add_argument("--stale", action="store_true",
                    help="Охота за залежавшимися продавцами → очередь торга (крон раз в день)")
    ap.add_argument("--health", action="store_true",
                    help="Суточная сводка здоровья сканера в Telegram (крон раз в день)")
    ap.add_argument("--watch", action="store_true",
                    help="Проверить вотчлист (⭐): снижение цены / 2 недели → снова в очередь")
    ap.add_argument("--intake", action="store_true",
                    help="Обработать карточки от домашнего расширения (incoming-cards.json)")
    ap.add_argument("--modal-report", action="store_true", dest="modal_report",
                    help="Модальная медиана по данным коллектора (intake-raw-prices.json) vs база")
    cli_args = ap.parse_args()

    if cli_args.digest:
        send_digest()
    elif cli_args.modal_report:
        modal_report()
    elif cli_args.intake:
        def _process(uniq):
            from playwright.sync_api import sync_playwright
            with sync_playwright() as pw:
                AvitoScannerV2(pw).process_cards(uniq)
        n, _ok = run_intake(INCOMING_FILE, _process)
        if n == 0:
            logger.info("intake: входящих карточек нет")
    elif cli_args.health:
        send_health()
    elif cli_args.watch:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            AvitoScannerV2(pw).run_watch_check()
    elif cli_args.stale:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            AvitoScannerV2(pw).run_stale_sweep()
    else:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            AvitoScannerV2(pw).run()
