// Weeks of the meal plan: ISO dates, Monday first. UTC arithmetic, so DST never shifts a day.

const iso = (date: Date) => date.toISOString().slice(0, 10);

export const addDays = (day: string, count: number) => {
  const date = new Date(`${day}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + count);
  return iso(date);
};

/** Monday of the week of `day`; today's week when `day` is missing or not a date. */
export const mondayOf = (day: string | null, now: Date = new Date()) => {
  const valid = day && /^\d{4}-\d{2}-\d{2}$/.test(day) && !Number.isNaN(Date.parse(day));
  const base = valid ? day : iso(new Date(Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())));
  return addDays(base, -((new Date(`${base}T00:00:00Z`).getUTCDay() + 6) % 7));
};

const short = (day: string) => `${day.slice(8, 10)}.${day.slice(5, 7)}`;

export const dayLabel = (day: string) =>
  `${["nd", "pn", "wt", "śr", "cz", "pt", "so"][new Date(`${day}T00:00:00Z`).getUTCDay()]} ${short(day)}`;

export const weekLabel = (monday: string) => `${short(monday)} – ${short(addDays(monday, 6))}.${monday.slice(0, 4)}`;
