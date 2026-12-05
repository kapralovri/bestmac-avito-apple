// Задача 1.2 постановки по сайту: страница модели — в индексе всегда, а цена
// показывается по возрасту данных: до 30 дней — как есть, 31–90 — «ориентир»,
// старше 90 — только оценка по фото. Одна дата обновления — из данных модели.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  buildSellModelPrices, buildModelFaq, freshestUpdate, medianRange, APPROX_DAYS, FRESH_DAYS,
} from '../src/lib/sell-prices.ts';

const NOW = new Date('2026-12-06T12:00:00');
const AIR = { family: 'MacBook Air', screen: 13, chip: 'M2' };
const row = (ram: number, ssd: number, n: number, upd: string, extra: Record<string, unknown> = {}) => ({
  model_name: 'MacBook Air 13 (2022, M2)', processor: 'Apple M2', ram, ssd,
  buyout_price: 50000 + ram * 1000 + ssd * 10, median_price: 62000 + ram * 1000 + ssd * 10,
  min_price: 40000, max_price: 704000, samples_count: n, updated_at: upd, ...extra,
});

test('пороги: 30 дней — свежие, 90 — ориентир', () => {
  assert.equal(FRESH_DAYS, 30);
  assert.equal(APPROX_DAYS, 90);
});

test('цена до 30 дней — как есть, без пометки', () => {
  const p = buildSellModelPrices([row(8, 256, 10, '2026-11-20 10:00')], AIR, NOW);
  assert.equal(p.reliable.length, 1);
  assert.equal(p.reliable[0].approx, false);
  assert.equal(p.approx, false);
});

test('цена 35 дней — показываем как ориентир', () => {
  const p = buildSellModelPrices([row(8, 256, 10, '2026-11-01 05:10')], AIR, NOW);
  assert.equal(p.reliable.length, 1);
  assert.equal(p.reliable[0].approx, true);
  assert.equal(p.approx, true);
});

test('цена старше 90 дней — только оценка по фото', () => {
  const p = buildSellModelPrices([row(8, 256, 10, '2026-08-01 10:00')], AIR, NOW);
  assert.equal(p.reliable.length, 0);
});

test('ручная цена владельца — не ориентир, сколько бы ей ни было', () => {
  const p = buildSellModelPrices([row(8, 256, 1, '2026-01-01 10:00', { manual_override: true })], AIR, NOW);
  assert.equal(p.reliable.length, 1);
  assert.equal(p.reliable[0].approx, false);
});

test('дата обновления — самая свежая строка модели, даже ненадёжная', () => {
  const p = buildSellModelPrices([row(8, 256, 10, '2026-11-01 05:10'), row(16, 512, 2, '2026-11-20 10:00')], AIR, NOW);
  assert.equal(p.latestUpdate, '2026-11-20 10:00');
});

test('FAQ с ориентиром не обещает «за последние 30 дней»', () => {
  const p = buildSellModelPrices([row(8, 256, 10, '2026-11-01 05:10'), row(16, 512, 9, '2026-11-01 05:10')], AIR, NOW);
  const text = buildModelFaq('MacBook Air 13 M2', p).map((f) => f.answer).join(' ');
  assert.ok(!text.includes('за последние 30 дней'), text);
  assert.ok(text.includes('ориентир'), text);
});

test('FAQ со свежими ценами — как раньше', () => {
  const p = buildSellModelPrices([row(8, 256, 10, '2026-11-20 10:00')], AIR, NOW);
  const text = buildModelFaq('MacBook Air 13 M2', p).map((f) => f.answer).join(' ');
  assert.ok(text.includes('за последние 30 дней'), text);
});

test('самая свежая дата по всей базе — для /ceny вместо даты генерации', () => {
  assert.equal(freshestUpdate([{ updated_at: '2026-11-01 05:10' }, { updated_at: 'Thu Apr 23 15:59:36 2026' },
                               { updated_at: 'мусор' }, {}] as never), '2026-11-01 05:10');
  assert.equal(freshestUpdate([] as never), null);
});

test('диапазон «от–до» — по медианам конфигураций, без одиночных выбросов', () => {
  assert.deepEqual(medianRange([62000, 75000, 0, 98000]), { from: 62000, to: 98000 });
  assert.deepEqual(medianRange([]), { from: 0, to: 0 });
});
