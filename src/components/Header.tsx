"use client";
import { usePathname } from "next/navigation";
import { PremiumHeader } from "./Premium";

export default function Header() {
  const path = usePathname();
  return <PremiumHeader key={path} current={path} />;
}
