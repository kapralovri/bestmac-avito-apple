import { isDeviceOffer } from "@/lib/device-offer";

// Return only fields used in the public catalogue, including on preview domains.
export async function GET() {
  try {
    const response = await fetch("https://bestmac-avito-back.vercel.app/api/items", {
      next: { revalidate: 60 },
      signal: AbortSignal.timeout(9000),
    });
    if (!response.ok) throw new Error("Avito unavailable");
    const items = await response.json();
    return Response.json(items.filter(isDeviceOffer).map(
      ({ id, title, price, url, imageUrl, status }) => ({ id, title, price, url, imageUrl, status })
    ));
  } catch {
    return Response.json({ error: "Каталог временно недоступен" }, { status: 502 });
  }
}
