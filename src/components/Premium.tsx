"use client";

import { useEffect, useState } from "react";
import portrait from "@/assets/about-me.png";
import { AVITO_RATING as rating, AVITO_REVIEWS } from "@/data/avito-reviews";
import { HOME_SKUPKA } from "@/data/home-skupka";
import MacStage from "./MacStage";
import AvitoOffers from "./AvitoOffers";

const telegram = "https://t.me/romanmanro";
const drawings = {
  arrow: "M4 12h16m-7-7 7 7-7 7",
  up: "M5 19 19 5M6 5h13v13",
  shield:
    "M12 2 3.8 5v6c0 5 4 9 8.2 11 4.2-2 8.2-6 8.2-11V5L12 2ZM8.5 12l2.2 2.2 4.8-5",
  scan: "M3 9V5q0-2 2-2h4m6 0h4q2 0 2 2v4m0 6v4q0 2-2 2h-4m-6 0H5q-2 0-2-2v-4m5-3 3 3 5-6",
  clock: "M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0ZM12 6v6l4 2",
  box: "M12 2 2.8 7v10l9.2 5 9.2-5V7L12 2Zm0 20V12l9.2-5M12 12 2.8 7m4.6-2.5 9.2 5v4",
  plus: "M5 12h14M12 5v14",
  plane: "M2 10.5 21 3l-3.5 18-7-5.8L17 8l-9 6z",
};
function Icon({ name }: { name: keyof typeof drawings }) {
  return (
    <svg
      aria-hidden="true"
      width="21"
      height="21"
      viewBox="0 0 24 24"
      fill={name === "plane" ? "currentColor" : "none"}
      stroke="currentColor"
      strokeWidth="1.45"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d={drawings[name]} />
    </svg>
  );
}

export function PremiumHeader({ current = "/" }) {
  const [open, setOpen] = useState(false);
  const links = [
    ["/buy", "Купить"],
    ["/sell", "Продать"],
    ["/trade-in", "Трейд-ин"],
    [current === "/" ? "#about" : "/#about", "Обо мне"],
    [current === "/" ? "#reviews" : "/#reviews", "Отзывы"],
    ["/contact", "Контакты"],
  ];
  return (
    <header
      className="bm bm-head"
      onKeyDown={(e) => {
        if (e.key === "Escape") setOpen(false);
      }}
    >
      <div className="bm-in">
        <a className="bm-logo" href="/" aria-label="BestMac — главная">
          <svg
            width="37"
            height="30"
            viewBox="0 0 40 30"
            fill="currentColor"
            aria-hidden="true"
          >
            <defs>
              <linearGradient id="bm-alloy" x2="0.35" y2="1">
                <stop stopColor="#adcaff" />
                <stop offset=".46" stopColor="#ffffff" />
                <stop offset="1" stopColor="#7197d5" />
              </linearGradient>
            </defs>
            <path
              fill="url(#bm-alloy)"
              d="M1 26 11 4h7L8 26zm11 0L22 4h7L19 26zm11 0 9-20 7 20h-7l-1.6-6-2.7 6z"
            />
          </svg>
          BestMac
        </a>
        <nav
          id="bm-menu"
          className={open ? "visible" : ""}
          onClick={() => setOpen(false)}
        >
          {links.map(([href, t]) => (
            <a
              key={t}
              href={href}
              aria-current={current === href ? "page" : undefined}
            >
              {href.endsWith("#about") && (
                <img
                  className="bm-mini"
                  src="/premium/roman.webp"
                  alt=""
                  width="24"
                  height="24"
                />
              )}
              {t}
            </a>
          ))}
        </nav>
        <a href={telegram} className="bm-message">
          <Icon name="plane" /> Telegram
        </a>
        <button
          className="bm-menu"
          aria-label="Меню"
          aria-controls="bm-menu"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          <i />
          <i />
        </button>
      </div>
    </header>
  );
}

const benefits = [
  ["shield", "Месяц гарантии", "На каждый Mac"],
  ["scan", "Диагностика", "Отчёт перед покупкой"],
  ["clock", "Оценка за 15 минут", "По фото в Telegram"],
  ["box", "Доставка по России", "Самовывоз в Москве"],
] as const;

function Showcase() {
  return (
    <div className="bm-visual">
      <div className="bm-halo" />
      <div className="bm-orbit" aria-hidden="true" />
      <svg
        className="bm-stream"
        viewBox="0 0 1250 620"
        fill="none"
        aria-hidden="true"
      >
        <defs>
          <linearGradient id="bm-light">
            <stop stopColor="#2565f6" stopOpacity="0" />
            <stop offset=".35" stopColor="#194dd4" />
            <stop offset=".77" stopColor="#689dff" />
            <stop offset="1" stopColor="#124fdf" />
          </linearGradient>
        </defs>
        {Array.from({ length: 34 }, (_, i) => (
          <path
            key={i}
            d={`M0 ${460 + i * 5} C440 ${580 - i * 3} 580 ${380 + i * 6} 1250 ${55 + i * 9}`}
            stroke="url(#bm-light)"
            strokeWidth={i % 12 === 0 ? 1.4 : 0.6}
            opacity={i % 12 === 0 ? 0.58 : 0.27}
          />
        ))}
      </svg>
      <MacStage />
    </div>
  );
}
const topics = [
  {
    label: "Подбор",
    tip: "Напишите, с какими программами работаете и сколько хотите потратить. Подскажу, когда хватит Air, а когда стоит взять Pro.",
    draft: "Роман, добрый день! Помогите подобрать Mac. Планирую работать в ",
  },
  {
    label: "Выкуп",
    tip: "Пришлите фото корпуса и снимок окна «Об этом Mac». Серийный номер можно скрыть. Назову предварительную цену за 15 минут.",
    draft: "Роман, добрый день! Хочу оценить свой Mac. Пришлю модель и фото.",
  },
  {
    label: "Трейд-ин",
    tip: "Расскажите, какой Mac у вас сейчас и чего ему не хватает. Подберу замену и посчитаю доплату с учётом обмена.",
    draft: "Роман, добрый день! Хочу обменять свой Mac. Сейчас у меня ",
  },
] as const;

function AboutRoman() {
  const [selected, setSelected] = useState(0);
  const topic = topics[selected];
  return (
    <section
      className="bm-in bm-about"
      id="about"
      aria-labelledby="about-title"
    >
      <div className="bm-portrait">
        <img
          src={portrait.src}
          alt="Роман с MacBook"
          width={portrait.width}
          height={portrait.height}
          loading="lazy"
          decoding="async"
        />
      </div>
      <div className="bm-founder">
        <span className="bm-eyebrow">Основатель BestMac</span>
        <h2 id="about-title">Роман</h2>
        <p>
          Больше 10 лет помогаю выбирать подержанную технику Apple. На встрече
          вместе проверим экран, аккумулятор и корпус выбранного Mac.
        </p>
        <div className="bm-topics" role="group" aria-label="С чем помочь">
          {topics.map(({ label }, i) => (
            <button
              key={label}
              type="button"
              aria-pressed={i === selected}
              aria-controls="bm-tip"
              onClick={() => setSelected(i)}
            >
              {label}
            </button>
          ))}
        </div>
        <p id="bm-tip" aria-live="polite">
          <span key={selected}>{topic.tip}</span>
        </p>
        <a
          className="bm-btn primary"
          href={telegram + "?text=" + encodeURIComponent(topic.draft)}
          target="_blank"
          rel="noopener noreferrer"
        >
          Написать мне в Telegram
          <span>
            <Icon name="plane" />
          </span>
        </a>
      </div>
    </section>
  );
}

function Reviews() {
  const [idx, go] = useState(0);
  const r = AVITO_REVIEWS[idx];
  return (
    <section id="reviews" className="bm-reviews bm-in">
      <div>
        <h2>Отзывы</h2>
        <a href={rating.profileUrl}>
          {rating.value} на Авито <Icon name="up" />
        </a>
      </div>
      <figure key={idx} aria-live="polite">
        <div className="bm-score" aria-label="5 из 5">
          ★★★★★
        </div>
        <blockquote>«{r.text}»</blockquote>
        <figcaption>
          {r.name} · {r.device} <span>{r.date}</span>
        </figcaption>
      </figure>
      <div className="bm-step">
        {[-1, 1].map((n) => (
          <button
            key={n}
            aria-label={n === 1 ? "Следующий отзыв" : "Предыдущий отзыв"}
            onClick={() =>
              go((idx + n + AVITO_REVIEWS.length) % AVITO_REVIEWS.length)
            }
          >
            <Icon name="arrow" />
          </button>
        ))}
      </div>
    </section>
  );
}

export function PremiumHome() {
  const [sell, setSell] = useState(false);
  useEffect(() => {
    // When coming from another page the browser can resolve the fragment
    // before fonts and the storefront above it have finished loading.
    const hash = location.hash;
    if (hash !== "#about" && hash !== "#reviews") return;
    const target = document.getElementById(hash.slice(1));
    const shop = document.getElementById("bm-shop");
    if (!target || !shop) return;

    const controller = new AbortController();
    const observer = new ResizeObserver(() => {
      if (location.hash === hash)
        target.scrollIntoView({ behavior: "instant" });
      if (!shop.querySelector(".bm-loading")) stop();
    });
    function stop() {
      controller.abort();
      observer.disconnect();
    }
    observer.observe(shop);
    for (const event of [
      "pointerdown",
      "keydown",
      "wheel",
      "touchstart",
      "hashchange",
    ]) {
      window.addEventListener(event, stop, {
        passive: true,
        signal: controller.signal,
      });
    }
    return stop;
  }, []);

  useEffect(() => {
    function navigate() {
      const hash = location.hash;
      if (["#buy", "#sell", "#skupka", "#offers"].includes(hash)) {
        setSell(hash === "#sell" || hash === "#skupka");
        document.getElementById("bm-shop")?.scrollIntoView({
          behavior: matchMedia("(prefers-reduced-motion: reduce)").matches
            ? "instant"
            : "smooth",
        });
      }
    }
    navigate();
    window.addEventListener("hashchange", navigate);
    return () => window.removeEventListener("hashchange", navigate);
  }, []);
  return (
    <main className="bm bm-main">
      <div className="bm-track">
        <section className="bm-in bm-hero">
          <div className="bm-copy">
            <a
              href="#reviews"
              className="bm-rating"
              aria-label="Отзывы на Авито"
            >
              <span aria-hidden="true">★★★★★</span>
              <strong>{rating.value}</strong> на Авито <i />{" "}
              {`${rating.count} оценки`}
            </a>
            <h1>
              Купить или
              <br />
              продать <em>Mac</em>
            </h1>
            <p>
              Проверенные Mac с гарантией на месяц.
              <br />
              Выкуп в Москве. Оценка по фото за 15 минут.
            </p>
            <div className="bm-actions">
              <a className="bm-btn primary" href="#buy">
                Купить Mac{" "}
                <span>
                  <Icon name="arrow" />
                </span>
              </a>
              <a className="bm-btn" href="#sell">
                Продать Mac{" "}
                <span>
                  <Icon name="up" />
                </span>
              </a>
            </div>
          </div>
          <Showcase />
        </section>
      </div>
      <div className="bm-in bm-benefits">
        {benefits.map(([icon, t, s]) => (
          <div key={icon}>
            <Icon name={icon} />
            <div>
              <b>{t}</b>
              <small>{s}</small>
            </div>
          </div>
        ))}
      </div>
      <section className="bm-in bm-shop" id="bm-shop">
        <div className="bm-switch">
          <a id="buy" href="#buy" aria-current={!sell}>
            Купить
          </a>
          <a id="sell" href="#sell" aria-current={sell}>
            Продать
          </a>
        </div>
        <div hidden={sell}>
          <h2>Сейчас в продаже</h2>
          <AvitoOffers limit={3} />
          <a className="bm-link" href="/buy">
            Все предложения и условия покупки <Icon name="arrow" />
          </a>
        </div>
        {sell && (
          <div className="bm-sell">
            <h2>{HOME_SKUPKA.title}</h2>
            <p>
              Пришлите модель и фото в Telegram или рассчитайте стоимость сами.
              Проверим Mac в офисе у м. Киевская или приедем к вам по Москве.
            </p>
            <div className="bm-actions">
              <a className="bm-btn primary" href="/sell">
                Калькулятор{" "}
                <span>
                  <Icon name="up" />
                </span>
              </a>
              <a className="bm-btn" href={telegram}>
                По фото{" "}
                <span>
                  <Icon name="plane" />
                </span>
              </a>
            </div>
            <details>
              <summary>Условия выкупа</summary>
              {HOME_SKUPKA.terms.map((t) => (
                <p key={t}>{t}</p>
              ))}
              <a className="bm-link" href="/sell/broken">
                Продать Mac с дефектами
              </a>
            </details>
          </div>
        )}
      </section>
      <AboutRoman />
      <Reviews />
    </main>
  );
}

export function PremiumFooter() {
  return (
    <footer className="bm bm-foot">
      <div className="bm-in">
        <div>
          <b>BestMac</b>
          <a href="/contact">Москва, ул. Дениса Давыдова, 3</a>
          <a href="tel:+79032990029">+7 903 299-00-29</a>
          <a href={telegram}>
            Написать Роману <Icon name="up" />
          </a>
        </div>
        <details className="bm-extra">
          <summary>Другие услуги и материалы</summary>
          <a href="/selection">Подбор Mac</a>
          <a href="/service">Сервис</a>
          <a href="/business">Для бизнеса</a>
          <a href="/blog">Блог</a>
          <a href="/pickup">Самовывоз</a>
          <a href="https://t.me/thebestmac_bot?start=site">
            Оценить Mac в Telegram
          </a>
        </details>
        <div>
          <small>© BestMac</small>
          <a href="/privacy">Конфиденциальность</a>
          <a href="/terms">Условия</a>
        </div>
      </div>
    </footer>
  );
}
