#!/usr/bin/env python3
"""
Офлайн-тесты логики детектора (без сети/браузера/капчи).
Покрывают: анализ состояния, робастную статистику рынка, оценку сделки и скоринг.

Запуск:  python3 scripts/hot-deals-scanner/test_logic.py
"""
import sys
import re
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # scripts/
sys.path.insert(0, str(Path(__file__).resolve().parent))          # hot-deals-scanner/

from common.condition import analyze_condition
from common.market import robust_stats, assess_deal
# scanner_v2 импортирует playwright только в __main__, score_deal — модульная функция
from scanner_v2 import (score_deal, live_key, parse_generated_at, should_alert_stale,
                        MIN_MARGIN, SCAM_FLOOR)
from common.classifier import classify
from common.negotiator import motivation_score, next_move
from datetime import datetime, timedelta
import json as _json

_fails = []


def check(name, cond):
    print(("  ✅ " if cond else "  ❌ ") + name)
    if not cond:
        _fails.append(name)


# ─── 1. Анализ состояния ─────────────────────────────────────────────────────
print("\n[1] Состояние (condition)")

r = analyze_condition("MacBook Air M2, идеальное состояние, на гарантии, чек и коробка")
check("чистый+гарантия → ok", r.verdict == "ok")
check("чистый → положительный вклад", r.score_delta > 0)
check("позитивные сигналы пойманы", len(r.positives) >= 1)

r = analyze_condition("MacBook Pro 16, аккумулятор вздулся, нужна замена")
check("вздутая батарея → reject", r.verdict == "reject")

r = analyze_condition("iMac 24, не включается, на запчасти")
check("не включается / запчасти → reject", r.verdict == "reject")

r = analyze_condition("MacBook, привязан к iCloud, обход активации")
check("iCloud-привязка → reject", r.verdict == "reject")

r = analyze_condition("MacBook Air, состояние хорошее, акб 88%, 130 циклов")
check("АКБ 88% / 130 циклов → ok", r.verdict == "ok")
check("здоровье АКБ распознано", r.battery_health == 88)
check("циклы распознаны", r.cycles == 130)

r = analyze_condition("MacBook Pro, ёмкость аккумулятора 74%")
check("АКБ 74% → reject (< порога 80)", r.verdict == "reject")

r = analyze_condition("MacBook Air, акб 83%")
check("АКБ 83% → suspect (80..84)", r.verdict == "suspect")

r = analyze_condition("MacBook Pro, есть царапины на крышке, небольшая вмятина")
check("косметика → suspect", r.verdict == "suspect")

r = analyze_condition("Mac Studio M2 Max, 1200 циклов")
check("1200 циклов → reject (> 1000)", r.verdict == "reject")

r = analyze_condition("MacBook Pro 14, меняли матрицу")
check("замена матрицы → reject", r.verdict == "reject")

r = analyze_condition("Macbook pro 14 m1pro 16/512 минус дисплей")
check("«минус дисплей» → reject", r.verdict == "reject")

r = analyze_condition("MacBook Air, без экрана, на корпус")
check("«без экрана» → reject", r.verdict == "reject")

r = analyze_condition("MacBook Pro 13 M1, под восстановление, не включается")
check("«под восстановление» → reject", r.verdict == "reject")
r = analyze_condition("iMac 27, аппарат на восстановление")
check("«на восстановление» → reject", r.verdict == "reject")

r = analyze_condition("MacBook Air 13 M3 16/256, отличное состояние")
check("обычный чистый лот без слов-маркеров → ok", r.verdict == "ok")

# ── Ложные срабатывания подстрок (GST-73) ───────────────────────────────────
# Стоп-слова искались голым `in`, без границы слова: «скол» находился внутри
# «сколько», «копия » — внутри «копия чека». Хорошие лоты молча топились.
r = analyze_condition("MacBook Air M2, сколько циклов не знаю, есть коробка")
check("«сколько» НЕ считается сколом", "сколы" not in r.soft)
check("«сколько» → ok (не suspect)", r.verdict == "ok")

r = analyze_condition("MacBook Pro 14 M3, полный комплект, есть копия чека")
check("«копия чека» НЕ считается подделкой", r.verdict != "reject")
check("«копия чека» → чек засчитан как позитив", "есть чек" in r.positives)

r = analyze_condition("MacBook Air M2, реальные сколы на крышке")
check("настоящий скол всё ещё ловится", "сколы" in r.soft)
r = analyze_condition("MacBook Pro 16, это копия оригинала")
check("настоящая копия всё ещё ловится", r.verdict == "reject")

# ── Дополненные стоп-слова (GST-73) ─────────────────────────────────────────
for _txt, _why in [
    ("MacBook Air M2, не держит заряд", "не держит заряд"),
    ("MacBook Pro 14, нет подсветки клавиатуры", "нет подсветки"),
    ("MacBook Pro 16, артефакты на экране", "артефакты"),
    ("MacBook Air 13, экран под замену", "экран под замену"),
    ("iMac 24, матрица под замену", "матрица под замену"),
    ("MacBook Pro, самопроизвольно выключается", "самопроизвольно выключается"),
    ("Mac mini M2, не видит диск", "не видит диск"),
    ("MacBook Air M1, ремонтировал сам", "ремонтировал"),
    ("MacBook Pro 13, восстановленный аппарат", "восстановленный"),
]:
    check(f"«{_why}» → reject", analyze_condition(_txt).verdict == "reject")

# ── Непрочитанное описание ≠ «проблем нет» (GST-73) ─────────────────────────
# Корень бага: deep_analyze при капче/редиректе возвращал пустое описание,
# и пустота была неотличима от чистого лота — карточка врала «✅ проблем нет».
r = analyze_condition("Macbook air 15 m2 8 256 в Москве", desc_available=False)
check("описание не прочитано → флаг desc_missing", r.desc_missing is True)
check("описание не прочитано → НЕ обещаем «проблем нет»",
      "явных проблем нет" not in r.summary())
check("описание не прочитано → предупреждение в сводке", "не прочитано" in r.summary())
check("описание не прочитано → нет бонуса к скорингу", r.score_delta == 0)

r = analyze_condition("Macbook air 15 m2, не включается", desc_available=False)
check("дефект в заголовке ловится и без описания", r.verdict == "reject")

r = analyze_condition("Macbook air 15 m2 8 256 в Москве", desc_available=True)
check("описание прочитано и чисто → обычный ok", r.verdict == "ok" and not r.desc_missing)
check("описание прочитано и чисто → бонус к скорингу", r.score_delta > 0)
check("описание прочитано и чисто → «проблем нет»", "явных проблем нет" in r.summary())


# ─── 2. Робастная статистика живого рынка ────────────────────────────────────
print("\n[2] Живой рынок (robust_stats / assess_deal)")

prices = [70000, 72000, 73000, 75000, 76000, 78000, 80000, 82000, 90000]
st = robust_stats(prices)
check("median считается", st.median == 76000)
check("P20 ниже медианы", st.p20 < st.median)
check("n верное", st.n == len(prices))

# Выброс-скам должен отсекаться при n>=8
st2 = robust_stats(prices + [1000])
check("скам-выброс (1000₽) не утянул медиану", abs(st2.median - 76000) < 5000)

check("пустая выборка → None", robust_stats([]) is None)

# Сделка: 60000 при медиане 76000 = −21% → сделка (порог 12%), не скам (>55%*median=41800)
a = assess_deal(60000, st, min_margin=0.12, scam_floor=0.55)
check("−21% ниже медианы → сделка", a.is_deal and not a.is_suspicious)

# Почти по рынку: 73000 при медиане 76000 = −4% → не сделка
a = assess_deal(73000, st, min_margin=0.12, scam_floor=0.55)
check("−4% → не сделка (мало маржи)", not a.is_deal)

# Слишком дёшево: 30000 при медиане 76000 = ниже 55% порога → подозрительно
a = assess_deal(30000, st, min_margin=0.12, scam_floor=0.55)
check("−61% → подозрительно (скам-зона)", a.is_suspicious and not a.is_deal)


# ─── 3. Скоринг сделки ───────────────────────────────────────────────────────
print("\n[3] Скоринг (score_deal)")

st = robust_stats([70000, 72000, 74000, 76000, 78000, 80000, 82000, 84000])  # median 77000
buyout = int(st.median * 0.80)  # 61600

cond_clean = analyze_condition("идеальное состояние, на гарантии, чек, коробка, акб 95%")
a_good = assess_deal(60000, st, min_margin=0.12, scam_floor=0.55)   # −22%, ниже выкупа
score_good = score_deal(60000, st, buyout, cond_clean, is_private=True,
                        is_moscow=True, minutes_ago=20, assess=a_good)
check("чистый лот ниже выкупа → проходит порог 60", score_good >= 60)

# Тот же ценник, но состояние suspect (косметика) → ниже
cond_susp = analyze_condition("есть царапины и вмятина, потёртости")
score_susp = score_deal(60000, st, buyout, cond_susp, is_private=True,
                        is_moscow=True, minutes_ago=20, assess=a_good)
check("suspect состояние топит скор ниже чистого", score_susp < score_good)

# Подозрительно дёшево без позитивных сигналов → −50 антифрод, не должен быть «горячим»
a_scam = assess_deal(30000, st, min_margin=0.12, scam_floor=0.55)
cond_blank = analyze_condition("продаю макбук, торг")
score_scam = score_deal(30000, st, buyout, cond_blank, is_private=True,
                        is_moscow=True, minutes_ago=20, assess=a_scam)
check("подозрительно дёшево без чистоты → антифрод топит ниже чистого", score_scam < score_good)

# Лот по рынку (нет маржи) → низкий скор
a_market = assess_deal(76000, st, min_margin=0.12, scam_floor=0.55)
score_market = score_deal(76000, st, buyout, cond_clean, is_private=False,
                          is_moscow=True, minutes_ago=600, assess=a_market)
check("цена по рынку → не горячий лот", score_market < 60)

# перекупщик: ниже скор + детектор
from scanner_v2 import is_reseller
check("180 отзывов → перекуп", is_reseller(180, "Частное лицо") is True)
check("12 отзывов → не перекуп", is_reseller(12, "Частное лицо") is False)
check("Магазин → перекуп", is_reseller(None, "Магазин") is True)
cond_plain = analyze_condition("обычный макбук, рабочий")           # ok, без позитивов
a_mid = assess_deal(65000, st, min_margin=0.12, scam_floor=0.55)    # ~−16%, не упрётся в потолок
score_mid = score_deal(65000, st, buyout, cond_plain, is_private=False,
                       is_moscow=True, minutes_ago=600, assess=a_mid)
score_mid_res = score_deal(65000, st, buyout, cond_plain, is_private=False,
                           is_moscow=True, minutes_ago=600, assess=a_mid, reseller=True)
check("перекуп: скор ниже, чем у частника", score_mid_res < score_mid)


# ─── 4. Ключ живой выборки (группировка «такой же аппарат») ──────────────────
print("\n[4] live_key группировка")

c1 = classify("MacBook Air 13 M3 16/256")
c2 = classify("Apple Macbook Air 13 M3 16/256 ГБ")
c3 = classify("MacBook Air 13 M3 16/512")
check("одинаковая конфигурация → один ключ", live_key(c1) == live_key(c2))
check("разный SSD → разные ключи", live_key(c1) != live_key(c3))


# ─── 5. Дохлый-выключатель: свежесть базы цен ────────────────────────────────
print("\n[5] Контроль свежести базы цен")

check("парсинг '2026-06-09 20:53'", parse_generated_at("2026-06-09 20:53") == datetime(2026, 6, 9, 20, 53))
check("парсинг с секундами", parse_generated_at("2026-06-09 20:53:10") == datetime(2026, 6, 9, 20, 53, 10))
check("мусорный формат → None", parse_generated_at("вчера") is None)
check("пусто → None", parse_generated_at(None) is None)

now = datetime(2026, 6, 18, 12, 0, 0)
# Свежо (10 ч) → не алертим
check("10 ч < порога 36 → молчим", should_alert_stale(10, None, now, 36, 12) is False)
# Застряло (216 ч = 9 дней), алертов не было → шлём
check("216 ч, не было алертов → шлём", should_alert_stale(216, None, now, 36, 12) is True)
# Застряло, но алерт был 2 ч назад (кулдаун 12 ч) → молчим
recent = (now - timedelta(hours=2)).isoformat()
check("кулдаун: алерт 2 ч назад → молчим", should_alert_stale(216, recent, now, 36, 12) is False)
# Застряло, алерт был 13 ч назад (кулдаун прошёл) → шлём снова
old = (now - timedelta(hours=13)).isoformat()
check("кулдаун прошёл (13 ч) → шлём снова", should_alert_stale(216, old, now, 36, 12) is True)
# Файла нет (age = inf) → шлём
check("база отсутствует (inf) → шлём", should_alert_stale(float('inf'), None, now, 36, 12) is True)


# ─── 6. Мотивация продавца ───────────────────────────────────────────────────
print("\n[6] Мотивация продавца (motivation_score)")

fresh = motivation_score(days_listed=2)
stale = motivation_score(days_listed=40, price_reduced=True, num_reductions=2,
                         urgent_words=["срочно"], reposted=True)
check("свежее объявление → низкая мотивация", fresh.score < 30)
check("залежалое + снижения + срочно → высокая", stale.score >= 70)
check("залежалое помечено is_stale", stale.is_stale is True)
check("сигналы перечислены", len(stale.signals) >= 3)


# ─── 7. Переговорщик ─────────────────────────────────────────────────────────
print("\n[7] Переговорщик (next_move)")

# Без LLM (llm_call возвращает None) → детерминированный фолбэк
def _no_llm(_messages):
    return None

# Открытие: якорим у target
mv = next_move(title="MacBook Air M2 8/256", asking=70000, target=58000,
               walk_away=62000, seller_reply=None, llm_call=_no_llm)
check("открытие → stage opening", mv.stage == "opening")
check("открытие → не сделка", mv.deal_ready is False)
check("в сообщении есть целевая цена", "58 000" in mv.message)

# Продавец называет цену в пределах потолка → сделка
mv = next_move(title="MacBook Air M2", asking=70000, target=58000, walk_away=62000,
               seller_reply="давай за 60000 и забирай", llm_call=_no_llm)
check("цена ниже потолка → deal_ready", mv.deal_ready is True)
check("согласованная цена распознана (60000)", mv.agreed_price == 60000)

# Продавец просит выше потолка и без торга → не сделка, мягкий выход/контр
mv = next_move(title="MacBook Air M2", asking=70000, target=58000, walk_away=62000,
               seller_reply="только за 69000, без торга, цена окончательная", llm_call=_no_llm)
check("выше потолка без торга → не сделка", mv.deal_ready is False)
check("стадия stalled/negotiating", mv.stage in ("stalled", "negotiating"))

# LLM-путь: инъектируем фейковую модель, проверяем разбор JSON
def _fake_llm(_messages):
    return '```json\n{"message":"Договорились, 61000 беру","stage":"deal_ready",' \
           '"deal_ready":true,"agreed_price":61000,"motivation":"переезд","rationale":"в потолке"}\n```'

mv = next_move(title="MacBook Pro 14 M3", asking=120000, target=95000, walk_away=105000,
               seller_reply="ладно, 61000", llm_call=_fake_llm)
check("LLM JSON распарсен → via_llm", mv.via_llm is True)
check("LLM deal_ready проброшен", mv.deal_ready is True and mv.agreed_price == 61000)
check("LLM мотивация распознана", mv.motivation == "переезд")

# Страховка: LLM объявил сделку ВЫШЕ потолка → движок отменяет
def _fake_llm_overpriced(_messages):
    return '{"message":"беру за 130000","stage":"deal_ready","deal_ready":true,' \
           '"agreed_price":130000,"motivation":"x","rationale":"y"}'

mv = next_move(title="MacBook Pro 14", asking=130000, target=95000, walk_away=105000,
               seller_reply="130000 крайняя", llm_call=_fake_llm_overpriced)
check("сделка выше потолка отменяется движком", mv.deal_ready is False)

# Битый ответ LLM → фолбэк
mv = next_move(title="iMac 24 M3", asking=90000, target=72000, walk_away=78000,
               seller_reply="а сколько дадите?", llm_call=lambda m: "бла-бла без json")
check("мусорный LLM-ответ → фолбэк (via_llm False)", mv.via_llm is False and bool(mv.message))


# ─── 8. Фильтр Intel-MacBook (перекуп) ───────────────────────────────────────
print("\n[8] Не берём MacBook на Intel; iMac Intel 2017+ допустим")
from common.config import EXCLUDE_INTEL_FAMILIES


def _excluded_intel(title):
    c = classify(title)
    return c.family in EXCLUDE_INTEL_FAMILIES and c.chip_gen == "Intel"


check("MacBook Pro Core i5 → исключён", _excluded_intel("MacBook Pro 13 2015 Core i5 8/256"))
check("MacBook Air i5 → исключён", _excluded_intel("MacBook Air 13 2017 i5 8/256"))
check("MacBook Pro M1 Pro → НЕ исключён", not _excluded_intel("MacBook Pro 14 M1 Pro 16/512"))
check("iMac Intel 2019 → НЕ исключён (решает год)", not _excluded_intel("iMac 27 2019 Core i5 16/512"))


# ─── 9. Реестр объявлений (охотник за залежавшимися) ─────────────────────────
print("\n[9] Реестр: возраст и снижение цены")
from scanner_v2 import AvitoScannerV2

now9 = datetime(2026, 6, 20, 12, 0, 0)
e_old = {"first_seen": (now9 - timedelta(days=20)).isoformat(), "max_age_days": 0}
e_disp = {"first_seen": now9.isoformat(), "max_age_days": 18}
check("возраст по first_seen (20 дн)", AvitoScannerV2._entry_days(e_old, now9) == 20)
check("возраст по выдаче (18 дн), даже если first_seen свежий", AvitoScannerV2._entry_days(e_disp, now9) == 18)
check("снижение цены 80k→68k = 15%", abs(AvitoScannerV2._entry_drop(
    {"first_price": 80000, "last_price": 68000}) - 0.15) < 0.01)
check("без снижения → 0", AvitoScannerV2._entry_drop({"first_price": 80000, "last_price": 80000}) == 0.0)


# ─── 10. Дашборд здоровья ────────────────────────────────────────────────────
print("\n[10] Дашборд здоровья (compute_health)")
from scanner_v2 import compute_health

sample = [
    "2026-06-20 13:00:40,000 - INFO - 🎬 Запуск",
    "2026-06-20 13:01:02,000 - INFO -    📊 MacBook Air: 100 лотов → 25 живых конфигов",
    "2026-06-20 13:01:10,000 - INFO -    ✅ [78] Macbook Air | 55000₽ | −18% к медиане (db) | ok",
    "2026-06-20 13:01:20,000 - INFO -    ⛔ битый | минус дисплей",
    "2026-06-20 13:01:30,000 - WARNING -    ⚠️ iMac: 0 объявл. — похоже на троттлинг, пере-прогрев",
    "2026-06-20 13:01:35,000 - INFO - [ШАГ 1] ✅ RuCaptcha ответила",
    "2026-06-20 13:02:00,000 - INFO - 🏁 Готово. Уведомлений: 2",
]
H = compute_health(sample)
check("прогонов = 1", H["runs"] == 1)
check("уведомлений = 2", H["notif"] == 2)
check("кандидатов = 1", H["cands"] == 1)
check("отсеяно по состоянию = 1", H["rejects"] == 1)
check("троттлинг = 1", H["throttle"] == 1)
check("капча = 1", H["captcha"] == 1)
check("семейство MacBook Air учтено", H["fam"].get("MacBook Air") == 1)


# ─── 11. Вотчлист (⭐ Слежу) ──────────────────────────────────────────────────
print("\n[11] Вотчлист: триггеры повторного показа")
from scanner_v2 import watch_triggers

now11 = datetime(2026, 6, 27, 12, 0, 0)
drop_e = {"last_alert_price": 80000, "added_at": now11.isoformat()}
check("снижение 80k→75k (−6%) → drop", "drop" in watch_triggers(drop_e, 75000, now11))
check("78k (−2.5%) → без drop", "drop" not in watch_triggers(drop_e, 78000, now11))
old_e = {"watch_price": 80000, "added_at": (now11 - timedelta(days=15)).isoformat()}
check("висит 15 дней → 2wk", "2wk" in watch_triggers(old_e, 80000, now11))
fresh_e = {"watch_price": 80000, "added_at": (now11 - timedelta(days=5)).isoformat()}
check("висит 5 дней → без 2wk", "2wk" not in watch_triggers(fresh_e, 80000, now11))
done_e = {"watch_price": 80000, "added_at": (now11 - timedelta(days=20)).isoformat(), "alerted_2wk": True}
check("уже сигналили 2wk → не повторяем", "2wk" not in watch_triggers(done_e, 80000, now11))


# ─── 12. Intake: process_cards (мозг от домашнего расширения) ────────────────
print("\n[12] Intake: process_cards (заглушённый браузер)")
import scanner_v2 as _sv
from scanner_v2 import AvitoScannerV2, clean_url, is_reseller

_sv.time.sleep = lambda *a, **k: None   # без задержек в тесте
# Накопитель цен — во временный файл: иначе тест пишет в public/data рядом со
# скриптом, а следующие прогоны читают эти цены как «рынок за 7 дней».
import tempfile as _tmpR
_tmpDirR = Path(_tmpR.mkdtemp())
_sv.RAW_PRICES_FILE = _tmpDirR / 'intake-raw-prices.json'
_sv.PROC_STATS_FILE = _tmpDirR / 'intake-proc-stats.json'

s = AvitoScannerV2(None)
s.seen = set()
_stats = robust_stats([100000] * 12)    # медиана 100k (заглушка)
# конфиг с 8 ГБ имитирует «нет в базе цен» (рынок None)
s._market_for = lambda cfg, comps: ((None, 'none') if cfg.ram == 8 else (_stats, 'db'))
s._db_stat = lambda cfg: None           # → выкуп = медиана×BUYOUT_FACTOR
s._start_browser = lambda: None
s._warmup = lambda: None
s._close = lambda: None
s._save_seen = lambda: None

_deep = {
    'deal':     {'is_private': True,  'seller_type': 'Частное лицо', 'seller_reviews': 3,
                 'location': 'Москва', 'desc_text': 'идеальное состояние, акб 100%, коробка, чек'},
    'reseller': {'is_private': False, 'seller_type': 'Магазин',      'seller_reviews': 250,
                 'location': 'Москва', 'desc_text': 'отличное состояние, полный комплект'},
    'broken':   {'is_private': True,  'seller_type': 'Частное лицо', 'seller_reviews': 1,
                 'location': 'Москва', 'desc_text': 'не включается, разбит экран'},
}
_base = {'cycles': None, 'is_urgent': False, 'specs': {}, 'price_reduced': False}

def _fake_deep(url):
    for k, v in _deep.items():
        if k in url:
            return {**_base, **v}
    return {**_base, 'is_private': True, 'seller_type': 'Частное лицо',
            'seller_reviews': 1, 'location': 'Москва', 'desc_text': 'хорошее состояние'}
s.deep_analyze = _fake_deep

_notif, _enq = [], []
s.notify = lambda c: _notif.append(c['url'])
s._enqueue_lead = lambda c, **kw: _enq.append(c['url'])

cards = [
    {'url': 'https://www.avito.ru/deal_1',     'title': 'MacBook Air 13 M2 16/512 ГБ', 'price': 75000},
    {'url': 'https://www.avito.ru/reseller_1', 'title': 'MacBook Pro 14 M3 18/512',    'price': 75000},
    {'url': 'https://www.avito.ru/broken_1',   'title': 'MacBook Air 13 M2 16/256',    'price': 70000},
    {'url': 'https://www.avito.ru/fair_1',     'title': 'MacBook Air 13 M2 16/256',    'price': 96000},
    {'url': 'https://www.avito.ru/nobase_1',   'title': 'MacBook Air 13 M1 8/256',     'price': 60000},
]
s.process_cards(cards)

check("чистая сделка → уведомление", 'https://www.avito.ru/deal_1' in _notif)
check("чистая сделка → в очередь бота", 'https://www.avito.ru/deal_1' in _enq)
check("перекуп → уведомление есть", 'https://www.avito.ru/reseller_1' in _notif)
check("перекуп → в очередь НЕ кладём", 'https://www.avito.ru/reseller_1' not in _enq)
check("дефект (не включается/разбит) → отсеян", 'https://www.avito.ru/broken_1' not in _notif)
check("не низ рынка (−4%) → отсеян", 'https://www.avito.ru/fair_1' not in _notif)
check("нет в базе → не уведомляем", 'https://www.avito.ru/nobase_1' not in _notif)
check("нет в базе → НЕ помечен seen (ловит резервный сканер)",
      clean_url('https://www.avito.ru/nobase_1') not in s.seen)
check("обработанные (кроме nobase) помечены seen",
      all(clean_url(c['url']) in s.seen for c in cards if 'nobase' not in c['url']))


# ─── 12b. GST-73: подписка «моя цена» обходит рыночный гейт ──────────────────
# fair_1 стоит 96 000 при медиане 100 000 — всего −4%, рыночный гейт его
# отбрасывает (проверено выше). Но если владелец сам сказал «беру такую
# конфигурацию до 96 000» — лот обязан прийти.
print("\n[12b] Intake: подписка владельца")
from common.subscriptions import make_subscription, match_from_config

_cfg_fair = classify('MacBook Air 13 M2 16/256', None)
_sub_fair = make_subscription(chat_id=1, model='MacBook Air 13 (2022, M2)',
                              label='M2 16/256 ГБ', match=match_from_config(_cfg_fair),
                              max_price=96000, url='u')
_subs_store = {_sub_fair['id']: _sub_fair}
_sv.load_subscriptions = lambda *a, **k: _subs_store
_recorded = []
_sv.record_hits = lambda ids, *a, **k: _recorded.append(list(ids))

s3 = AvitoScannerV2(None)
s3.__dict__.update({k: v for k, v in s.__dict__.items() if k not in ('seen', 'last_prices')})
s3.seen = set()
s3._raw_comps = lambda cfg, *a: []
_tg = []
s3._send_telegram = lambda text, log: (_tg.append(text), True)[1]
_notif3 = []
s3.notify = lambda c: _notif3.append(c['url'])

s3.process_cards([
    {'url': 'https://www.avito.ru/fair_1',   'title': 'MacBook Air 13 M2 16/256', 'price': 96000},
    {'url': 'https://www.avito.ru/broken_1', 'title': 'MacBook Air 13 M2 16/256', 'price': 70000},
])

check("подписка сработала, хотя маржа мала", any("ПО ПОДПИСКЕ" in t for t in _tg))
check("в карточке названа подписка", any("M2 16/256" in t for t in _tg))
check("в карточке есть запас до потолка", any("ниже твоего потолка" in t for t in _tg)
      or all("96 000" in t for t in _tg if "ПО ПОДПИСКЕ" in t))
check("лот по подписке не идёт вторым сообщением как сделка",
      'https://www.avito.ru/fair_1' not in _notif3)
check("срабатывание записано", _recorded and _sub_fair['id'] in _recorded[0])
check("лот по подписке помечен seen", clean_url('https://www.avito.ru/fair_1') in s3.seen)
# Гейт состояния остаётся: подписка — не повод покупать сломанное.
check("брак по подписке не присылаем",
      not any("broken_1" in t for t in _tg))


# ─── 12c. GST-74: предохранитель расхода капчи ───────────────────────────────
# Капча решается почти на каждой загрузке страницы, поэтому разгон сканера
# сразу превращается в деньги. Нужен потолок на прогон и внятный сигнал,
# когда баланс кончается (в сентябре он ушёл в минус, и всё молча встало).
print("\n[12c] Бюджет капчи и сигнал о балансе")
from scanner_v2 import CaptchaBudget, low_balance_alert

_b = CaptchaBudget(3)
check("бюджет разрешает трату, пока есть лимит", _b.allow())
for _ in range(3):
    _b.charge()
check("исчерпанный бюджет запрещает трату", not _b.allow())
check("остаток не уходит в минус", _b.left == 0)
check("нулевой лимит = выключено (без потолка)", CaptchaBudget(0).allow())

HOUR = 3600
_st = {}
check("баланс в порядке → молчим", low_balance_alert(200.0, _st, 0, threshold=50)[0] is None)
check("баланс неизвестен → молчим", low_balance_alert(None, _st, 0, threshold=50)[0] is None)

_txt, _patch = low_balance_alert(12.0, _st, 0, threshold=50)
check("баланс ниже порога → предупреждение", _txt is not None and "баланс" in _txt.lower())
check("предупреждение помечает состояние", _patch.get("low") is True)
_st.update(_patch)
check("в кулдаун не повторяем", low_balance_alert(12.0, _st, HOUR, threshold=50)[0] is None)
_txt, _patch = low_balance_alert(12.0, _st, 13 * HOUR, threshold=50)
check("после кулдауна напоминаем", _txt is not None)
_st.update(_patch)
_txt, _patch = low_balance_alert(500.0, _st, 14 * HOUR, threshold=50)
check("баланс пополнили → сообщаем", _txt is not None and "пополн" in _txt.lower())
check("флаг снят", _patch.get("low") is False)
_st.update(_patch)
check("после пополнения не спамим", low_balance_alert(500.0, _st, 15 * HOUR, threshold=50)[0] is None)
check("минусовой баланс → предупреждение",
      low_balance_alert(-0.03, {}, 0, threshold=50)[0] is not None)


# ─── 12d. GST-74: сканер в режиме ожидания ───────────────────────────────────
# Когда домашний коллектор (Mac mini + расширение) жив, серверный скан не нужен:
# он только жжёт капчу, повторяя то, что жилой IP делает бесплатно. Просыпаемся,
# только если коллектор замолчал.
print("\n[12d] Режим ожидания сканера")
from scanner_v2 import should_run_scan

MINUTE = 60
_now = 1_000_000

_ok, _why = should_run_scan(_now - 5 * MINUTE, _now, standby=True, alive_min=20)
check("коллектор жив → скан пропускаем", _ok is False)
check("причина пропуска названа", "коллектор" in _why.lower())

_ok, _why = should_run_scan(_now - 40 * MINUTE, _now, standby=True, alive_min=20)
check("коллектор замолчал → сканер просыпается", _ok is True)
check("причина пробуждения названа", _why != "")

check("коллектор не запускался ни разу → сканируем",
      should_run_scan(None, _now, standby=True, alive_min=20)[0] is True)
check("режим ожидания выключен → сканируем всегда",
      should_run_scan(_now, _now, standby=False, alive_min=20)[0] is True)
check("граница: ровно на пороге считаем живым",
      should_run_scan(_now - 20 * MINUTE, _now, standby=True, alive_min=20)[0] is False)
check("часы съехали назад → не считаем мёртвым",
      should_run_scan(_now + 5 * MINUTE, _now, standby=True, alive_min=20)[0] is False)


# ─── 13. Слияние вотчлиста при гонке с ботом ─────────────────────────────────
print("\n[13] merge_watchlist (бот добавил/удалил за прогон --watch)")
from scanner_v2 import merge_watchlist

snap = {                                                       # наш снимок после прогона
    'B': {'added_at': 't_b', 'last_alert_price': 70000, 'alerted_2wk': True},  # обновили поля
    'D': {'added_at': 't_d', 'alerted_2wk': True},             # был у нас
    'E': {'added_at': 't_e_old', 'alerted_2wk': True},         # будет пере-добавлен
}
disk13 = {                                                     # что на диске сейчас (бот менял)
    'A': {'added_at': 't_a'},                                  # мы его сняли (продан)
    'B': {'added_at': 't_b', 'last_alert_price': 80000},       # бот не трогал
    'C': {'added_at': 't_c'},                                  # бот ДОБАВИЛ ⭐
    'E': {'added_at': 't_e_new'},                              # бот пере-добавил заново
    # D бот УДАЛИЛ 👎 — его тут нет
}
fin = merge_watchlist(snap, {'A'}, disk13)
check("проданный A — убран", 'A' not in fin)
check("добавленный ботом C — сохранён", 'C' in fin)
check("удалённый ботом D — не воскрешён", 'D' not in fin)
check("наше обновление цены B перенесено", fin['B'].get('last_alert_price') == 70000)
check("наш alerted_2wk B перенесён", fin['B'].get('alerted_2wk') is True)
check("пере-добавленный E — свежий экземпляр", fin['E'].get('added_at') == 't_e_new')
check("пере-добавленный E — НЕ затёрт нашим alerted_2wk", fin['E'].get('alerted_2wk') is not True)


# ─── 14. drain_incoming (атомарный забор + дедуп intake-пачки) ────────────────
print("\n[14] drain_incoming (--intake)")
from scanner_v2 import drain_incoming
import tempfile as _tmp

_d = Path(_tmp.mkdtemp())
_miss = _d / "nope.json"
check("нет файла → ([], None)", drain_incoming(_miss) == ([], None))

_inc = _d / "incoming.json"
_inc.write_text(_json.dumps([
    {"url": "a", "price": 1}, {"url": "a", "price": 2},   # дубль url
    {"url": "b", "price": 3}, {"url": "", "price": 4},     # пустой url
    "мусор", None,                                          # не-dict
]), encoding="utf-8")
_u, _p = drain_incoming(_inc)
check("дедуп по url → 2 уникальных", [c["url"] for c in _u] == ["a", "b"])
check("исходный файл забран (переименован)", not _inc.exists() and _p.exists())

_bad = _d / "bad.json"
_bad.write_text("{не json", encoding="utf-8")
_ub, _pb = drain_incoming(_bad)
check("битый JSON → [] + proc для очистки", _ub == [] and _pb is not None)

# восстановление после падения: остаток в .processing.json подхватывается
_d2 = Path(_tmp.mkdtemp())
_inc2 = _d2 / "incoming.json"
_proc2 = _d2 / "incoming.processing.json"
_proc2.write_text(_json.dumps([{"url": "old", "price": 1}]), encoding="utf-8")   # упавший прогон
_inc2.write_text(_json.dumps([{"url": "new", "price": 2}, {"url": "old", "price": 9}]), encoding="utf-8")
_u2, _p2 = drain_incoming(_inc2)
check("остаток+свежие объединены и дедуплены", sorted(c["url"] for c in _u2) == ["new", "old"])
check("объединённая пачка зафиксирована в proc", _p2.exists())
check("proc переживёт падение (содержит обе)", sorted(c["url"] for c in _json.loads(_p2.read_text())) == ["new", "old"])
# только остаток (свежих нет) — тоже восстанавливаем
_d3 = Path(_tmp.mkdtemp())
_inc3 = _d3 / "incoming.json"
(_d3 / "incoming.processing.json").write_text(_json.dumps([{"url": "z", "price": 5}]), encoding="utf-8")
_u3, _p3 = drain_incoming(_inc3)
check("только остаток → восстановлен", [c["url"] for c in _u3] == ["z"])


# ─── 15. _build_candidate: run-путь с живыми компами ─────────────────────────
print("\n[15] _build_candidate: ветка живых компов (run-путь)")
# Покрываем единственную ветку, которой нет в [12]: comps_for возвращает НЕпустые
# живые компы (как из buckets в run()); проверяем, что свою цену исключаем и что
# исходный bucket не мутируется (lambda отдаёт копию).
s2 = AvitoScannerV2(None)
s2.seen = set()
s2._save_seen = lambda: None
s2._start_browser = lambda: None
s2._db_stat = lambda cfg: None
_stats2 = robust_stats([100000] * 12)
_recv = {}
def _mkt(cfg, comps):
    _recv['comps'] = list(comps)
    return (_stats2, 'live')
s2._market_for = _mkt
s2.deep_analyze = lambda url: {
    'cycles': None, 'is_urgent': False, 'price_reduced': False,
    'specs': {'ram': 16, 'ssd': 512, 'diagonal': 13},   # есть спеки → сработает re-classify
    'is_private': True, 'seller_type': 'Частное лицо', 'seller_reviews': 2,
    'location': 'Москва', 'desc_text': 'идеальное состояние, акб 100%'}

_L15 = {'url': 'https://www.avito.ru/run_1', 'raw_url': 'https://www.avito.ru/run_1',
        'title': 'MacBook Air 13 M2 16/512', 'snippet': '', 'price': 75000,
        'minutes_ago': 0, 'age_str': 'недавно', 'item_text': 'macbook air 13 m2 16/512'}
_cfg15 = classify(_L15['title'], {'ram': 16, 'ssd': 512})
_bucket15 = [70000, 75000, 90000, 100000, 110000]      # включает саму цену 75000
_buckets15 = {live_key(_cfg15): list(_bucket15)}
_assess15 = assess_deal(75000, _stats2, min_margin=MIN_MARGIN, scam_floor=SCAM_FLOOR)

_cand15 = s2._build_candidate(_L15, _cfg15, _stats2, 'live', _assess15,
                              comps_for=lambda c: list(_buckets15.get(live_key(c), [])))
check("кандидат построен (живой путь)", _cand15 is not None and _cand15['url'] == 'https://www.avito.ru/run_1')
check("ветка живых компов сработала", 70000 in _recv.get('comps', []))
check("свою цену из компов исключили", 75000 not in _recv.get('comps', []))
check("исходный bucket НЕ мутирован (копия)", 75000 in _buckets15[live_key(_cfg15)])
check("seen помечен до сети", 'https://www.avito.ru/run_1' in s2.seen)

# ── GST-73: непрочитанное описание доезжает до карточки честной пометкой ─────
# Сценарий с реального алерта: Avito отдал капчу, описание не прочиталось, и
# карточка сообщила «✅ явных проблем нет» по аппарату с заменой экрана.
s2b = _sv.AvitoScannerV2.__new__(_sv.AvitoScannerV2)
s2b.__dict__.update(s2.__dict__)
s2b.seen = set()
s2b.deep_analyze = lambda url: {
    'cycles': None, 'is_urgent': False, 'price_reduced': False,
    'specs': {'ram': 16, 'ssd': 512, 'diagonal': 13},
    'is_private': True, 'seller_type': 'Частное лицо', 'seller_reviews': 2,
    'location': 'Москва', 'desc_text': '', 'desc_ok': False}   # ← капча
_L15b = {**_L15, 'url': 'https://www.avito.ru/run_blind',
         'raw_url': 'https://www.avito.ru/run_blind'}
_cand15b = s2b._build_candidate(_L15b, _cfg15, _stats2, 'live', _assess15,
                                comps_for=lambda c: list(_buckets15.get(live_key(c), [])))
check("лот без описания всё же оценивается", _cand15b is not None)
_sum15b = _cand15b['condition'].summary()
check("карточка НЕ обещает «явных проблем нет»", "явных проблем нет" not in _sum15b)
check("карточка предупреждает о непрочитанном описании", "не прочитано" in _sum15b)
check("бонус за чистоту не начислен", _cand15b['condition'].score_delta == 0)


# ─── 16. run_intake: proc удаляется только при успехе ────────────────────────
print("\n[16] run_intake: удаление proc только при успехе + восстановление")
from scanner_v2 import run_intake

_d4 = Path(_tmp.mkdtemp())
_inc4 = _d4 / "incoming.json"
_proc4 = _d4 / "incoming.processing.json"

_inc4.write_text(_json.dumps([{"url": "s1", "price": 1}]), encoding="utf-8")
_got = []
_n, _ok = run_intake(_inc4, lambda u: _got.append([c["url"] for c in u]))
check("успех: пачка обработана", _n == 1 and _ok and _got == [["s1"]])
check("успех: proc удалён", not _proc4.exists())

_inc4.write_text(_json.dumps([{"url": "s2", "price": 2}]), encoding="utf-8")
def _boom(u):
    raise RuntimeError("browser fail")
_n2, _ok2 = run_intake(_inc4, _boom)
check("краш: ok=False", (not _ok2) and _n2 == 1)
check("краш: proc сохранён для повтора", _proc4.exists())

_got2 = []
_n3, _ok3 = run_intake(_inc4, lambda u: _got2.append([c["url"] for c in u]))
check("повтор: восстановил сохранённую пачку", _ok3 and _got2 == [["s2"]])
check("повтор: proc удалён после успеха", not _proc4.exists())

_n4, _ok4 = run_intake(_d4 / "none.json", lambda u: None)
check("пусто → (0, True)", _n4 == 0 and _ok4)


# ─── 17. _listing_status: active / removed / unknown ─────────────────────────
print("\n[17] _listing_status (снято vs не распарсили)")
s17 = AvitoScannerV2(None)
def _ls(html):
    s17._load_page = lambda url: html
    return s17._listing_status("u")
check("снято с публикации → removed", _ls("<html><body>Объявление снято с публикации</body></html>") == ('removed', None))
check("itemprop price → active", _ls('<html><body><span itemprop="price" content="75000">75 000 ₽</span></body></html>') == ('active', 75000))
check("фолбэк item-price → active", _ls('<html><body><div data-marker="item-price">90 000 ₽</div></body></html>') == ('active', 90000))
check("жив, но цены нет → unknown", _ls("<html><body>MacBook Air, отличное состояние</body></html>") == ('unknown', None))
check("страница не загрузилась → unknown", _ls("") == ('unknown', None))
check("'продано' в описании активного лота → НЕ removed",
      _ls('<html><body><span itemprop="price" content="80000">80 000 ₽</span>'
          '<div data-marker="item-description">комплект полный, ничего не продано отдельно</div>'
          '</body></html>') == ('active', 80000))

# ─── 18. run_watch_check: removed убираем, unknown оставляем, active триггерит ─
print("\n[18] run_watch_check (оркестрация)")
import scanner_v2 as _sv18
_wd = Path(_tmp.mkdtemp())
_wf = _wd / "watchlist.json"
_sv18.WATCHLIST_FILE = _wf
_now18 = datetime.now().isoformat()
_wf.write_text(_json.dumps({
    "https://www.avito.ru/sold": {"url": "https://www.avito.ru/sold", "title": "S", "watch_price": 80000, "added_at": _now18},
    "https://www.avito.ru/unk":  {"url": "https://www.avito.ru/unk",  "title": "U", "watch_price": 80000, "added_at": _now18},
    "https://www.avito.ru/drop": {"url": "https://www.avito.ru/drop", "title": "D", "last_alert_price": 80000, "added_at": _now18},
}, ensure_ascii=False), encoding="utf-8")

s18 = AvitoScannerV2(None)
s18._start_browser = lambda: None
s18._warmup = lambda: None
s18._close = lambda: None
s18._save_seen = lambda: None
_statuses = {"https://www.avito.ru/sold": ('removed', None),
             "https://www.avito.ru/unk": ('unknown', None),
             "https://www.avito.ru/drop": ('active', 75000)}   # −6% от 80k → drop
s18._listing_status = lambda url: _statuses[url]
_releads = []
s18._enqueue_watch_relead = lambda e, price, reason: _releads.append((e['url'], reason))
s18.run_watch_check()

_after = _json.loads(_wf.read_text(encoding="utf-8"))
check("removed → убран из вотчлиста", "https://www.avito.ru/sold" not in _after)
check("unknown → оставлен (трекинг не потерян)", "https://www.avito.ru/unk" in _after)
check("active с падением → relead", ("https://www.avito.ru/drop", "drop") in _releads)
check("unknown НЕ релиднут", not any(u == "https://www.avito.ru/unk" for u, _ in _releads))
check("drop: last_alert_price обновлён", _after["https://www.avito.ru/drop"].get("last_alert_price") == 75000)


# ─── 19. notify: тег «из браузера» для лотов от расширения ────────────────────
print("\n[19] notify: тег источника (Chrome-коллектор)")
import scanner_v2 as _svN
from common.condition import analyze_condition as _ac
_svN.TELEGRAM_URL = "http://x"          # чтобы notify не вышел рано
sN = AvitoScannerV2(None)
_cap = {}
sN._send_telegram = lambda text, log: _cap.update(text=text)
_base_c = {'kind': 'fire', 'score': 80, 'title': 'Mac mini M4 16/256', 'price': 40000,
           'median': 50000, 'p20': 45000, 'n_comps': 10, 'buyout': 40000,
           'condition': _ac("отличное состояние"), 'ram': 16, 'ssd': 256, 'diagonal': None,
           'url': 'https://www.avito.ru/x', 'age_str': '1 час', 'location': 'Москва',
           'seller_type': 'Частное лицо', 'seller_reviews': 3, 'is_private': True,
           'reseller': False, 'urgent': False}
sN.notify({**_base_c, 'source_kind': 'browser'})
check("браузерный лот → тег «из браузера»", 'из браузера' in _cap.get('text', ''))
_cap.clear()
sN.notify({**_base_c})
check("лот от VPS-сканера → без тега", 'из браузера' not in _cap.get('text', ''))


# ─── 20. modal_center (scanner) + накопитель цен коллектора ───────────────────
print("\n[20] modal_center + накопитель (коллектор)")
import statistics as _stt
from scanner_v2 import modal_center as _mc
import scanner_v2 as _svR
_skew20 = sorted([44000, 45000, 46000, 47000, 48000, 48000, 49000, 50000, 50000, 51000]
                 + [60000, 62000, 64000, 66000, 68000, 70000, 72000, 74000, 76000, 78000])
check("scanner modal_center ниже обычной медианы", _mc(_skew20) < int(_stt.median(_skew20)))
check("scanner modal_center пусто → 0", _mc([]) == 0)
_rawf = Path(_tmp.mkdtemp()) / "raw.json"
_svR.RAW_PRICES_FILE = _rawf
_svR.RAW_CAP = 5
_sA = AvitoScannerV2(None)
_sA._accumulate_raw({"k1": [40000, 41000], "k2": [50000]})            # легаси-числа
_sA._accumulate_raw({"k1": [[42000, 1000, 1], [43000, 1000, 0], [44000, 1000, None], [45000, 1000, 1]]})
_store20 = _json.loads(_rawf.read_text())
_p20 = [e[0] for e in _store20["k1"]]
check("накопитель: cap отрезает старые (последние 5)", _p20 == [41000, 42000, 43000, 44000, 45000])
check("накопитель: записи нормализованы [цена,ts,мск]", all(isinstance(e, list) and len(e) == 3 for e in _store20["k1"]))
check("накопитель: москва-флаг сохранён", _store20["k1"][1][2] == 1 and _store20["k1"][2][2] == 0)
check("накопитель: другой ключ сохранён", [e[0] for e in _store20["k2"]] == [50000])

from scanner_v2 import title_city
check("город из хвоста заголовка", title_city("Macbook air m1 8/256 в Казани") == "Казани")
check("двусловный город", title_city("MacBook Pro 14 M3 в Нижнем Новгороде") == "Нижнем Новгороде")
check("без города → пусто", title_city("Mac mini m4 16gb 256gb") == "")
check("«в идеальном состоянии» — не город", title_city("MacBook Air в идеальном состоянии") == "")


# ─── 21. Протухшая база → живой рынок; компы из накопителя ────────────────────
print("\n[21] _market_for: свежая/протухшая база + _raw_comps")
from scanner_v2 import db_entry_is_stale, parse_generated_at

_now21 = datetime(2026, 7, 2, 12, 0)
check("свежая запись (вчера) → не протухла",
      not db_entry_is_stale("2026-07-01 14:47", now=_now21))
check("запись 27.06 (5 дней) → не протухла (порог 7)",
      not db_entry_is_stale("2026-06-27 14:47", now=_now21))
check("ctime-формат от 26 апреля → протухла",
      db_entry_is_stale("Sun Apr 26 16:08:28 2026", now=_now21))
check("мусорная дата → протухла (перестраховка)",
      db_entry_is_stale("когда-то", now=_now21))
check("нет даты → протухла", db_entry_is_stale(None, now=_now21))

s21 = AvitoScannerV2(None)
_cfg21 = classify("MacBook Air 13 M2", {'ram': 16, 'ssd': 512})
_comps21 = [80000, 81000, 82000, 83000, 84000, 85000, 86000, 87000]   # 8 живых цен

# свежая база → 'db' даже при живых компах
s21.prices_by_livekey = {live_key(_cfg21): {
    'median_price': 100000, 'min_price': 90000, 'max_price': 110000,
    'samples_count': 30, 'updated_at': datetime.now().strftime("%Y-%m-%d %H:%M")}}
_m, _src = s21._market_for(_cfg21, list(_comps21))
check("свежая база побеждает живые компы", _src == 'db' and _m.median == 100000)

# протухшая база + достаточные компы → 'live'
s21.prices_by_livekey[live_key(_cfg21)]['updated_at'] = "2026-01-01 10:00"
_m2, _src2 = s21._market_for(_cfg21, list(_comps21))
check("протухшая база → живой рынок", _src2 == 'live' and _m2.median < 100000)

# протухшая база + мало компов → всё же 'db' (лучше старая Москва, чем ничего)
_m3, _src3 = s21._market_for(_cfg21, [80000, 81000])
check("протухшая база + тонкие компы → только дайджест", _src3 == 'db-weak')

# ручной оверрайд не протухает: даже старый + живые компы → 'db'
s21.prices_by_livekey[live_key(_cfg21)]['manual_override'] = True
_m4, _src4 = s21._market_for(_cfg21, list(_comps21))
check("ручной оверрайд главнее живого рынка", _src4 == 'db' and _m4.median == 100000)
del s21.prices_by_livekey[live_key(_cfg21)]['manual_override']

# _raw_comps: читает накопитель по live_key
_rawf21 = Path(_tmp.mkdtemp()) / "raw21.json"
_svR.RAW_PRICES_FILE = _rawf21
_rawf21.write_text(_json.dumps({str(live_key(_cfg21)): [70000, 71000, 72000]}))
s21._raw_prices_cache = None
check("_raw_comps отдаёт цены конфига", s21._raw_comps(_cfg21) == [70000, 71000, 72000])
_cfg21b = classify("Mac mini M4", {'ram': 16, 'ssd': 256})
check("_raw_comps: нет данных → []", s21._raw_comps(_cfg21b) == [])


# ─── GST-77: индекс цен сканера по идентичности строки ───────────────────────
print("\n[22] GST-77: индекс цен по идентичности строки")
from common.price_identity import config_key
_cfgI = classify("MacBook Air 13 M2", {'ram': 16, 'ssd': 512})
check("live_key сканера совпадает с config_key", live_key(_cfgI) == config_key(_cfgI))
import scanner_v2 as _svI
_pfI = Path(_tmp.mkdtemp()) / "prices.json"
_pfI.write_text(_json.dumps({"generated_at": "2026-09-22 10:00", "stats": [
    {"model_name": "Mac Studio m1", "family": "Mac Studio", "processor": "Apple M4 Max",
     "ram": 64, "ssd": 1024, "median_price": 400000, "buyout_price": 320000,
     "min_price": 380000, "max_price": 420000, "samples_count": 7,
     "updated_at": "2026-09-20 10:00"}]}), encoding="utf-8")
_prevPF = _svI.PRICES_FILE
_svI.PRICES_FILE = _pfI
_sI = _svI.AvitoScannerV2(None)
_svI.PRICES_FILE = _prevPF
check("строка под подписью вкладки встаёт на свою конфигурацию",
      ('Mac Studio', 'M4', 'Max', None, 64, 1024) in _sI.prices_by_livekey)
check("и не выдаёт себя за M1",
      ('Mac Studio', 'M1', 'base', None, 64, 1024) not in _sI.prices_by_livekey)

# ─── 23. Intake: браузер только по необходимости ─────────────────────────────
# Каждая пачка от расширения запускала браузер и прогрев avito.ru — платная капча
# с IP датацентра, даже когда в пачке ни одного кандидата (~200 капч в сутки при
# 10–40 кандидатах). Теперь браузер поднимается при первой загрузке страницы.
print("\n[23] Intake: ленивый браузер")
import scanner_v2 as _svL

_svL.time.sleep = lambda *a, **k: None
_calls = {"start": 0, "warm": 0}

class _FakePage:
    def content(self):
        return "<html></html>"
    def wait_for_timeout(self, ms):
        pass

def _mk_lazy():
    sc = _svL.AvitoScannerV2(None)
    sc.seen = set()
    sc._market_for = lambda cfg, comps: (robust_stats([100000] * 12), 'db')
    sc._db_stat = lambda cfg: None
    sc._save_seen = lambda: None
    sc._write_proc_stats = lambda *a: None
    sc._accumulate_raw = lambda *a: None
    sc.subscriptions = {}
    def _start():
        _calls["start"] += 1
        sc.page = _FakePage()
    def _warm():
        _calls["warm"] += 1
    sc._start_browser = _start
    sc._warmup = _warm
    return sc

_scL = _mk_lazy()
_scL.process_cards([
    {'url': 'https://www.avito.ru/fair_20', 'title': 'MacBook Air 13 M2 16/256', 'price': 98000},
    {'url': 'https://www.avito.ru/junk_20', 'title': 'Чехол для MacBook', 'price': 900},
])
check("пачка без кандидатов → браузер не запускался", _calls["start"] == 0)
check("пачка без кандидатов → прогрева (капчи) не было", _calls["warm"] == 0)

_prev_nav = _svL.navigate_with_captcha
_svL.navigate_with_captcha = lambda page, url: True
_scL._load_page('https://www.avito.ru/item_1')
_scL._load_page('https://www.avito.ru/item_2')
_svL.navigate_with_captcha = _prev_nav
check("первая загрузка страницы → браузер и прогрев ровно один раз",
      _calls["start"] == 1 and _calls["warm"] == 1)

from scanner_v2 import count_captcha
check("капча считается по строкам журнала",
      count_captcha(["[ШАГ 1] ✅ RuCaptcha ответила", "🏁 Intake: карточек 3", "RuCaptcha ответила"]) == 2)


# ─── 24. Разбор DeepSeek: отсев явных проблем и подсказка в алерте ──────────
print("\n[24] Разбор DeepSeek в intake")
import json as _jA
import scanner_v2 as _svA

_svA.time.sleep = lambda *a, **k: None

def _mk_ai(ai_payload):
    sc = _svA.AvitoScannerV2(None)
    sc.seen = set()
    sc._market_for = lambda cfg, comps: (robust_stats([100000] * 12), 'db')
    sc._db_stat = lambda cfg: None
    for n in ('_start_browser', '_warmup', '_close', '_save_seen'):
        setattr(sc, n, lambda *a, **k: None)
    sc._write_proc_stats = lambda *a: None
    sc._accumulate_raw = lambda *a: None
    sc.deep_analyze = lambda url: {
        'cycles': None, 'is_urgent': False, 'specs': {}, 'price_reduced': False,
        'is_private': True, 'seller_type': 'Частное лицо', 'seller_reviews': 2,
        'location': 'Москва', 'desc_ok': True,
        'desc_text': 'Работает отлично, но попал кофе на клавиатуру месяц назад. Торг.'}
    sc.ai_call = lambda messages, max_tokens=600: _jA.dumps(ai_payload, ensure_ascii=False)
    sent = []
    sc._send_telegram = lambda text, log_msg: sent.append(text) or True
    sc._enqueue_lead = lambda c, **kw: None
    return sc, sent

_prev_tg = _svA.TELEGRAM_URL
_svA.TELEGRAM_URL = 'https://example.invalid'
_card = [{'url': 'https://www.avito.ru/ai_1', 'title': 'MacBook Air 13 M2 16/512', 'price': 70000}]

_sA, _sentA = _mk_ai({"problems": [{"kind": "liquid", "severity": "hard",
                                    "quote": "попал кофе на клавиатуру"}]})
_sA.process_cards(_card)
check("DeepSeek нашёл залитие с цитатой → лот не отправлен", _sentA == [])

_sB, _sentB = _mk_ai({"problems": [], "bargain": {"signals": ["торг"], "open_price": 60000},
                      "action": "Звонить, предложить 60 000"})
_sB.process_cards(_card)
check("чистый лот → алерт ушёл", len(_sentB) == 1)
check("в алерте блок разбора DeepSeek", _sentB and "🧠 <b>Разбор DeepSeek</b>" in _sentB[0])
check("цена предложения в блоке не испорчена заменой запятых", _sentB and "60 000 ₽" in _sentB[0])

_sC, _sentC = _mk_ai(None)
_sC.ai_call = lambda messages, max_tokens=600: None
_sC.process_cards(_card)
check("DeepSeek молчит → алерт как раньше, без блока",
      len(_sentC) == 1 and "Разбор DeepSeek" not in _sentC[0])

from common.subscriptions import make_subscription as _mkSub
_sD, _sentD = _mk_ai({"problems": [{"kind": "liquid", "severity": "hard",
                                    "quote": "попал кофе на клавиатуру"}]})
_cfgD = classify('MacBook Air 13 M2 16/512')
_subD = _mkSub(chat_id=1, model='MacBook Air 13 (2022, M2)', label='M2 16/512', match=match_from_config(_cfgD), max_price=90000)
_LD = {'url': 'https://www.avito.ru/ai_2', 'raw_url': 'https://www.avito.ru/ai_2',
       'title': 'MacBook Air 13 M2 16/512', 'price': 70000, 'age_str': 'только что'}
check("подписка: залитие по DeepSeek → разобран и отброшен",
      _sD._notify_subscription(_LD, _cfgD, [_subD]) is True and _sentD == [])

_svA.TELEGRAM_URL = _prev_tg


# ─── 25. Заработок ≥ MIN_PROFIT_RUB: быстрая продажа = P10 рынка за 7 дней ──
# Владелец: «мне нужно зарабатывать минимум 12 тр». Скидка к медиане врёт: M5
# 16/512 за 100 000 при медиане 131 000 — «−24%», но быстро продать можно только
# по нижнему краю (~109 000), заработок ~9 000.
print("\n[25] Правило заработка")
from common.market import resale_profit, fake_signals
from common.config import MIN_PROFIT_RUB
import scanner_v2 as _svP

check("порог заработка по умолчанию 12 000", MIN_PROFIT_RUB == 12000)
check("100 000 при быстрой продаже 109 000 → 9 000, покупать до 97 000, не проходит",
      resale_profit(100000, 109000, 12000) == (9000, 97000, False))
check("90 000 → 19 000, проходит", resale_profit(90000, 109000, 12000) == (19000, 97000, True))

check("фейк: «цена действительна один день»",
      any('действительна' in x for x in fake_signals('Срочная продажа! Цена действительна на один день', 104000, 109000)))
check("фейк: цена сильно ниже нижнего края (70 000 при 109 000)",
      any('ниже нижнего края' in x for x in fake_signals('MacBook Air', 70000, 109000)))
check("хорошая сделка (заработок 12–20 тыс.) фейком не считается",
      fake_signals('MacBook Air', 89000, 109000) == [])
check("обычный лот — без пометки", fake_signals('MacBook Air M5, торг', 104000, 109000) == [])

_svP.time.sleep = lambda *a, **k: None
import time as _tP
_now = _tP.time()
_cfgP = classify('MacBook Air 13 M5 16/512')
_kP = str(live_key(_cfgP))
# 7-дневный рынок: 40 цен 105–144 тыс; старые (30 дней назад) дешёвые цены не учитываются
_fresh = [[105000 + i * 1000, int(_now) - 3600, 1] for i in range(40)]
_old = [[60000, int(_now) - 30 * 86400, 0] for _ in range(40)]
_p10 = robust_stats([e[0] for e in _fresh]).p10

def _mk_profit():
    sc = _svP.AvitoScannerV2(None)
    sc.seen = set()
    sc._raw_prices_cache = {_kP: _old + _fresh}
    sc._db_stat = lambda cfg: None
    for n in ('_start_browser', '_warmup', '_close', '_save_seen'):
        setattr(sc, n, lambda *a, **k: None)
    sc._write_proc_stats = lambda *a: None
    sc._accumulate_raw = lambda *a: None
    sc.ai_call = lambda messages, max_tokens=600: None
    sc.deep_analyze = lambda url: {
        'cycles': None, 'is_urgent': False, 'specs': {}, 'price_reduced': False,
        'is_private': True, 'seller_type': 'Частное лицо', 'seller_reviews': 2,
        'location': 'Москва', 'desc_ok': True, 'desc_text': 'Отличное состояние, АКБ 100%'}
    sent, enq = [], []
    sc._send_telegram = lambda text, log_msg: sent.append(text) or True
    sc._enqueue_lead = lambda c, **kw: enq.append(c)
    return sc, sent, enq

check("быстрая продажа — P10 свежих 7 дней, старые цены не тянут вниз",
      _mk_profit()[0]._quick_sale(_cfgP, None)[0] == _p10)

_prev_tgP = _svP.TELEGRAM_URL
_svP.TELEGRAM_URL = 'https://example.invalid'
_sP, _sentP, _ = _mk_profit()
_sP.process_cards([{'url': 'https://www.avito.ru/m5_100', 'title': 'Apple macbook air 13 m5 16 512 gb', 'price': _p10 - 9000}])
check("заработок 9 000 < 12 000 → алерта нет", _sentP == [])

_sQ, _sentQ, _enqQ = _mk_profit()
_sQ.process_cards([{'url': 'https://www.avito.ru/m5_90', 'title': 'Apple macbook air 13 m5 16 512 gb', 'price': _p10 - 19000}])
_rub = lambda n: f"{n:,}".replace(',', ' ')
check("заработок 19 000 → алерт ушёл", len(_sentQ) == 1)
_txtQ = re.sub(r'<[^>]+>', '', _sentQ[0]) if _sentQ else ''
check("в алерте быстрая продажа, заработок и потолок покупки",
      f"Заработок: ~{_rub(19000)} ₽" in _txtQ
      and f"Покупать не дороже: {_rub(_p10 * 100 // 113)} ₽" in _txtQ
      and "Быстрая продажа" in _txtQ)
check("медиана в алерте — по свежим ценам, не ниже быстрой продажи",
      int(re.search(r'Медиана рынка: ([\d ]+) ₽', _txtQ).group(1).replace(' ', '')) >= _p10)
check("хорошая сделка без пометки «фейк»", 'фейк' not in _txtQ)
check("в торг уходит потолок покупки, а не старая выкуп-цель",
      _enqQ and _enqQ[0]['buyout'] == _p10 * 100 // 113)
_svP.TELEGRAM_URL = _prev_tgP


# ─── 26. Фильтр Авито из бота: каждое новое объявление (docs/avito-filter-watch.md) ─
print("\n[26] Фильтр Авито")
import scanner_v2 as _svW
from common.url_watches import make_watch as _mkW, save_watches as _saveW, load_watches as _loadW

_svW.time.sleep = lambda *a, **k: None
_CAR = "https://www.avito.ru/moskva_i_mo/avtomobili/s_probegom?f=ASgB&s=104"
_wfile = Path(_tmpR.mkdtemp()) / 'url-watches.json'
_svW.URL_WATCHES_FILE = _wfile
_wW = _mkW(chat_id=1, url=_CAR, max_price=5000000, label="Камри")
_saveW({_wW['id']: _wW}, _wfile)

def _mk_watch_scanner():
    sc = _svW.AvitoScannerV2(None)
    sc.seen = set()
    for n in ('_start_browser', '_warmup', '_close', '_save_seen'):
        setattr(sc, n, lambda *a, **k: None)
    sc._write_proc_stats = lambda *a: None
    sc._accumulate_raw = lambda *a: None
    sc._market_for = lambda cfg, comps: (None, None)
    sent = []
    sc._send_telegram = lambda text, log_msg: sent.append(text) or True
    return sc, sent

_src = _CAR.replace('s=104', 's=104&context=abc&p=1')
_cars1 = [{'url': f'https://www.avito.ru/a/{i}', 'title': f'Toyota Camry {i}', 'price': 4500000,
           'source_url': _src} for i in range(3)]
_s1, _sent1 = _mk_watch_scanner()
_s1.process_cards(_cars1)
check("первая пачка фильтра — молча (базовая линия)", _sent1 == [])
check("базовая линия отмечена на диске", _loadW(_wfile)[_wW['id']]['baseline_done'] is True)

_cars2 = [{'url': 'https://www.avito.ru/a/new', 'title': 'Toyota Camry 2019', 'price': 4400000, 'source_url': _src},
          {'url': 'https://www.avito.ru/a/expensive', 'title': 'Camry', 'price': 5900000, 'source_url': _src},
          {'url': 'https://www.avito.ru/a/0', 'title': 'Toyota Camry 0', 'price': 4500000, 'source_url': _src}]
_s2, _sent2 = _mk_watch_scanner()
_s2.process_cards(_cars2)
check("новое объявление ниже потолка — пришло одно сообщение", len(_sent2) == 1 and 'Toyota Camry 2019' in _sent2[0])
check("сообщение про машину", _sent2 and _sent2[0].startswith('🚗'))

_s3, _sent3 = _mk_watch_scanner()
_s3.process_cards([{'url': 'https://www.avito.ru/a/other', 'title': 'Toyota Camry', 'price': 1000,
                    'source_url': 'https://www.avito.ru/moskva/avtomobili?q=bmw&s=104'}])
check("машина не из фильтра — молча отброшена (как раньше)", _sent3 == [])

# бот удалил фильтр во время прогона — сканер его не воскрешает
_s4, _sent4 = _mk_watch_scanner()
_orig_send = _s4._send_telegram
def _delete_then_send(text, log_msg):
    _saveW({}, _wfile)
    return _orig_send(text, log_msg)
_s4._send_telegram = _delete_then_send
_s4.process_cards([{'url': 'https://www.avito.ru/a/late', 'title': 'Camry', 'price': 4000000, 'source_url': _src}])
check("удалённый ботом фильтр не воскрешён", _loadW(_wfile) == {})


# ─── 27. Обход цен по кнопке: карточки идут в накопитель как московские ─────
print("\n[27] Обход цен")
import scanner_v2 as _svC
_svC.time.sleep = lambda *a, **k: None
_svC.URL_WATCHES_FILE = Path(_tmpR.mkdtemp()) / 'none.json'
_CRAWL = "https://www.avito.ru/moskva_i_mo/noutbuki/noutbuki/applemacbook_air_13_2022_m2-ASgB?cd=1&f=ASgB&q=macbook"

def _mk_crawl():
    sc = _svC.AvitoScannerV2(None)
    sc.seen = set()
    sc.crawl_keys = _svC.crawl_keys_from([{"url": _CRAWL}])
    for n in ('_start_browser', '_warmup', '_close', '_save_seen'):
        setattr(sc, n, lambda *a, **k: None)
    sc._write_proc_stats = lambda *a: None
    sc._market_for = lambda cfg, comps: (None, None)
    got = {}
    sc._accumulate_raw = lambda batch: got.update(batch)
    return sc, got

_scC, _gotC = _mk_crawl()
_scC.seen.add('https://www.avito.ru/moskva/noutbuki/air_m2_seen')
_scC.process_cards([
    {'url': 'https://www.avito.ru/moskva/noutbuki/air_m2_1', 'title': 'MacBook Air 13 M2 8/256', 'price': 60000,
     'source_url': _CRAWL.replace('cd=1', 'cd=1&s=104') + '#bmcrawl'},
    {'url': 'https://www.avito.ru/moskva/noutbuki/air_m2_seen', 'title': 'MacBook Air 13 M2 8/256', 'price': 61000,
     'source_url': _CRAWL + '&s=104'},
    {'url': 'https://www.avito.ru/kazan/noutbuki/air_m2_x', 'title': 'MacBook Air 13 M2 8/256', 'price': 59000,
     'source_url': 'https://www.avito.ru/all/noutbuki?q=macbook&s=104'},
])
_entries = [e for v in _gotC.values() for e in v]
_byurl = {e[3]: e for e in _entries if len(e) > 3}
check("карточка обхода — в накопителе как московская",
      _byurl.get('https://www.avito.ru/moskva/noutbuki/air_m2_1', [0, 0, None])[2] == 1)
check("уже виденное объявление из обхода тоже идёт в накопитель",
      'https://www.avito.ru/moskva/noutbuki/air_m2_seen' in _byurl)
check("карточка из Казани — не Москва (город в ссылке объявления)",
      _byurl.get('https://www.avito.ru/kazan/noutbuki/air_m2_x', [0, 0, 'x'])[2] == 0)

# одно объявление — одна запись в накопителе: повторный обход обновляет, а не множит
_rawf27 = Path(_tmpR.mkdtemp()) / 'raw27.json'
_prevRaw = _svC.RAW_PRICES_FILE
_svC.RAW_PRICES_FILE = _rawf27
_s27 = _svC.AvitoScannerV2(None)
_k27 = "('MacBook Air', 'M2', 'base', 13, 8, 256)"
_s27._accumulate_raw({_k27: [[60000, 100, 1, 'u1']]})
_s27._accumulate_raw({_k27: [[58000, 200, 1, 'u1'], [61000, 200, 1, 'u2']]})
_st27 = _json.loads(_rawf27.read_text(encoding='utf-8'))[_k27]
check("повтор объявления обновил запись, а не добавил вторую",
      len(_st27) == 2 and [e for e in _st27 if e[3] == 'u1'][0][:2] == [58000, 200])
_s27._accumulate_raw({_k27: [[50000, 300, None]]})
check("записи без ссылки (старый формат) по-прежнему добавляются",
      len(_json.loads(_rawf27.read_text(encoding='utf-8'))[_k27]) == 3)
_svC.RAW_PRICES_FILE = _prevRaw


# ─── 28. Москва в заголовке в любом падеже; обход узнаётся по пути страницы ──
print("\n[28] Москва и обход по пути")
import scanner_v2 as _svM
check("«в Москве» — Москва", _svM.is_moscow(_svM.title_city("MacBook Air 13 M2 в Москве") or ""))
check("«Москвы» — Москва", _svM.is_moscow("Москвы"))
check("Казань — не Москва", not _svM.is_moscow(_svM.title_city("MacBook Air 13 M2 в Казани") or ""))
check("страница moskva_i_mo — московская выдача",
      _svM.is_moscow_source("https://www.avito.ru/moskva_i_mo/noutbuki/noutbuki/applemacbook_pro_16_2024-ASgB?f=X&s=104"))
check("страница moskva — московская выдача", _svM.is_moscow_source("https://www.avito.ru/moskva/noutbuki?q=macbook"))
check("вся Россия — не московская", not _svM.is_moscow_source("https://www.avito.ru/all/noutbuki?q=macbook&s=104"))
check("пустой адрес — нет", not _svM.is_moscow_source(""))


# ─── 29. Регион цены — по городу в ссылке объявления ─────────────────────────
print("\n[29] Регион по ссылке объявления")
check("moskva — Москва", _svM.listing_msk("https://www.avito.ru/moskva/noutbuki/air_m2_123") == 1)
check("Мытищи — область", _svM.listing_msk("https://www.avito.ru/mytischi/nastolnye_kompyutery/mac_mini_m4_1") == 1)
check("moskovskaya_oblast_krasnogorsk — область",
      _svM.listing_msk("https://www.avito.ru/moskovskaya_oblast_krasnogorsk/noutbuki/x_1") == 1)
check("Питер — не Москва", _svM.listing_msk("https://www.avito.ru/sankt-peterburg/noutbuki/x_1") == 0)
check("страница выдачи, а не объявление — неизвестно", _svM.listing_msk("https://www.avito.ru/moskva/noutbuki") is None)
check("не Авито — неизвестно", _svM.listing_msk("https://example.com/moskva/a/b_1") is None)
_scR, _gotR = _mk_crawl()
_scR.process_cards([
    {'url': 'https://www.avito.ru/lipetsk/noutbuki/air_m2_77', 'title': 'MacBook Air 13 M2 8/256', 'price': 52000,
     'source_url': _CRAWL + '&s=104#bmcrawl'},
])
_eR = [e for v in _gotR.values() for e in v]
check("лот с доставкой из Липецка на московской выдаче — не Москва", _eR and _eR[0][2] == 0)
check("старая запись «Москва» с питерской ссылкой исправляется при чтении",
      _svM._norm_raw_entry([70000, 100, 1, "https://www.avito.ru/sankt-peterburg/noutbuki/x_1"])[2] == 0)
check("запись без ссылки — регион как был", _svM._norm_raw_entry([70000, 100, 1])[2] == 1)


print("Проверка переоценки, региона, состояния и вилки закупки")
from common.market import tiered_resale
for price, quick, expected in [
    (35000, 44000, True), (40000, 47199, False), (40000, 47200, True),
    (40001, 47200, False), (70000, 80500, True), (70001, 80500, False),
    (120000, 135600, True), (120001, 135600, False), (200000, 224000, True),
    (200001, 224001, False), (230000, 255000, False), (230000, 257600, True)]:
    check(f"шкала {price}/{quick}", tiered_resale(price, quick)[2] == expected)
for phrase in ['только с внешним монитором', 'пятно на матрице', 'экран мерцает',
               'матрица с полосами', 'не залит, но не заряжается', 'не включается',
               'без MDM, но не работают порты', 'аккумулятор вздулся', 'зависает на яблоке',
               'MDM обход', 'iCloud не отвязан', 'нужна замена экрана', 'залил кофе']:
    check(phrase, analyze_condition(phrase).is_reject)
for phrase in ['без MDM', 'не вскрывался, в ремонте не был', 'экран без трещин',
               'вышел из iCloud', 'iCloud отвязан', 'не залит, засветов нет',
               'не ремонтировался', 'без дефектов', 'не меняли экран']:
    check(phrase, analyze_condition(phrase).is_ok)
check("восстановление очереди: цена из свежей пачки", next(c for c in _u2 if c['url']=='old')['price'] == 9)
_svP.TELEGRAM_URL = 'https://example.invalid'
sc, sent, enq = _mk_profit()
card = {'title':'MacBook Air 13 M5 16/512', 'url':'https://www.avito.ru/moskva/noutbuki/test_1122334455', 'price':105000}
sc._raw_prices_cache[_kP] += [[40000, int(_now), 0]] * 90 + [[90000, int(_now), 1, card['url']]]
check("РФ и прежняя цена самого лота не входят в P10", sc._quick_sale(_cfgP, None, card['url'])[0] == _p10)
sc.process_cards([card])
check("дорогой лот тихо", not sent)
sc.process_cards([dict(card, price=88000)])
sc.process_cards([dict(card, price=88000)])
sc.process_cards([dict(card, price=98000)])
check("снижение даёт ровно один алерт, дубль и рост молчат", len(sent) == 1)
check("тот же ID в переименованной ссылке", sc._skip_repeat(card['url'].replace('test_', 'edit_'), 98000))
check("вчера не получает бонус за свежесть", _svP.parse_age_text('вчера')[1] > 180)
_svP.TELEGRAM_URL = _prev_tgP

# ─── Итог ────────────────────────────────────────────────────────────────────
print()
if _fails:
    print(f"❌ ПРОВАЛЕНО {len(_fails)}: " + "; ".join(_fails))
    sys.exit(1)
print("✅ Все тесты прошли")
