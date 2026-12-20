#!/usr/bin/env python3
"""Офлайн-тесты автосинка базы из накопителя коллектора.

Запуск:  python3 scripts/price-sync/test_sync.py
"""
import sys
from pathlib import Path
from datetime import datetime

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sync_from_collector import sync_stats, _key_to_row_skeleton  # noqa: E402

_fails = []


def check(name, cond):
    print(("  ✅ " if cond else "  ❌ ") + name)
    if not cond:
        _fails.append(name)


NOW = datetime(2026, 7, 2, 12, 0)
TS = int(NOW.timestamp())
K_AIR = "('MacBook Air', 'M2', 'base', 13, 16, 512)"
K_M5 = "('MacBook Air', 'M5', 'base', 13, 16, 512)"


def row(median, updated="2026-07-01 10:00", override=False):
    r = {"model_name": "MacBook Air 13 M2", "family": "MacBook Air", "processor": "Apple M2",
         "ram": 16, "ssd": 512, "min_price": median - 10000, "max_price": median + 10000,
         "median_price": median, "buyout_price": int(median * 0.8), "samples_count": 20,
         "updated_at": updated}
    if override:
        r["manual_override"] = True
    return r


def entries(prices, msk=1, age_days=0):
    return [[p, TS - age_days * 86400, msk] for p in prices]


msk8 = entries([80000, 81000, 82000, 82000, 83000, 84000, 85000, 86000])   # модальная ~82-83к

print("[1] Иерархия доверия")
# свежая запись парсера → не трогаем
stats = [row(100000, updated="2026-07-01 10:00")]
u, i, _ = sync_stats(stats, {K_AIR: msk8}, now=NOW)
check("свежая база не тронута", u == 0 and stats[0]["median_price"] == 100000)

# протухшая → обновляем московской модальной
stats = [row(100000, updated="2026-06-20 10:00")]
u, i, ch = sync_stats(stats, {K_AIR: msk8}, now=NOW)
check("протухшая обновлена", u == 1 and 80000 <= stats[0]["median_price"] <= 86000)
check("выкуп пересчитан (×0.8, до тысячи)", stats[0]["buyout_price"] % 1000 == 0
      and abs(stats[0]["buyout_price"] - stats[0]["median_price"] * 0.8) < 1000)
check("updated_at освежён (синк защитит от повтора)", stats[0]["updated_at"].startswith("2026-07-02"))
check("помечена collector_synced", stats[0].get("collector_synced") is True)

# оверрайд → неприкосновенен даже протухший
stats = [row(50000, updated="2026-01-01 10:00", override=True)]
u, i, _ = sync_stats(stats, {K_AIR: msk8}, now=NOW)
check("оверрайд не тронут", u == 0 and stats[0]["median_price"] == 50000)

print("[1b] GST-72: min/max пересчитываются вместе с медианой (regression)")
# Реальный прод-баг: старая строка min=144000 max=158490, свежая коллекторная
# выборка модальная сильно выше старого max → median_price оказывался БОЛЬШЕ
# max_price (структурно невозможно для настоящей медианы).
stats = [row(150000, updated="2026-06-01 10:00")]  # старые min=140000 max=160000
high_prices = entries([180000, 182000, 185000, 187000, 188000, 190000, 191000, 192000], msk=1)
u, i, ch = sync_stats(stats, {K_AIR: high_prices}, now=NOW)
check("обновилось (в пределах предохранителя)", u == 1)
check("min_price <= median_price <= max_price после синка",
      stats[0]["min_price"] <= stats[0]["median_price"] <= stats[0]["max_price"])
check("max_price реально пересчитан из новой выборки", stats[0]["max_price"] >= 190000)

print("\n[2] Выборки и пороги")
# мало Москвы, мало России → пропуск
stats = [row(100000, updated="2026-06-01 10:00")]
u, i, _ = sync_stats(stats, {K_AIR: entries([80000] * 5, msk=1)}, now=NOW)
check("данных мало → пропуск", u == 0)

# Москвы мало, России достаточно (>=10) → всероссийская
raw = {K_AIR: entries([80000, 81000, 82000], msk=1) + entries([70000] * 8, msk=0)}
stats = [row(100000, updated="2026-06-01 10:00")]
u, i, ch = sync_stats(stats, {K_AIR: raw[K_AIR]}, now=NOW)
check("фолбэк на всероссийскую выборку", u == 1 and "рф n=11" in " ".join(ch))

check("регион и объём РФ обновлены", stats[0]["market_region"] == "ru" and stats[0]["samples_count"] == 11)
# старые цены (>7 дней) выпадают
raw_old = {K_AIR: entries([80000] * 8, msk=1, age_days=8)}
stats = [row(100000, updated="2026-06-01 10:00")]
u, i, _ = sync_stats(stats, raw_old, now=NOW)
check("цены старше 7 дней не считаются", u == 0)

# легаси-числа (без ts/города) считаются свежими всероссийскими
stats = [row(100000, updated="2026-06-01 10:00")]
u, i, _ = sync_stats(stats, {K_AIR: [80000] * 12}, now=NOW)
check("легаси-формат работает как всероссийский", u == 1)

print("\n[3] Предохранитель отклонения")
stats = [row(200000, updated="2026-06-01 10:00")]           # 200к → 82к = −59%
u, i, ch = sync_stats(stats, {K_AIR: msk8}, now=NOW)
check("аномальное отклонение >40% → пропуск", u == 0 and any("отклонение" in c for c in ch))

print("\n[4] Вставка новых конфигов (Air M5)")
stats = []
u, i, ch = sync_stats(stats, {K_M5: entries([89000, 89490, 90000, 88990, 91000, 88000, 92000, 89900], msk=1)}, now=NOW)
check("новый конфиг вставлен (мск n=8)", i == 1 and len(stats) == 1)
check("имя синтезировано", stats[0]["model_name"] == "MacBook Air 13 M5")
check("процессор/ram/ssd", stats[0]["processor"] == "Apple M5" and stats[0]["ram"] == 16 and stats[0]["ssd"] == 512)

stats = []
u, i, _ = sync_stats(stats, {K_M5: entries([89000] * 7, msk=1)}, now=NOW)
check("для вставки порог строже (мск<8 → нет)", i == 0)

check("skeleton: round-trip через классификатор", _key_to_row_skeleton(K_M5) is not None)
check("skeleton: мусорный ключ → None", _key_to_row_skeleton("не ключ") is None)

# ─── GST-74: сильная московская выборка перебивает свежую запись парсера ─────
# Домашний Mac mini с расширением собирает поток круглосуточно. Когда по конфигу
# накопилось много ИМЕННО московских цен, они сегодняшние, а записи парсера может
# быть трое суток — на движущемся рынке живые данные честнее.
print("\n[5] Сильная московская выборка против свежей базы")
msk20 = entries([80000 + i * 500 for i in range(20)], msk=1)
msk20 += entries([82000, 82000, 82000], msk=1)          # выраженная мода ~82к

stats = [row(90000, updated="2026-07-01 10:00")]         # свежая запись парсера
u, i, ch = sync_stats(stats, {K_AIR: msk20}, now=NOW)
check("много московских цен перебивают свежую базу", u == 1)
check("медиана взята из коллектора", 80000 <= stats[0]["median_price"] <= 86000)
check("в отчёте видно, что перебили свежую", any("свеж" in c.lower() for c in ch))

# Слабая московская выборка свежую базу НЕ трогает.
stats = [row(90000, updated="2026-07-01 10:00")]
u, i, _ = sync_stats(stats, {K_AIR: msk8}, now=NOW)
check("слабая московская выборка свежую базу не трогает",
      u == 0 and stats[0]["median_price"] == 90000)

# Всероссийская выборка НЕ имеет права перебивать свежую московскую запись:
# цены по РФ систематически ниже, иначе получим ложные «сделки».
rf30 = entries([70000 + i * 300 for i in range(30)], msk=0)
stats = [row(90000, updated="2026-07-01 10:00")]
u, i, _ = sync_stats(stats, {K_AIR: rf30}, now=NOW)
check("всероссийская выборка свежую базу не перебивает",
      u == 0 and stats[0]["median_price"] == 90000)

# Предохранитель ±40% продолжает работать и на этом пути.
stats = [row(200000, updated="2026-07-01 10:00")]
u, i, ch = sync_stats(stats, {K_AIR: msk20}, now=NOW)
check("предохранитель отклонения работает и для сильной выборки",
      u == 0 and stats[0]["median_price"] == 200000)

# Оверрайд остаётся неприкосновенным при любой выборке.
stats = [row(50000, updated="2026-07-01 10:00", override=True)]
u, i, _ = sync_stats(stats, {K_AIR: msk20}, now=NOW)
check("оверрайд сильной выборкой не перебить", u == 0 and stats[0]["median_price"] == 50000)

# ─── GST-77: идентичность строк ──────────────────────────────────────────────
print("\n[6] GST-77: синк по идентичности строки")
sk = _key_to_row_skeleton("('Mac mini', 'M4', 'Pro', None, 24, 512)")
check("новая строка: процессор с уровнем чипа", bool(sk) and sk["processor"] == "Apple M4 Pro")

# Строка парсера под подписью вкладки: «Mac Studio m1» при процессоре M4 Max.
K_STUDIO = "('Mac Studio', 'M4', 'Max', None, 64, 1024)"
studio = {"model_name": "Mac Studio m1", "family": "Mac Studio", "processor": "Apple M4 Max",
          "ram": 64, "ssd": 1024, "min_price": 380000, "max_price": 420000,
          "median_price": 400000, "buyout_price": 320000, "samples_count": 7,
          "updated_at": "2026-05-01 10:00"}   # старше 30 дней — синк её обновит
stats = [dict(studio)]
u, i, _ = sync_stats(stats, {K_STUDIO: entries([390000 + k * 1000 for k in range(8)], msk=1)}, now=NOW)
check("строку под подписью вкладки синк находит по идентичности", u == 1 and i == 0)
check("и не плодит дубль", len(stats) == 1)

print("\n[7] Регион по ссылке и клоны магазинов (Mac mini M4 16/512, декабрь 2026)")
from sync_from_collector import drop_clones  # noqa: E402
K_MINI = "('Mac mini', 'M4', 'base', None, 16, 512)"
mini_row = {"model_name": "Mac mini M4", "family": "Mac mini", "processor": "Apple M4", "ram": 16, "ssd": 512,
            "min_price": 70000, "max_price": 90000, "median_price": 80000, "buyout_price": 64000,
            "samples_count": 20, "updated_at": "2026-06-01 10:00"}
own = [[p, TS, 1, f"https://www.avito.ru/moskva/nastolnye_kompyutery/mac_mini_m4_16512_{9000 + i}"]
       for i, p in enumerate([76000, 77000, 78000, 79000, 79500, 80000, 81000, 82000])]
shop = [[88890, TS, 1, f"https://www.avito.ru/{c}/nastolnye_kompyutery/apple_mac_mini_m4_2024_16512_gb_{8000 + i}"]
        for i, c in enumerate(["moskva"] * 10 + ["engels", "tver", "kursk"] * 10)]
spb = [[60000, TS, 1, f"https://www.avito.ru/sankt-peterburg/nastolnye_kompyutery/mac_mini_{7000 + i}"] for i in range(10)]
check("клоны магазина схлопнуты в одну запись", len(drop_clones(shop)) == 1)
from scanner_v2 import _norm_raw_entry  # noqa: E402
check("из группы клонов остаётся московская копия",
      drop_clones([_norm_raw_entry(e) for e in shop[::-1]])[0][3].split("/")[3] == "moskva")
check("разные объявления по одной цене не схлопываются",
      len(drop_clones([[80000, TS, 1, "https://www.avito.ru/moskva/a/mac_mini_x_1"],
                       [80000, TS, 1, "https://www.avito.ru/moskva/a/mac_mini_y_2"]])) == 2)
stats = [dict(mini_row)]
u, i, _ = sync_stats(stats, {K_MINI: own + shop + spb}, now=NOW)
check("медиана — по московским частникам, а не по копиям магазина и Питеру",
      u == 1 and 78000 <= stats[0]["median_price"] <= 80000)
check("выкуп ниже нижней московской цены рынка", stats[0]["buyout_price"] < 76000)

print()
if _fails:
    print(f"❌ ПРОВАЛЕНО {len(_fails)}: " + "; ".join(_fails))
    sys.exit(1)
print("✅ Все тесты синка прошли")
