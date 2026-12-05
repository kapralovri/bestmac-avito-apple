#!/usr/bin/env python3
"""
Внешний сторож: раз в день с GitHub Actions проверяет, что база цен свежая и
приём карточек на VPS отвечает. Пишет в Telegram, если нет.

Зачем отдельно от VPS: в ноябре 2026 VPS погиб при атаке на хостинг, и вместе
с ним замолчал его собственный дохлый-выключатель. Цены простояли месяц, и
никто не узнал. Сторож живёт на GitHub и не зависит ни от VPS, ни от парсера.

Свежесть — по самой свежей строке базы (updated_at), а не по generated_at:
синк коллектора обновляет строки, но не generated_at.

Только stdlib. Запуск:  python3 scripts/common/watchdog.py
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Optional

MAX_AGE_HOURS = 72
PRICES_FILE = Path(os.environ.get('PRICES_FILE_PATH', 'public/data/avito-prices.json'))
INTAKE_HEALTH_URL = os.environ.get('INTAKE_HEALTH_URL', 'https://intake.bestmac.ru/')

_FORMATS = ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%a %b %d %H:%M:%S %Y")


def _parse(s) -> Optional[datetime]:
    for fmt in _FORMATS:
        try:
            return datetime.strptime(str(s).strip(), fmt)
        except (ValueError, TypeError):
            continue
    return None


def freshest_update(stats: list) -> Optional[datetime]:
    dates = [d for d in (_parse(r.get('updated_at')) for r in stats if isinstance(r, dict)) if d]
    return max(dates) if dates else None


def problems(stats: list, *, intake_ok: bool, now: datetime) -> list:
    out = []
    last = freshest_update(stats)
    if last is None:
        out.append("в базе цен нет ни одной строки с датой обновления")
    else:
        age_h = (now - last).total_seconds() / 3600
        if age_h > MAX_AGE_HOURS:
            out.append(f"база цен не обновлялась {int(age_h // 24)} дн. "
                       f"(последняя строка — {last:%d.%m %H:%M}). Проверьте домашний "
                       f"коллектор и синк на VPS (bestmac-sync.timer)")
    if not intake_ok:
        out.append(f"приём карточек не отвечает ({INTAKE_HEALTH_URL}) — VPS или "
                   f"bestmac-intake лежит, intake не принимает карточки от расширения")
    return out


def _intake_ok() -> bool:
    try:
        with urllib.request.urlopen(INTAKE_HEALTH_URL, timeout=20) as r:
            return json.loads(r.read() or b'{}').get('ok') is True
    except Exception:  # noqa: BLE001 — любая ошибка = не отвечает
        return False


def _send(text: str) -> None:
    url = os.environ.get('TELEGRAM_NOTIFY_URL')
    if not url:
        print("TELEGRAM_NOTIFY_URL не задан — алерт только в лог")
        return
    req = urllib.request.Request(url, data=json.dumps({"text": text}).encode('utf-8'),
                                 headers={'content-type': 'application/json'})
    try:
        urllib.request.urlopen(req, timeout=20).read()
    except Exception as e:  # noqa: BLE001
        print(f"Telegram не ответил: {e}")


def main() -> int:
    try:
        stats = json.loads(PRICES_FILE.read_text(encoding='utf-8')).get('stats') or []
    except (OSError, ValueError):
        stats = []
    found = problems(stats, intake_ok=_intake_ok(), now=datetime.now())
    if not found:
        print("✅ База свежая, приём карточек отвечает")
        return 0
    text = "🚨 Сторож BestMac:\n" + "\n".join(f"• {p}" for p in found)
    print(text)
    _send(text)
    return 1


if __name__ == '__main__':
    sys.exit(main())
