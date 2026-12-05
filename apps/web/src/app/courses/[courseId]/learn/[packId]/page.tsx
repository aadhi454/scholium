"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { BookOpen, CheckCircle2, FileText, XCircle } from "lucide-react";
import { Navbar } from "@/components/ui/Navbar";
import { api, getStoredToken } from "@/lib/api";
import type { AttemptDetail, StudentLearnPack } from "@/lib/types";

export default function StudentLearnPage() {
  const params = useParams<{ courseId: string; packId: string }>();
  const { courseId, packId } = params;
  const router = useRouter();

  const [pack, setPack] = useState<StudentLearnPack | null>(null);
  const [tab, setTab] = useState<"notes" | "quiz">("notes");
  const [attemptId, setAttemptId] = useState<string | null>(null);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [currentIdx, setCurrentIdx] = useState(0);
  const [submittedResult, setSubmittedResult] = useState<AttemptDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadPack = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [data, latest] = await Promise.all([
        api.getLearnPack(packId),
        api.getMyLatestAttempt(packId),
      ]);
      setPack(data);
      if (latest) {
        setAttemptId(latest.attempt_id);
        setAnswers(latest.saved_answers || {});
        if (latest.status === "submitted") {
          setSubmittedResult(latest);
        }
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load study pack.");
    } finally {
      setLoading(false);
    }
  }, [packId]);

  useEffect(() => {
    if (!getStoredToken()) {
      router.replace("/");
      return;
    }
    loadPack();
  }, [loadPack, router]);

  const handleStartQuiz = async () => {
    setTab("quiz");
    if (attemptId || submittedResult) return;
    try {
      const started = await api.startAttempt(packId);
      setAttemptId(started.attempt_id);
      setAnswers(started.saved_answers || {});
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not initialize quiz attempt.");
    }
  };

  const handleSelectAnswer = async (questionId: string, value: string) => {
    const next = { ...answers, [questionId]: value };
    setAnswers(next);
    if (attemptId) {
      try {
        await api.saveAnswers(attemptId, { [questionId]: value });
      } catch {
        // non-blocking autosave
      }
    }
  };

  const handleRetakeQuiz = async () => {
    setError(null);
    try {
      const started = await api.startAttempt(packId, true);
      setAttemptId(started.attempt_id);
      setAnswers({});
      setCurrentIdx(0);
      setSubmittedResult(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start new attempt.");
    }
  };

  const handleSubmitQuiz = async () => {
    if (!attemptId) return;
    setSubmitting(true);
    setError(null);
    try {
      await api.saveAnswers(attemptId, answers);
      const res = await api.submitAttempt(attemptId);
      setSubmittedResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to submit quiz.");
    } finally {
      setSubmitting(false);
    }
  };

  const questions = pack?.questions || [];
  const activeQ = questions[currentIdx];

  return (
    <div className="min-h-screen bg-paper">
      <Navbar
        breadcrumb={
          <>
            <Link href="/courses" className="hover:text-ink-primary">
              Courses
            </Link>
            <span>/</span>
            <Link href={`/courses/${courseId}`} className="hover:text-ink-primary">
              Course
            </Link>
            <span>/</span>
            <span className="font-medium text-ink-primary">Learn</span>
          </>
        }
      />

      <main className="mx-auto max-w-4xl px-4 py-8 sm:px-6 space-y-6">
        {error && (
          <div className="rounded-md border border-red-200 bg-crimson-bg px-4 py-3 text-sm text-crimson">
            {error}
          </div>
        )}

        {loading ? (
          <div className="rounded-lg border border-gray-200 bg-white p-10 text-center text-sm text-ink-muted">
            Loading verified study pack...
          </div>
        ) : !pack ? null : (
          <>
            <div className="flex flex-wrap items-end justify-between gap-4 border-b border-gray-200 pb-5">
              <div>
                <div className="font-mono text-xs text-ink-muted">
                  {pack.module_name} · {pack.difficulty}
                </div>
                <h1 className="mt-1 font-serif text-3xl font-semibold text-ink-primary">
                  {pack.title}
                </h1>
              </div>

              <div className="flex rounded-lg bg-stone p-1">
                <button
                  type="button"
                  onClick={() => setTab("notes")}
                  className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium ${
                    tab === "notes"
                      ? "bg-white text-ink-primary shadow-sm"
                      : "text-ink-muted hover:text-ink-primary"
                  }`}
                >
                  <BookOpen className="h-3.5 w-3.5" />
                  Study Notes ({pack.sections.length})
                </button>
                <button
                  type="button"
                  onClick={handleStartQuiz}
                  className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium ${
                    tab === "quiz"
                      ? "bg-white text-ink-primary shadow-sm"
                      : "text-ink-muted hover:text-ink-primary"
                  }`}
                >
                  <FileText className="h-3.5 w-3.5" />
                  Practice Quiz ({questions.length})
                </button>
              </div>
            </div>

            {tab === "notes" ? (
              <div className="space-y-4">
                {pack.sections.map((sec) => (
                  <article
                    key={sec.id}
                    className="rounded-lg border border-gray-200 bg-white p-6 shadow-sm"
                  >
                    <div className="font-mono text-[11px] uppercase text-oxford">
                      {sec.block_type}
                    </div>
                    <h2 className="mt-1 text-lg font-semibold text-ink-primary">{sec.title}</h2>
                    <p className="mt-2 font-serif text-base leading-relaxed text-ink-secondary whitespace-pre-wrap">
                      {sec.body_md}
                    </p>
                    {sec.cited_chunk_ids.length > 0 && (
                      <div className="mt-4 flex flex-wrap gap-2 border-t border-gray-100 pt-3">
                        {sec.cited_chunk_ids.map((cid) => {
                          const ev = pack.evidence_chunks[cid];
                          if (!ev) return null;
                          return (
                            <span
                              key={cid}
                              className="rounded bg-stone px-2 py-0.5 font-mono text-[11px] text-ink-secondary"
                            >
                              Source: {ev.document_name}, p.{ev.page_number}
                            </span>
                          );
                        })}
                      </div>
                    )}
                  </article>
                ))}
              </div>
            ) : submittedResult ? (
              /* Post-Submit Graded Results */
              <div className="space-y-6">
                <div className="flex flex-wrap items-center justify-between gap-4 rounded-lg border border-gray-200 bg-white p-6">
                  <div>
                    <div className="text-xs font-mono uppercase text-ink-muted">Quiz Results</div>
                    <div className="mt-1 text-3xl font-semibold text-ink-primary">
                      {submittedResult.score ?? 0} / {submittedResult.max_score} MCQs Correct
                    </div>
                    <p className="mt-1 text-xs text-ink-muted">
                      Answers were graded server-side. Review source-linked explanations below.
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={handleRetakeQuiz}
                    className="rounded-md border border-gray-300 bg-white px-4 py-2 text-xs font-medium text-ink-primary hover:bg-stone"
                  >
                    Retake Practice Quiz
                  </button>
                </div>

                <div className="space-y-4">
                  {submittedResult.results.map((r) => (
                    <div
                      key={r.question_id}
                      className="rounded-lg border border-gray-200 bg-white p-5 space-y-2"
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-mono text-xs font-semibold">Q{r.position}</span>
                        {r.is_correct === true ? (
                          <span className="inline-flex items-center gap-1 text-xs font-medium text-sage">
                            <CheckCircle2 className="h-4 w-4" /> Correct
                          </span>
                        ) : r.is_correct === false ? (
                          <span className="inline-flex items-center gap-1 text-xs font-medium text-crimson">
                            <XCircle className="h-4 w-4" /> Incorrect
                          </span>
                        ) : (
                          <span className="text-xs text-ink-muted">Short Answer</span>
                        )}
                      </div>
                      <p className="text-sm font-medium text-ink-primary">{r.prompt}</p>
                      <div className="text-xs text-ink-secondary">
                        <strong>Your Response:</strong> {r.student_response || "(No answer)"}
                      </div>
                      <div className="rounded bg-sage-bg px-3 py-2 text-xs text-sage">
                        <strong>Expected Answer:</strong> {r.correct_answer}
                      </div>
                      {r.explanation && (
                        <p className="text-xs text-ink-muted">
                          <strong>Explanation:</strong> {r.explanation}
                        </p>
                      )}
                      {r.cited_chunk_ids.length > 0 && (
                        <div className="flex flex-wrap gap-1.5 pt-1">
                          {r.cited_chunk_ids.map((cid) => {
                            const ev = submittedResult.evidence_chunks[cid];
                            if (!ev) return null;
                            return (
                              <span
                                key={cid}
                                className="rounded bg-stone px-2 py-0.5 font-mono text-[11px] text-ink-secondary"
                              >
                                {ev.document_name} · p.{ev.page_number}
                              </span>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            ) : activeQ ? (
              /* Active Focus Quiz Player */
              <div className="space-y-5">
                <div className="flex items-center justify-between text-xs text-ink-muted">
                  <span>
                    Question {currentIdx + 1} of {questions.length}
                  </span>
                  <span className="font-mono">
                    Answered {Object.keys(answers).length}/{questions.length}
                  </span>
                </div>

                {/* Jump Map */}
                <div className="flex flex-wrap gap-1.5">
                  {questions.map((q, idx) => {
                    const answered = Boolean(answers[q.id]);
                    const isCurr = idx === currentIdx;
                    return (
                      <button
                        key={q.id}
                        type="button"
                        onClick={() => setCurrentIdx(idx)}
                        className={`h-8 w-8 rounded border font-mono text-xs font-medium ${
                          isCurr
                            ? "border-oxford bg-oxford text-white"
                            : answered
                              ? "border-indigo-200 bg-oxford-tint text-oxford"
                              : "border-gray-200 bg-white text-ink-muted"
                        }`}
                      >
                        {idx + 1}
                      </button>
                    );
                  })}
                </div>

                <div className="rounded-lg border border-gray-200 bg-white p-6 shadow-sm space-y-4">
                  <div className="font-mono text-xs text-ink-muted uppercase">
                    {activeQ.question_type} · {activeQ.difficulty}
                  </div>
                  <h2 className="text-lg font-medium text-ink-primary">{activeQ.prompt}</h2>

                  {activeQ.options.length > 0 ? (
                    <div className="space-y-2">
                      {activeQ.options.map((opt) => {
                        const selected = answers[activeQ.id] === opt.id;
                        return (
                          <button
                            key={opt.id}
                            type="button"
                            onClick={() => handleSelectAnswer(activeQ.id, opt.id)}
                            className={`w-full rounded-lg border px-4 py-3 text-left text-sm transition-colors ${
                              selected
                                ? "border-oxford bg-oxford-tint text-ink-primary font-medium"
                                : "border-gray-200 bg-white text-ink-secondary hover:bg-stone"
                            }`}
                          >
                            <span className="mr-2 font-mono font-semibold">{opt.id}.</span>
                            {opt.text}
                          </button>
                        );
                      })}
                    </div>
                  ) : (
                    <textarea
                      rows={4}
                      value={answers[activeQ.id] || ""}
                      onChange={(e) => handleSelectAnswer(activeQ.id, e.target.value)}
                      placeholder="Write your concise answer grounded in the course reading..."
                      className="w-full rounded-md border border-gray-300 px-3 py-2 text-sm focus:border-oxford focus:outline-none"
                    />
                  )}
                </div>

                <div className="flex items-center justify-between">
                  <button
                    type="button"
                    disabled={currentIdx === 0}
                    onClick={() => setCurrentIdx((i) => Math.max(0, i - 1))}
                    className="rounded-md border border-gray-300 bg-white px-4 py-2 text-sm font-medium text-ink-secondary disabled:opacity-40"
                  >
                    Previous
                  </button>
                  <div className="flex gap-2">
                    {currentIdx < questions.length - 1 ? (
                      <button
                        type="button"
                        onClick={() => setCurrentIdx((i) => Math.min(questions.length - 1, i + 1))}
                        className="rounded-md bg-oxford px-4 py-2 text-sm font-medium text-white hover:bg-oxford-hover"
                      >
                        Next Question
                      </button>
                    ) : (
                      <button
                        type="button"
                        disabled={submitting}
                        onClick={handleSubmitQuiz}
                        className="rounded-md bg-sage px-5 py-2 text-sm font-medium text-white hover:opacity-90 disabled:opacity-50"
                      >
                        {submitting ? "Submitting..." : "Submit Quiz"}
                      </button>
                    )}
                  </div>
                </div>
              </div>
            ) : null}
          </>
        )}
      </main>
    </div>
  );
}
