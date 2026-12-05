#!/usr/bin/env python3
"""Офлайн-тесты внешнего сторожа (watchdog.py): свежесть базы цен и приём карточек.

Запуск:  python3 scripts/common/test_watchdog.py
"""
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # scripts/

from common.watchdog import freshest_update, problems, MAX_AGE_HOURS   # noqa: E402

_fails = []


def check(name, cond):
    print(("  ✅ " if cond else "  ❌ ") + name)
    if not cond:
        _fails.append(name)


NOW = datetime(2026, 12, 5, 12, 0)
stats = [
    {"updated_at": "2026-11-01 05:10"},
    {"updated_at": "Thu Apr 23 15:59:36 2026"},
    {"updated_at": "мусор"},
    {},
]
print("\n[1] Свежесть базы — по самой свежей строке, а не по generated_at")
check("самая свежая строка — 1 ноября", freshest_update(stats) == datetime(2026, 11, 1, 5, 10))
check("пустая база — None", freshest_update([]) is None)
check("порог 72 часа", MAX_AGE_HOURS == 72)

print("\n[2] Что считается проблемой")
p = problems(stats, intake_ok=True, now=NOW)
check("база старше 72 часов → алерт с возрастом в днях", len(p) == 1 and "34" in p[0])
fresh = [{"updated_at": "2026-12-04 05:10"}]
check("свежая база и живой приём — тишина", problems(fresh, intake_ok=True, now=NOW) == [])
p = problems(fresh, intake_ok=False, now=NOW)
check("приём карточек не отвечает → алерт", len(p) == 1 and "intake" in p[0])
check("нет ни одной даты → алерт", len(problems([{}], intake_ok=True, now=NOW)) == 1)

print()
if _fails:
    print(f"❌ ПРОВАЛЕНО {len(_fails)}: " + "; ".join(_fails))
    sys.exit(1)
print("✅ Все тесты сторожа прошли")
