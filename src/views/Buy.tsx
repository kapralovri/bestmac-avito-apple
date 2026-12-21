"use client";

import PremiumIntro from "@/components/PremiumIntro";

import Link from "next/link";
import AvitoOffers from "@/components/AvitoOffers";

import FAQ from "@/components/FAQ";
import Breadcrumbs from "@/components/Breadcrumbs";
import { faqData } from "@/lib/schema";

const Buy = () => {
  const breadcrumbItems = [
    { name: "Главная", url: "/" },
    { name: "В продаже", url: "/buy" }
  ];



  return (
    <div className="min-h-screen bg-background text-foreground">
      <main className="bm bm-in bm-buy">
        <Breadcrumbs items={breadcrumbItems} />
        <section>
          <PremiumIntro title="Mac" accent="в продаже" actions={<Link href="/trade-in">Обменять свой Mac ↗</Link>}>
            Гарантия 1 месяц. Проверка при встрече в Москве или доставка по России.
          </PremiumIntro>
          <AvitoOffers />
        </section>


        
        <FAQ items={faqData.buy} title="Вопросы о покупке" />
      </main>
    </div>
  );
};

export default Buy;
