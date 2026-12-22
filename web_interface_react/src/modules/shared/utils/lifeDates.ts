// Birth and death dates of a person as stored by the backend: "1946", "1946-06", "1946-06-14"; "-0100" = BCE.

const MONTHS = ["stycznia", "lutego", "marca", "kwietnia", "maja", "czerwca", "lipca", "sierpnia", "września", "października", "listopada", "grudnia"];
const MONTH_NAMES = ["styczeń", "luty", "marzec", "kwiecień", "maj", "czerwiec", "lipiec", "sierpień", "wrzesień", "październik", "listopad", "grudzień"];
// Without a death date, an older birth does not mean the person is alive - show no age then.
const MAX_LIVING_AGE = 110;

interface LifeDate {
  year: number;
  month?: number;
  day?: number;
}

const parse = (value?: string | null): LifeDate | null => {
  const match = /^(-?)(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$/.exec(value ?? "");
  if (!match) return null;
  return {
    year: (match[1] ? -1 : 1) * Number(match[2]),
    month: match[3] ? Number(match[3]) : undefined,
    day: match[4] ? Number(match[4]) : undefined,
  };
};

export const formatLifeDate = (value: string): string => {
  const date = parse(value);
  if (!date) return value;
  const year = date.year < 0 ? `${-date.year} p.n.e.` : String(date.year);
  if (!date.month) return year;
  if (!date.day) return `${MONTH_NAMES[date.month - 1]} ${year}`;
  return `${date.day} ${MONTHS[date.month - 1]} ${year}`;
};

// Completed years; "ok. " when either date lacks the month or day needed to be exact.
const age = (birth: LifeDate, end: LifeDate): string => {
  // There is no year zero between 1 BCE and 1 CE.
  let years = end.year - birth.year - (birth.year < 0 && end.year > 0 ? 1 : 0);
  let exact = !!(birth.month && end.month);
  if (birth.month && end.month) {
    if (end.month < birth.month) years -= 1;
    else if (end.month === birth.month) {
      if (birth.day && end.day) years -= end.day < birth.day ? 1 : 0;
      else exact = false;
    }
  }
  const last = years % 10;
  const lastTwo = years % 100;
  const unit = years === 1 ? "rok" : last >= 2 && last <= 4 && (lastTwo < 12 || lastTwo > 14) ? "lata" : "lat";
  return `${exact ? "" : "ok. "}${years} ${unit}`;
};

export const describeLifeDates = (birthDate?: string | null, deathDate?: string | null, today: Date = new Date()): string => {
  const birth = parse(birthDate);
  const death = parse(deathDate);
  const parts: string[] = [];
  if (birthDate) parts.push(`ur. ${formatLifeDate(birthDate)}`);
  if (deathDate) parts.push(`zm. ${formatLifeDate(deathDate)}`);
  let text = parts.join(" · ");
  if (birth && (death || today.getFullYear() - birth.year <= MAX_LIVING_AGE)) {
    const end = death ?? { year: today.getFullYear(), month: today.getMonth() + 1, day: today.getDate() };
    text += ` (${age(birth, end)})`;
  }
  return text;
};
