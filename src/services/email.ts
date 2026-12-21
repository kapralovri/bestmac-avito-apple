"use server";

// Keep the mailbox and FormSubmit response out of the browser bundle.
const recipient = process.env.BESTMAC_FORM_RECIPIENT || "kapralovri@gmail.com";
const fields = {
  contact: ["name", "phone", "email", "subject", "message", "preferredContact"],
  selection: [
    "purpose",
    "devices",
    "features",
    "timeline",
    "phone",
    "additional",
    "budget",
  ],
};

export async function sendEmail(data: Record<string, unknown>) {
  const form = data?.form;
  if (form !== "contact" && form !== "selection")
    throw new Error("Invalid form");
  const body: Record<string, string | number> = { form };
  for (const key of fields[form]) {
    const value = data[key];
    if (typeof value === "string" && value.length <= 12000)
      body[key] = value.trim();
    else if (
      key === "budget" &&
      typeof value === "number" &&
      Number.isFinite(value)
    )
      body[key] = value;
    else if (value != null) throw new Error("Invalid form field");
  }
  if (!body.phone) throw new Error("Phone required");

  const response = await fetch("https://formsubmit.co/ajax/" + recipient, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(15000),
  });
  if (!response.ok || String((await response.json()).success) === "false") {
    throw new Error("Delivery failed");
  }
}
