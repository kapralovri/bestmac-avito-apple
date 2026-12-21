export function isDeviceOffer(offer: {
  status: string;
  title: string;
  url: string;
}) {
  return (
    offer?.status === "active" &&
    /^https:\/\/(?:www\.|m\.)?avito\.ru\//i.test(offer.url) &&
    !/\/predlozheniya_uslug\//i.test(offer.url) &&
    !/(?:^|[^а-яё])(?:выкуп|скуп|куплю|скупаю|выкупаю)/i.test(offer.title)
  );
}
