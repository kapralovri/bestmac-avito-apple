import { test } from "node:test";
import assert from "node:assert/strict";
import { isDeviceOffer } from "../src/lib/device-offer.ts";
test("В каталоге остаются активные товары, без заявок на выкуп и услуг", () => {
  const item = {
    status: "active",
    url: "https://www.avito.ru/moskva/noutbuki/macbook",
    title: "Macbook air 13 m5 16 512 silver",
  };
  assert.ok(isDeviceOffer(item));
  assert.ok(
    !isDeviceOffer({
      ...item,
      title: "Адекватный выкуп ноутбуков apple и iMac",
    }),
  );
  assert.ok(
    !isDeviceOffer({
      ...item,
      url: "https://www.avito.ru/moskva/predlozheniya_uslug/mac",
    }),
  );
  assert.ok(!isDeviceOffer({ ...item, status: "closed" }));
});
