export type CloudAmounts = { currency: string; cost: string; credits: string; total: string };
export type CloudRow = CloudAmounts & { project: string; service: string; sku: string; cost_type: string };
export type CloudReport = {
  status: "ok" | "not_configured" | "unavailable";
  month: string;
  months: string[];
  last_export: string | null;
  currencies: CloudAmounts[];
  rows: CloudRow[];
  history: (CloudAmounts & { month: string })[];
};

const two = (n: number) => String(n).padStart(2, "0");

/** ``YYYY-MM`` of the month before ``now``. */
export const previousMonth = (now = new Date()) => {
  const date = new Date(now.getFullYear(), now.getMonth() - 1, 1);
  return `${date.getFullYear()}-${two(date.getMonth() + 1)}`;
};

export const monthBounds = (month: string) => {
  const [year, number] = month.split("-").map(Number);
  return { from: `${month}-01`, to: `${month}-${two(new Date(year, number, 0).getDate())}` };
};

export const monthLabel = (month: string) => {
  const [year, number] = month.split("-").map(Number);
  return new Date(year, number - 1, 1).toLocaleDateString("pl", { month: "long", year: "numeric" });
};

/** At least two decimals; more only for amounts below a grosz/cent, so they do not read as zero. */
export const amount = (value: string | number, currency: string) =>
  `${Number(value).toLocaleString("pl", { minimumFractionDigits: 2, maximumFractionDigits: 4 })} ${currency}`;
