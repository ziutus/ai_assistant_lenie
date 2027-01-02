// Weeks of the meal plan: ISO dates, Monday first. UTC arithmetic, so DST never shifts a day.

const iso = (date: Date) => date.toISOString().slice(0, 10);

export const addDays = (day: string, count: number) => {
  const date = new Date(`${day}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + count);
  return iso(date);
};

/** Today on the user's calendar (not the UTC day). */
export const todayIso = (now: Date = new Date()) => iso(new Date(Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())));

/** Monday of the week of `day`; today's week when `day` is missing or not a date. */
export const mondayOf = (day: string | null, now: Date = new Date()) => {
  const valid = day && /^\d{4}-\d{2}-\d{2}$/.test(day) && !Number.isNaN(Date.parse(day));
  const base = valid ? day : todayIso(now);
  return addDays(base, -((new Date(`${base}T00:00:00Z`).getUTCDay() + 6) % 7));
};

const short = (day: string) => `${day.slice(8, 10)}.${day.slice(5, 7)}`;

export const dayLabel = (day: string) =>
  `${["nd", "pn", "wt", "śr", "cz", "pt", "so"][new Date(`${day}T00:00:00Z`).getUTCDay()]} ${short(day)}`;

/** "28.12 – 03.01.2027": the year is the Sunday's, also for a week that crosses New Year. */
export const weekLabel = (monday: string) => {
  const sunday = addDays(monday, 6);
  return `${short(monday)} – ${short(sunday)}.${sunday.slice(0, 4)}`;
};
