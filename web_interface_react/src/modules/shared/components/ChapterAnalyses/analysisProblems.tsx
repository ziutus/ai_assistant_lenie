import React from "react";
import { copyText } from "../../utils/copyText";
import { chapterName, issueText, onlyUnreadDates, type ChapterProblem } from "./problemReport";

/** Problems of the last analysis run: what failed per chapter, a copyable report and a retry of those chapters. */
const AnalysisProblems = ({ problems, report, disabled, onRetry }: {
  problems: ChapterProblem[]; report: string; disabled: boolean; onRetry: () => void;
}) => {
  const [copied, setCopied] = React.useState<boolean | null>(null);
  React.useEffect(() => { setCopied(null); }, [report]);
  return (
    <section aria-label="Problemy analizy" style={{ border: "1px solid #d97706", borderRadius: "6px",
      background: "#fffbeb", padding: "8px 10px", margin: "4px 0", fontSize: "0.85em" }}>
      <strong>Problemy ({problems.length})</strong>
      <ul style={{ margin: "4px 0 8px", paddingLeft: "18px", maxHeight: "260px", overflowY: "auto" }}>
        {problems.map((problem) => (
          <li key={problem.position}>
            {chapterName(problem.position)}: {problem.summary}
            {(problem.issues?.length ?? 0) > 0 && (
              <ul>
                {problem.issues!.map((issue, index) => (
                  <li key={index}>
                    {issueText(issue)}
                    {issue.rejected.length > 0 && (
                      <> — {issue.rejected.map((entry) => `${entry.why}: „${entry.date_text}”`).join("; ")}</>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ul>
      {onlyUnreadDates(problems) && (
        <p style={{ margin: "0 0 8px" }}>
          Model podał daty, których Lenie nie umie odczytać. Ponowienie zwykle da ten sam wynik.
        </p>
      )}
      <button type="button" className="button" disabled={disabled} onClick={onRetry}
        title="Uruchamia tę samą analizę tylko dla rozdziałów z listy (możliwy koszt modelu)">
        Ponów problematyczne ({problems.length})
      </button>{" "}
      <button type="button" className="button" onClick={async () => setCopied(await copyText(report))}>
        📋 Kopiuj dla agenta
      </button>
      {copied === true && <span style={{ marginLeft: "6px" }}>Skopiowano.</span>}
      {copied === false && (
        <span style={{ marginLeft: "6px", color: "#a33" }}>Nie udało się skopiować — zaznacz tekst ręcznie.</span>
      )}
      <details style={{ marginTop: "6px" }} open={copied === false || undefined}>
        <summary style={{ cursor: "pointer" }}>Pełny raport</summary>
        <pre style={{ whiteSpace: "pre-wrap", margin: "4px 0", maxHeight: "320px", overflowY: "auto" }}>{report}</pre>
      </details>
    </section>
  );
};

export default AnalysisProblems;
