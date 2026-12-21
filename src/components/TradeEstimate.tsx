"use client";
import { useState } from "react";
import { TRADE_IN_BONUS_PERCENT } from "@/data/trade-in";

export default function TradeEstimate() {
  const [value, setValue] = useState(60000);
  const bonus = TRADE_IN_BONUS_PERCENT;
  if (!bonus) return null;
  const rub = (n: number) => n.toLocaleString("ru-RU") + " ₽";
  return (
    <section className="pm-estimate">
      <div>
        <label htmlFor="offer-value">Пример расчёта</label>
        <p>
          Цена выкупа <b>{rub(value)}</b>
        </p>
        <input
          id="offer-value"
          type="range"
          min="5000"
          max="350000"
          step="1000"
          aria-label="Пример цены выкупа в рублях"
          value={value}
          onChange={(e) => setValue(e.target.valueAsNumber)}
        />
      </div>
      <div>
        <span>В зачёт покупки с бонусом {bonus}%</span>
        <output htmlFor="offer-value">
          {rub(value + Math.round((value * bonus) / 100))}
        </output>
      </div>
    </section>
  );
}
