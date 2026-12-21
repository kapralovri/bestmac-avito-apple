import type { Metadata } from "next";
import { PremiumHome } from "@/components/Premium";

export const metadata: Metadata = {
  title: {
    absolute: "BestMac — скупка и продажа макбуков в Москве с гарантией",
  },
  description:
    "Продать или сдать макбук в Москве по цене рынка: скупка MacBook, iMac, Mac mini и Mac Studio через ИП, онлайн-калькулятор оценки, выезд на дом. Продажа б/у MacBook с гарантией 1 месяц. Офис у м. Киевская.",
  alternates: { canonical: "/" },
};

export default function HomePage() {
  return <PremiumHome />;
}
