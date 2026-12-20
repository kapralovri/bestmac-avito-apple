"""
Конфигурация продуктовых семейств Apple и валидных конфигураций.
Используется классификатором и билдером цен.
"""

# ─── Поисковые URL для каждого семейства ─────────────────────────────────────
# s=104 = сортировка по дате (новые сверху)
# Москва и МО

SCAN_FAMILIES = {
    "macbook_air": {
        "label": "MacBook Air",
        "url": "https://www.avito.ru/all/noutbuki?q=macbook+air&s=104",
        "category": "noutbuki",
    },
    "macbook_pro": {
        "label": "MacBook Pro",
        "url": "https://www.avito.ru/all/noutbuki?context=H4sIAAAAAAAA_wEmANn_YToxOntzOjE6InkiO3M6MTY6ImU2SWZYa3NOZmtHWFVUU28iO33P3cofJgAAAA&f=ASgCAQICAUDW8g70EMahxRWu3sQVyp~2Fb6xnhWq45cVxJmWFbbY7xHY2O8RptjvEZa66xHiuesR~u3tEPzu7RCMpMMV_LjrEdC4Ew&localPriority=0&q=macbook+pro&s=104",
        "category": "noutbuki",
    },
    "imac": {
        "label": "iMac",
        "url": "https://www.avito.ru/all/nastolnye_kompyutery/monobloki-ASgBAgICAUS02xKOqY0D?cd=1&context=H4sIAAAAAAAA_wEmANn_YToxOntzOjE6InkiO3M6MTY6IlcwZ1dNU0RBSFZuTlZsV0siO30Cm7dZJgAAAA&localPriority=0&q=imac&s=104",
        "category": "nastolnye_kompyutery",
    },
    "mac_mini": {
        "label": "Mac mini",
        "url": "https://www.avito.ru/all/nastolnye_kompyutery?q=mac+mini&s=104",
        "category": "nastolnye_kompyutery",
    },
    "mac_studio": {
        "label": "Mac Studio",
        "url": "https://www.avito.ru/all/nastolnye_kompyutery?q=mac+studio&s=104",
        "category": "nastolnye_kompyutery",
    },
}

# ─── Минимальные годы выкупа ─────────────────────────────────────────────────
MIN_YEARS = {
    "MacBook Air": 2020,    # M1 = 2020
    "MacBook Pro": 2020,    # M1 = 2020
    "Mac mini": 2020,       # M1 = 2020
    "iMac": 2017,
    "Mac Studio": 2022,     # первый Mac Studio
}

# ─── Валидные значения RAM и SSD ─────────────────────────────────────────────
VALID_RAM = {8, 16, 18, 24, 32, 36, 48, 64, 96, 128, 192}
VALID_SSD = {256, 512, 1024, 2048, 4096, 8192}

# ─── Ценовой диапазон (отсеиваем мусор) ─────────────────────────────────────
MIN_PRICE = 15_000
MAX_PRICE = 900_000

# ─── Стоп-слова (мусорные объявления) ────────────────────────────────────────
JUNK_KEYWORDS = [
    'mdm', 'залочен', 'разбита', 'разбит', 'ремонт', 'не работает', 'icloud',
    'запчаст', 'матриц', 'дефект', 'аккаунт',
    'под заказ', 'срок доставки', 'предоплата', 'замена', 'меняли', 'менял',
    'восстановлен', 'реф', 'refurbished', 'залит', 'глючит', 'полосы', 'пятна',
    'в разбор', 'на части', 'пароль', 'обход', 'не включается', 'трещин',
    'под восстановл', 'на восстановл',
]

# ─── Новые/запечатанные: НЕ б/у, искажают медиану рынка → исключаем из базы ──
# («как новый» НЕ сюда — это б/у в отличном состоянии.)
NEW_SEALED_KEYWORDS = [
    'запечатан', 'не вскрыт', 'невскрыт', 'в плёнке', 'в пленке',
    'новый, не актив', 'новый неактив', 'не активирован', 'новый запакован',
    'новый в упаковке', 'новый в коробке запечат', 'ростест новый', 'sealed',
    'нераспакован', 'не распакован',
]

# ─── Ключевые слова срочности / торга ────────────────────────────────────────
URGENT_KEYWORDS = [
    'срочно', 'торг', 'уступлю', 'переезд', 'сегодня', 'быстро',
    'дисконт', 'возможен торг', 'отдам за', 'снижу', 'договоримся',
]

# ─── Маркеры Москвы (для определения доставки) ──────────────────────────────
# 'москв' — основа слова: Авито пишет город в падеже («… в Москве»), и 'москва'
# его не находило — московские объявления считались не московскими.
MOSCOW_MARKERS = ['москв', 'moscow', 'мск', 'московская обл', 'московская область']

# Город объявления — первый сегмент его ссылки на Авито (/moskva/…, /mytischi/…).
# Поиск «Москва и область» подмешивает объявления с доставкой из других городов
# (Питер, Липецк, Краснодар…): страница выдачи московская, а лот — нет. Регион
# цены определяем по ссылке объявления. Слаги «moskovskaya_oblast_*» — тоже область.
MOSCOW_REGION_CITY_SLUGS = frozenset({
    'moskva', 'zelenograd', 'troitsk', 'scherbinka', 'moskovskiy',
    'aprelevka', 'balashiha', 'bronnitsy', 'chehov', 'chernogolovka', 'dedovsk',
    'dmitrov', 'dolgoprudnyy', 'domodedovo', 'dubna', 'dzerzhinskiy', 'egorevsk',
    'elektrogorsk', 'elektrostal', 'elektrougli', 'fryazino', 'golitsyno', 'hotkovo',
    'himki', 'istra', 'ivanteevka', 'kashira', 'klin', 'kolomna', 'korolev',
    'kotelniki', 'krasnoarmeysk_moskovskaya_oblast', 'krasnogorsk', 'krasnoznamensk',
    'kubinka', 'kurovskoe', 'likino-dulevo', 'lobnya', 'losino-petrovskiy',
    'luhovitsy', 'lytkarino', 'lyubertsy', 'mozhaysk', 'mytischi', 'nahabino',
    'naro-fominsk', 'noginsk', 'odintsovo', 'orehovo-zuevo', 'ozery',
    'pavlovskiy_posad', 'podolsk', 'protvino', 'puschino', 'pushkino', 'ramenskoe',
    'reutov', 'roshal', 'ruza', 'sergiev_posad', 'serpuhov', 'shatura', 'schelkovo',
    'solnechnogorsk', 'staraya_kupavna', 'stupino', 'taldom', 'vidnoe', 'volokolamsk',
    'voskresensk', 'yahroma', 'zaraysk', 'zheleznodorozhnyy', 'zhukovskiy', 'zvenigorod',
})

# ─── Не выкупаем: MacBook на Intel (берём только Apple Silicon M1+) ──────────
# iMac на Intel 2017+ допустим — он отсекается только по году (MIN_YEARS["iMac"]).
EXCLUDE_INTEL_FAMILIES = {"MacBook Air", "MacBook Pro", "MacBook"}

# ─── Порог цены для скоринга ─────────────────────────────────────────────────
PRICE_THRESHOLD_FACTOR = 1.20

# ─── Параметры детектора «ниже рынка» по ЖИВОЙ выборке (scanner v2) ───────────
import os as _os


def _envf(name, default):
    try:
        return float(_os.environ.get(name, default))
    except (TypeError, ValueError):
        return float(default)


def _envi(name, default):
    try:
        return int(_os.environ.get(name, default))
    except (TypeError, ValueError):
        return int(default)


# Сколько страниц выдачи грузить на семейство, чтобы собрать живой рынок.
# Чем больше — тем надёжнее медиана, но дольше скан и выше риск капчи.
#
# GST-74: было 3 → стало 1. Капча на Avito решается практически на КАЖДОЙ
# загрузке страницы (статистика RuCaptcha: ~16 решений на прогон при ровно
# 16 загрузках), то есть каждая лишняя страница — это живые деньги. Выдача
# отсортирована по новизне, а прогон идёт каждые 30 минут: за это время
# 50 лотов первой страницы не набегает, страницы 2–3 были чистым расходом.
# Медиана от этого почти не страдает — основной источник рынка это база цен
# и накопитель коллектора (intake-raw-prices.json), живая выдача лишь запасной.
SCAN_PAGES_PER_FAMILY = _envi("SCAN_PAGES_PER_FAMILY", 1)

# Минимум живых сопоставимых лотов, чтобы доверять медиане для алерта в реалтайме.
# При меньшем числе — максимум в дайджест (низкая уверенность).
MIN_COMPS = _envi("MIN_COMPS", 6)

# Запас маржи: насколько ниже медианы рынка должна быть цена, чтобы считаться сделкой.
# Синхронизировано с BUYOUT_FACTOR: алерт срабатывает ровно когда цена ≤ выкуп-цель
# (медиана × (1 − MIN_MARGIN)). 0.20 = берём только лоты с реальным запасом ≥20%.
MIN_MARGIN = _envf("MIN_MARGIN", 0.20)

# Граница «слишком дёшево»: ниже scam_floor * median без чистого состояния —
# почти всегда скрытый дефект/подмена цены/скам. Не алертим как 🔥.
# 0.62 = цена ниже 62% медианы (скидка >38%) считается подозрительной.
SCAM_FLOOR = _envf("SCAM_FLOOR", 0.62)

# По умолчанию действует шкала из common.market. Старый фиксированный режим:
# PROFIT_MODE=fixed, MIN_PROFIT_RUB=12000.
PROFIT_MODE = _os.environ.get("PROFIT_MODE", "tiered").strip().lower()
MIN_PROFIT_RUB = _envi("MIN_PROFIT_RUB", 12000)
# Цена быстрой продажи = P10 рынка коллектора за столько последних дней.
QUICK_SALE_DAYS = _envi("QUICK_SALE_DAYS", 7)

# Целевая выкупная цена = BUYOUT_FACTOR * медиана рынка (Москва).
BUYOUT_FACTOR = _envf("BUYOUT_FACTOR", 0.80)

# Авито Доставка работает до этой суммы — региональные (не-Москва) лоты дороже
# выкупить удалённо нельзя, поэтому в метку 📦 доставка их не берём.
DELIVERY_MAX_PRICE = _envi("DELIVERY_MAX_PRICE", 150_000)

# Перекупщик: продавец с большим числом отзывов (или «Магазин») — торг бесполезен,
# в лиды на переговоры не берём, в алерте помечаем. >= этого порога = перекуп.
RESELLER_REVIEWS = _envi("RESELLER_REVIEWS", 100)

# Вотчлист (бот, кнопка «⭐ Слежу»): возвращаем лот, если цена упала на >= WATCH_DROP
# с прошлого показа ИЛИ он висит >= WATCH_DAYS дней и всё ещё не продан.
WATCH_DROP = _envf("WATCH_DROP", 0.05)
WATCH_DAYS = _envi("WATCH_DAYS", 14)

# Пороги состояния (передаются в condition.analyze_condition).
BATTERY_HARD = _envi("BATTERY_HARD", 80)   # < этого % здоровья АКБ → reject
BATTERY_SOFT = _envi("BATTERY_SOFT", 85)   # ниже → suspect
CYCLES_HARD = _envi("CYCLES_HARD", 1000)   # > → reject
CYCLES_SOFT = _envi("CYCLES_SOFT", 500)    # > → suspect

# ─── Дохлый-выключатель: контроль свежести базы цен ──────────────────────────
# Если avito-prices.json не обновлялся дольше STALE_PRICES_HOURS — бот шлёт
# предупреждение в Telegram (парсер встал). Кулдаун — чтобы не спамить (сканер
# крутится каждые 15 мин).
STALE_PRICES_HOURS = _envi("STALE_PRICES_HOURS", 36)
STALE_ALERT_COOLDOWN_HOURS = _envi("STALE_ALERT_COOLDOWN_HOURS", 12)

# ─── Охотник за залежавшимися продавцами (--stale) ───────────────────────────
# Лот «залежался» (продавец мотивирован), если висит >= STALE_LISTING_DAYS дней
# ИЛИ снизил цену на >= STALE_MIN_DROP. Раз в день собираем таких в очередь торга.
STALE_LISTING_DAYS = _envi("STALE_LISTING_DAYS", 14)
STALE_MIN_DROP = _envf("STALE_MIN_DROP", 0.05)     # снижение цены >=5% = мотивирован
STALE_SCAN_PAGES = _envi("STALE_SCAN_PAGES", 6)    # глубина обхода для возраста из выдачи
STALE_MAX_LEADS = _envi("STALE_MAX_LEADS", 8)      # сколько лидов класть за проход
REGISTRY_MAX = _envi("REGISTRY_MAX", 8000)         # размер реестра объявлений

# ─── URL для Price Builder v2 ────────────────────────────────────────────────
# Каждый URL — отдельная категория с фильтрами Авито.
# Пользователь настраивает фильтры на Авито и вставляет URL сюда.
# s=104 = сортировка по дате.

BUILDER_URLS = [
    {
        "label": "MacBook (Air + Pro)",
        "url": "https://www.avito.ru/all/noutbuki/apple/b_u-ASgBAgICAkTwvA2I0jSo5A302WY?f=ASgBAQICAkTwvA2I0jSo5A302WYBQKDkDfQWgPPEFYLzxBXCocUVsqnFFarexBWm45cV9LnrEba46xGy3sQVxp~2FcCZlhXYuesRuLjrEb656xGQuOsR3MKmFaiS_hTowqYVppL~FKa56xHyuOsRzrfrEQ&q=macbook&s=104",
    },
    # Добавьте URL для настольных (iMac, Mac mini, Mac Studio) когда будут готовы:
    # {
    #     "label": "Настольные (iMac, Mac mini, Mac Studio)",
    #     "url": "https://www.avito.ru/all/nastolnye_kompyutery/apple/b_u-...&s=104",
    # },
]
