const address = encodeURIComponent("Москва, улица Дениса Давыдова, 3");

export default function ContactMap() {
  return (
    <div>
      <iframe
        className="w-full h-96 rounded-3xl border border-border"
        title="Офис BestMac на Яндекс Картах"
        loading="lazy"
        src={`https://yandex.ru/map-widget/v1/?text=${address}&z=16`}
        allowFullScreen
      />
      <a
        className="inline-flex mt-4 text-primary"
        href={`https://yandex.ru/maps/?text=${address}`}
        target="_blank"
        rel="noopener noreferrer"
      >
        Открыть адрес на Яндекс Картах ↗
      </a>
    </div>
  );
}
