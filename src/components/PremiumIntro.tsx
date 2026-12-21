import type { ReactNode } from "react";
import portrait from "@/assets/about-me.png";

interface IntroProps {
  title: string;
  accent: string;
  children: ReactNode;
  art?: "case" | "wave" | "roman" | "laptop" | "keys";
  actions?: ReactNode;
}
export default function PremiumIntro({
  title,
  accent,
  children,
  art = "wave",
  actions,
}: IntroProps) {
  return (
    <section className={"pm-intro pm-" + art}>
      <div>
        <h1>
          {title} <em>{accent}</em>
        </h1>
        <p>{children}</p>
        {actions && <div className="pm-actions">{actions}</div>}
      </div>
      {art === "roman" && (
        <img
          src={portrait.src}
          width={portrait.width}
          height={portrait.height}
          alt="Роман, основатель BestMac"
        />
      )}
    </section>
  );
}
