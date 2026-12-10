const LABELS: Record<string, { en: string; ar: string }> = {
  greeting_delay: { en: "Greeting Delay", ar: "تأخر الترحيب" },
  no_service_attention: { en: "No Service Attention", ar: "لم تُرصد متابعة خدمة" },
  overstay: { en: "Table Overstay", ar: "تجاوز مدة الجلوس" },
};
/** Never shows a raw backend name, including for types added later. */
export const alertLabel = (type: string, lang: "en" | "ar") => (LABELS[type] ?? { en: "Service Alert", ar: "تنبيه خدمة" })[lang];
