"use client";
import { useEffect, useState } from "react";
import { isDeviceOffer } from "@/lib/device-offer";

interface AvitoOffer {
  id: string | number;
  title: string;
  price: number;
  url: string;
  imageUrl?: string;
  status: string;
}

function Card({ offer }: { offer: AvitoOffer }) {
  const [failed, fail] = useState(false);
  const photo = offer.imageUrl && !failed;
  const air = /macbook\s*air/i.test(offer.title);
  const title = offer.title
    .replace(/macbook air/i, "MacBook Air")
    .replace(/macbook pro/i, "MacBook Pro")
    .replace(/\bm(\d)/i, "M$1");
  const config = title.match(
    /^(MacBook (?:Air|Pro) 1[3-6]) (M\d) (\d+) (\d{3,4}) (.+)$/i,
  );
  const price = new Intl.NumberFormat("ru-RU").format(offer.price);
  return (
    <article className="bm-offer">
      <a href={offer.url} target="_blank" rel="noopener noreferrer">
        <div className="bm-pic">
          <img
            loading="lazy"
            src={
              photo
                ? offer.imageUrl
                : air
                  ? "/premium/air.webp"
                  : "/premium/case.webp"
            }
            alt=""
            onError={() => fail(true)}
          />
          {!photo && <small>Пример модели · фото на Авито</small>}
        </div>
        <div className="bm-info">
          <h3>{config ? config[1] + "″ " + config[2] : title}</h3>
          {config && (
            <p>
              {config[3]} ГБ · SSD {config[4]} ГБ · {config[5]}
            </p>
          )}
          <b>{price} ₽</b>
          <span className="bm-btn">Открыть на Авито ↗</span>
        </div>
      </a>
    </article>
  );
}

export default function AvitoOffers({ limit }: { limit?: number } = {}) {
  const [offers, setOffers] = useState<AvitoOffer[]>(null);
  const [error, setError] = useState(false);
  const [attempt, retry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 12000);
    let active = true;
    fetch("/api/storefront", {
      signal: controller.signal,
    })
      .then((r) => {
        if (!r.ok) throw Error();
        return r.json();
      })
      .then((data) => {
        if (active) setOffers(data.filter(isDeviceOffer));
      })
      .catch(() => {
        if (active) setError(true);
      })
      .finally(() => clearTimeout(timeout));
    return () => {
      active = false;
      controller.abort();
      clearTimeout(timeout);
    };
  }, [attempt]);
  return (
    <div className="bm bm-stock" aria-live="polite">
      {offers?.length ? (
        <div className="bm-offers">
          {offers.slice(0, limit).map((o) => (
            <Card key={o.id} offer={o} />
          ))}
        </div>
      ) : !offers && !error ? (
        <p className="bm-loading">Загружаем предложения…</p>
      ) : (
        <div className="bm-availability">
          <img src="/premium/pro.webp" alt="" loading="lazy" />
          <div>
            <h3>
              {error
                ? "Каталог временно недоступен"
                : "На Авито пока нет объявлений"}
            </h3>
            <p>
              Напишите, какой Mac ищете и сколько хотите потратить. Расскажу,
              что есть в наличии и какие модели вам подойдут.
            </p>
            <a className="bm-link" href="https://t.me/romanmanro">
              Уточнить наличие у Романа ↗
            </a>
            {error && (
              <button
                type="button"
                className="bm-link"
                onClick={() => {
                  setError(false);
                  retry(attempt + 1);
                }}
              >
                Загрузить каталог ещё раз
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
