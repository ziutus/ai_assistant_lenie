export interface ProblemIssue {
  section: string;
  reason: string;
  fragment: number | null;
  usage_log_id: number | null;
  rejected_count: number;
  rejected: { why: string; date_text: string; quote: string }[];
}

export interface ChapterProblem {
  position: number;
  summary: string;
  model?: string;
  issues?: ProblemIssue[];
  /** `describeRequestError().details` of a failed request. */
  technical?: string;
}

export const chapterName = (position: number) => (position === 0 ? "Cały tekst" : `Rozdział ${position}`);

export const issueText = (issue: ProblemIssue) => (
  `${issue.section}${issue.fragment ? `, fragment ${issue.fragment}` : ""}: ${issue.reason}`
  + (issue.rejected_count ? ` (${issue.rejected_count})` : "")
);

/** Entries the model dated in a way the backend cannot read come back the same on a retry. */
export const onlyUnreadDates = (problems: ChapterProblem[]) => problems.every((problem) => (
  (problem.issues?.length ?? 0) > 0 && problem.issues!.every((issue) => (
    issue.rejected_count > 0 && issue.rejected.every((entry) => entry.why === "nierozpoznana data")
  ))
));

/** Plain text for a coding agent: what ran, what failed and where the stored model answer is. No API key. */
export function problemReport({ operation, docId, apiUrl, note, problems, now }: {
  operation: string; docId: string; apiUrl: string; note: string; problems: ChapterProblem[]; now: Date;
}): string {
  const lines = [
    `Lenie — problemy: ${operation}`,
    `Dokument: ${docId} (${window.location.origin}/ner/${docId})`,
    `API: ${apiUrl}`,
    `Czas: ${now.toISOString()}`,
    `Wynik: ${note}`,
  ];
  for (const problem of problems) {
    lines.push("", `${chapterName(problem.position)} — ${problem.summary}`);
    if (problem.model) lines.push(`  model: ${problem.model}`);
    for (const issue of problem.issues ?? []) {
      lines.push(`  - ${issueText(issue)}`);
      for (const entry of issue.rejected) {
        lines.push(`      [${entry.why}] data: "${entry.date_text}", cytat: "${entry.quote}"`);
      }
      if (issue.usage_log_id) {
        lines.push(`      zapytanie i odpowiedź modelu: GET ${apiUrl}/llm_usage/${issue.usage_log_id}/payload`);
      }
    }
    if (problem.technical) lines.push(...problem.technical.split("\n").map((line) => `  ${line}`));
  }
  return lines.join("\n");
}
