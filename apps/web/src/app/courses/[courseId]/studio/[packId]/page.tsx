"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import {
  AlertTriangle,
  Check,
  FileSearch,
  Lock,
  Pencil,
  RefreshCw,
  Send,
  Unlock,
} from "lucide-react";
import { PdfEvidenceViewer, type PdfHighlightTarget } from "@/components/pdf-viewer/PdfEvidenceViewer";
import { Navbar } from "@/components/ui/Navbar";
import { VerificationBadge } from "@/components/ui/VerificationBadge";
import { api, getStoredToken } from "@/lib/api";
import type { EvidenceChunk, PackSection, QuizQuestion, StudyPackDetail } from "@/lib/types";

export default function EvidenceStudioPage() {
  const params = useParams<{ courseId: string; packId: string }>();
  const { courseId, packId } = params;
  const router = useRouter();

  const [pack, setPack] = useState<StudyPackDetail | null>(null);
  const [highlightTarget, setHighlightTarget] = useState<PdfHighlightTarget | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Editing state
  const [editingSecId, setEditingSecId] = useState<string | null>(null);
  const [secTitle, setSecTitle] = useState("");
  const [secBody, setSecBody] = useState("");

  const [editingQId, setEditingQId] = useState<string | null>(null);
  const [qPrompt, setQPrompt] = useState("");
  const [qOptions, setQOptions] = useState<Array<{ id: string; text: string }>>([]);
  const [qExplanation, setQExplanation] = useState("");
  const [qAnswer, setQAnswer] = useState("");

  const [regenQId, setRegenQId] = useState<string | null>(null);
  const [regenNotes, setRegenNotes] = useState<Record<string, string>>({});
  const [publishing, setPublishing] = useState(false);

  const [conflictNotes, setConflictNotes] = useState<Record<string, string>>({});

  const selectEvidenceChunk = useCallback((chunk: EvidenceChunk | undefined) => {
    if (!chunk) return;
    setHighlightTarget({
      documentId: chunk.document_id,
      documentName: chunk.document_name,
      pageNumber: chunk.page_number,
      sectionTitle: chunk.section_title,
      bboxes: chunk.bboxes || [],
    });
  }, []);

  const loadPack = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await api.getPackStudio(packId);
      setPack(data);
      const firstKey = Object.keys(data.evidence_chunks)[0];
      if (firstKey) {
        selectEvidenceChunk(data.evidence_chunks[firstKey]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load study pack.");
    } finally {
      setLoading(false);
    }
  }, [packId, selectEvidenceChunk]);

  useEffect(() => {
    if (!getStoredToken()) {
      router.replace("/");
      return;
    }
    loadPack();
  }, [loadPack, router]);

  const handleSaveSection = async (sec: PackSection) => {
    try {
      const updated = await api.updateSection(packId, sec.id, {
        title: secTitle,
        body_md: secBody,
      });
      setPack((prev) =>
        prev
          ? { ...prev, sections: prev.sections.map((s) => (s.id === sec.id ? updated : s)) }
          : prev
      );
      setEditingSecId(null);
      setNotice("Section updated.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save section.");
    }
  };

  const handleToggleLockSection = async (sec: PackSection) => {
    try {
      const updated = await api.updateSection(packId, sec.id, { is_locked: !sec.is_locked });
      setPack((prev) =>
        prev
          ? { ...prev, sections: prev.sections.map((s) => (s.id === sec.id ? updated : s)) }
          : prev
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to toggle lock.");
    }
  };

  const handleSaveQuestion = async (q: QuizQuestion) => {
    try {
      const updated = await api.updateQuestion(packId, q.id, {
        prompt: qPrompt,
        options: q.question_type === "mcq" ? qOptions : undefined,
        correct_answer: qAnswer,
        explanation: qExplanation,
      });
      setPack((prev) =>
        prev
          ? { ...prev, questions: prev.questions.map((item) => (item.id === q.id ? updated : item)) }
          : prev
      );
      setEditingQId(null);
      setNotice("Question updated.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save question.");
    }
  };

  const handleToggleLockQuestion = async (q: QuizQuestion) => {
    try {
      const updated = await api.updateQuestion(packId, q.id, { is_locked: !q.is_locked });
      setPack((prev) =>
        prev
          ? { ...prev, questions: prev.questions.map((item) => (item.id === q.id ? updated : item)) }
          : prev
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to toggle lock.");
    }
  };

  const handleRegenerateQuestion = async (q: QuizQuestion) => {
    setRegenQId(q.id);
    setError(null);
    try {
      const instruction = (regenNotes[q.id] || "").trim();
      const updated = await api.regenerateQuestion(packId, q.id, instruction);
      setPack((prev) =>
        prev
          ? {
              ...prev,
              questions: prev.questions.map((item) => (item.id === q.id ? updated : item)),
              evidence_chunks: {
                ...prev.evidence_chunks,
                ...(updated.evidence_chunks || {}),
              },
            }
          : prev
      );
      setRegenNotes((prev) => ({ ...prev, [q.id]: "" }));
      setNotice(`Question #${q.position} regenerated and re-verified.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Regeneration failed.");
    } finally {
      setRegenQId(null);
    }
  };

  const handleResolveConflict = async (
    conflictId: string,
    status: "resolved_a" | "resolved_b" | "clarified"
  ) => {
    const note = (conflictNotes[conflictId] || "").trim() || `Instructor chose ${status}.`;
    try {
      const updated = await api.resolveConflict(packId, conflictId, {
        resolution_status: status,
        instructor_note: note,
      });
      setPack((prev) =>
        prev
          ? {
              ...prev,
              conflicts: prev.conflicts.map((c) => (c.id === conflictId ? updated : c)),
            }
          : prev
      );
      setNotice("Conflict resolution saved.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not resolve conflict.");
    }
  };

  const handlePublish = async () => {
    setPublishing(true);
    setError(null);
    try {
      const res = await api.publishPack(packId);
      setPack((prev) =>
        prev ? { ...prev, status: res.status, published_at: res.published_at } : prev
      );
      setNotice("Study pack published to enrolled students.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Publish failed.");
    } finally {
      setPublishing(false);
    }
  };

  const renderCitationPills = (chunkIds: string[]) => {
    if (!pack || !chunkIds.length) return null;
    return (
      <div className="mt-2 flex flex-wrap gap-1.5">
        {chunkIds.map((cid) => {
          const ch = pack.evidence_chunks[cid];
          if (!ch) return null;
          const active =
            highlightTarget?.documentId === ch.document_id &&
            highlightTarget?.pageNumber === ch.page_number;
          return (
            <button
              key={cid}
              type="button"
              onClick={() => selectEvidenceChunk(ch)}
              className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 font-mono text-[11px] transition-colors ${
                active
                  ? "border-amber-500 bg-ochre-bg text-ochre font-semibold"
                  : "border-gray-200 bg-stone text-ink-secondary hover:border-oxford hover:text-oxford"
              }`}
            >
              <FileSearch className="h-3 w-3" />
              {ch.document_name} · p.{ch.page_number}
            </button>
          );
        })}
      </div>
    );
  };

  return (
    <div className="flex min-h-screen lg:h-screen flex-col bg-paper lg:overflow-hidden">
      <Navbar
        breadcrumb={
          <>
            <Link href="/courses" className="hover:text-ink-primary">
              Courses
            </Link>
            <span>/</span>
            <Link href={`/courses/${courseId}`} className="hover:text-ink-primary">
              Workspace
            </Link>
            <span>/</span>
            <span className="font-medium text-ink-primary truncate">Evidence Studio</span>
          </>
        }
        actions={
          pack && (
            <div className="flex items-center gap-2">
              <span
                className={`rounded-full px-2.5 py-0.5 font-mono text-xs font-medium ${
                  pack.status === "published"
                    ? "bg-sage-bg text-sage"
                    : "bg-ochre-bg text-ochre"
                }`}
              >
                {pack.status}
              </span>
              <button
                type="button"
                onClick={handlePublish}
                disabled={
                  publishing ||
                  pack.status === "insufficient_evidence" ||
                  pack.status === "generating"
                }
                className="inline-flex items-center gap-1.5 rounded-md bg-oxford px-3 py-1.5 text-xs font-medium text-white hover:bg-oxford-hover disabled:opacity-50"
              >
                <Send className="h-3.5 w-3.5" />
                {publishing
                  ? "Publishing..."
                  : pack.status === "published"
                    ? "Republish Updates"
                    : "Publish to Cohort"}
              </button>
            </div>
          )
        }
      />

      {loading ? (
        <div className="p-8 text-center text-sm text-ink-muted">
          Loading Evidence Studio...
        </div>
      ) : !pack ? (
        <div className="p-8 text-center text-sm text-crimson">{error || "Pack not found."}</div>
      ) : (
        <div className="flex-1 overflow-hidden grid grid-cols-1 lg:grid-cols-12">
          {/* Left Pane (55% / 7 cols): Editable Notes, Conflicts & Questions */}
          <div className="lg:col-span-7 overflow-y-auto border-r border-gray-200 p-5 sm:p-6 space-y-6">
            {error && (
              <div className="rounded-md border border-red-200 bg-crimson-bg px-3 py-2 text-xs text-crimson">
                {error}
              </div>
            )}
            {notice && (
              <div className="rounded-md border border-emerald-200 bg-sage-bg px-3 py-2 text-xs text-sage">
                {notice}
              </div>
            )}

            <div>
              <div className="text-xs font-mono text-ink-muted uppercase">
                {pack.module_name} · {pack.difficulty}
              </div>
              <h1 className="mt-1 font-serif text-2xl font-semibold text-ink-primary">
                {pack.title}
              </h1>
            </div>

            {pack.status === "insufficient_evidence" && (
              <div className="rounded-lg border border-amber-300 bg-ochre-bg p-4 text-sm text-ochre">
                <div className="font-semibold">Insufficient Source Evidence</div>
                <p className="mt-1 text-xs">{pack.insufficient_reason}</p>
              </div>
            )}

            {/* Cross-Source Contradiction Radar */}
            {pack.conflicts.length > 0 && (
              <section className="space-y-3">
                <h2 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-crimson">
                  <AlertTriangle className="h-4 w-4" />
                  Cross-Source Contradiction Radar ({pack.conflicts.length})
                </h2>
                {pack.conflicts.map((conflict) => {
                  const ca = pack.evidence_chunks[conflict.chunk_a_id];
                  const cb = pack.evidence_chunks[conflict.chunk_b_id];
                  return (
                    <div
                      key={conflict.id}
                      className="rounded-lg border border-red-200 bg-white p-4 space-y-3"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div>
                          <div className="text-sm font-semibold text-ink-primary">
                            {conflict.topic}
                          </div>
                          <p className="mt-0.5 text-xs text-ink-secondary">
                            {conflict.description}
                          </p>
                        </div>
                        <span className="rounded bg-stone px-2 py-0.5 font-mono text-[11px]">
                          {conflict.resolution_status}
                        </span>
                      </div>
                      <div className="grid gap-2 sm:grid-cols-2">
                        {ca && (
                          <button
                            type="button"
                            onClick={() => selectEvidenceChunk(ca)}
                            className="rounded border border-gray-200 bg-paper p-2.5 text-left hover:border-oxford"
                          >
                            <div className="font-mono text-[11px] font-semibold text-oxford">
                              Source A: {ca.document_name} p.{ca.page_number}
                            </div>
                            <p className="mt-1 line-clamp-3 text-xs text-ink-secondary">
                              {ca.content}
                            </p>
                          </button>
                        )}
                        {cb && (
                          <button
                            type="button"
                            onClick={() => selectEvidenceChunk(cb)}
                            className="rounded border border-gray-200 bg-paper p-2.5 text-left hover:border-oxford"
                          >
                            <div className="font-mono text-[11px] font-semibold text-oxford">
                              Source B: {cb.document_name} p.{cb.page_number}
                            </div>
                            <p className="mt-1 line-clamp-3 text-xs text-ink-secondary">
                              {cb.content}
                            </p>
                          </button>
                        )}
                      </div>
                      <div className="flex flex-wrap items-center gap-2 pt-1">
                        <input
                          type="text"
                          value={conflictNotes[conflict.id] || ""}
                          onChange={(e) =>
                            setConflictNotes((prev) => ({
                              ...prev,
                              [conflict.id]: e.target.value,
                            }))
                          }
                          placeholder="Resolution note for students..."
                          className="flex-1 rounded border border-gray-300 px-2.5 py-1 text-xs focus:border-oxford focus:outline-none"
                        />
                        <button
                          type="button"
                          onClick={() => handleResolveConflict(conflict.id, "resolved_a")}
                          className="rounded border border-gray-300 bg-white px-2.5 py-1 text-xs font-medium hover:bg-stone"
                        >
                          Use Source A
                        </button>
                        <button
                          type="button"
                          onClick={() => handleResolveConflict(conflict.id, "resolved_b")}
                          className="rounded border border-gray-300 bg-white px-2.5 py-1 text-xs font-medium hover:bg-stone"
                        >
                          Use Source B
                        </button>
                        <button
                          type="button"
                          onClick={() => handleResolveConflict(conflict.id, "clarified")}
                          className="rounded bg-oxford px-2.5 py-1 text-xs font-medium text-white hover:bg-oxford-hover"
                        >
                          Mark Clarified
                        </button>
                      </div>
                    </div>
                  );
                })}
              </section>
            )}

            {/* Study Note Blocks */}
            <section className="space-y-3">
              <h2 className="text-xs font-semibold uppercase tracking-wider text-ink-muted">
                Verified Study Sections ({pack.sections.length})
              </h2>
              {pack.sections.map((sec) => (
                <div
                  key={sec.id}
                  className="rounded-lg border border-gray-200 bg-white p-4 shadow-sm"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="rounded bg-stone px-1.5 py-0.5 font-mono text-[10px] uppercase text-ink-muted">
                        {sec.block_type}
                      </span>
                      <VerificationBadge
                        status={sec.verification_status}
                        reason={sec.verification_reason}
                      />
                    </div>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => handleToggleLockSection(sec)}
                        className="rounded p-1 text-ink-muted hover:bg-stone hover:text-ink-primary"
                        title={sec.is_locked ? "Unlock" : "Lock"}
                      >
                        {sec.is_locked ? (
                          <Lock className="h-3.5 w-3.5 text-oxford" />
                        ) : (
                          <Unlock className="h-3.5 w-3.5" />
                        )}
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setEditingSecId(sec.id);
                          setSecTitle(sec.title);
                          setSecBody(sec.body_md);
                        }}
                        className="rounded p-1 text-ink-muted hover:bg-stone hover:text-ink-primary"
                        title="Edit section"
                      >
                        <Pencil className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>

                  {editingSecId === sec.id ? (
                    <div className="mt-3 space-y-2">
                      <input
                        type="text"
                        value={secTitle}
                        onChange={(e) => setSecTitle(e.target.value)}
                        className="w-full rounded border border-gray-300 px-2.5 py-1.5 text-sm font-medium focus:border-oxford focus:outline-none"
                      />
                      <textarea
                        rows={4}
                        value={secBody}
                        onChange={(e) => setSecBody(e.target.value)}
                        className="w-full rounded border border-gray-300 px-2.5 py-1.5 text-sm focus:border-oxford focus:outline-none"
                      />
                      <div className="flex gap-2">
                        <button
                          type="button"
                          onClick={() => handleSaveSection(sec)}
                          className="inline-flex items-center gap-1 rounded bg-oxford px-3 py-1 text-xs font-medium text-white"
                        >
                          <Check className="h-3.5 w-3.5" /> Save
                        </button>
                        <button
                          type="button"
                          onClick={() => setEditingSecId(null)}
                          className="rounded border border-gray-300 px-3 py-1 text-xs text-ink-secondary"
                        >
                          Cancel
                        </button>
                      </div>
                    </div>
                  ) : (
                    <>
                      <h3 className="mt-2 text-base font-semibold text-ink-primary">{sec.title}</h3>
                      <p className="mt-1.5 font-serif text-[15px] leading-relaxed text-ink-secondary whitespace-pre-wrap">
                        {sec.body_md}
                      </p>
                      {sec.verification_reason && (
                        <p className="mt-2 text-[11px] text-ink-muted">
                          Verifier note: {sec.verification_reason}
                        </p>
                      )}
                    </>
                  )}
                  {renderCitationPills(sec.cited_chunk_ids)}
                </div>
              ))}
            </section>

            {/* Quiz Questions */}
            <section className="space-y-3 pb-8">
              <h2 className="text-xs font-semibold uppercase tracking-wider text-ink-muted">
                Assessment Questions ({pack.questions.length})
              </h2>
              {pack.questions.map((q) => (
                <div
                  key={q.id}
                  className="rounded-lg border border-gray-200 bg-white p-4 shadow-sm"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-xs font-semibold text-ink-primary">
                        Q{q.position}
                      </span>
                      <span className="rounded bg-stone px-1.5 py-0.5 font-mono text-[10px] uppercase text-ink-muted">
                        {q.question_type} · {q.difficulty}
                      </span>
                      <VerificationBadge
                        status={q.verification_status}
                        reason={q.verification_reason}
                      />
                    </div>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => handleToggleLockQuestion(q)}
                        className="rounded p-1 text-ink-muted hover:bg-stone"
                        title={q.is_locked ? "Unlock question" : "Lock question"}
                      >
                        {q.is_locked ? (
                          <Lock className="h-3.5 w-3.5 text-oxford" />
                        ) : (
                          <Unlock className="h-3.5 w-3.5" />
                        )}
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setEditingQId(q.id);
                          setQPrompt(q.prompt);
                          setQOptions(q.options.map((o) => ({ ...o })));
                          setQAnswer(q.correct_answer);
                          setQExplanation(q.explanation);
                        }}
                        className="rounded p-1 text-ink-muted hover:bg-stone"
                        title="Edit question"
                      >
                        <Pencil className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>

                  {q.distractor_flags.length > 0 && (
                    <div className="mt-2 rounded border border-amber-200 bg-ochre-bg px-2.5 py-1.5 text-[11px] text-ochre">
                      Quality check: {q.distractor_flags.join(" · ")}
                    </div>
                  )}

                  {editingQId === q.id ? (
                    <div className="mt-3 space-y-2.5">
                      <textarea
                        rows={2}
                        value={qPrompt}
                        onChange={(e) => setQPrompt(e.target.value)}
                        className="w-full rounded border border-gray-300 px-2.5 py-1.5 text-sm"
                      />
                      {q.question_type === "mcq" && qOptions.length === 4 ? (
                        <div className="space-y-1.5">
                          {qOptions.map((opt, idx) => (
                            <div key={opt.id} className="flex items-center gap-2">
                              <span className="w-5 font-mono text-xs font-semibold text-ink-muted">
                                {opt.id}.
                              </span>
                              <input
                                type="text"
                                value={opt.text}
                                onChange={(e) => {
                                  const next = qOptions.map((o, i) =>
                                    i === idx ? { ...o, text: e.target.value } : o
                                  );
                                  setQOptions(next);
                                }}
                                className="flex-1 rounded border border-gray-300 px-2.5 py-1 text-xs"
                              />
                            </div>
                          ))}
                          <div className="flex items-center gap-2 pt-1">
                            <label className="text-xs font-medium text-ink-secondary">
                              Correct Option:
                            </label>
                            <select
                              value={qAnswer.toUpperCase()}
                              onChange={(e) => setQAnswer(e.target.value)}
                              className="rounded border border-gray-300 bg-white px-2.5 py-1 text-xs font-mono"
                            >
                              {qOptions.map((opt) => (
                                <option key={opt.id} value={opt.id}>
                                  {opt.id}
                                </option>
                              ))}
                            </select>
                          </div>
                        </div>
                      ) : (
                        <input
                          type="text"
                          value={qAnswer}
                          onChange={(e) => setQAnswer(e.target.value)}
                          placeholder="Model answer"
                          className="w-full rounded border border-gray-300 px-2.5 py-1.5 text-sm"
                        />
                      )}
                      <textarea
                        rows={2}
                        value={qExplanation}
                        onChange={(e) => setQExplanation(e.target.value)}
                        placeholder="Explanation"
                        className="w-full rounded border border-gray-300 px-2.5 py-1.5 text-xs"
                      />
                      <div className="flex gap-2">
                        <button
                          type="button"
                          onClick={() => handleSaveQuestion(q)}
                          className="rounded bg-oxford px-3 py-1 text-xs font-medium text-white"
                        >
                          Save
                        </button>
                        <button
                          type="button"
                          onClick={() => setEditingQId(null)}
                          className="rounded border border-gray-300 px-3 py-1 text-xs"
                        >
                          Cancel
                        </button>
                      </div>
                    </div>
                  ) : (
                    <>
                      <p className="mt-2 text-sm font-medium text-ink-primary">{q.prompt}</p>
                      {q.options.length > 0 && (
                        <ul className="mt-2 space-y-1.5">
                          {q.options.map((opt) => {
                            const isWinner =
                              opt.id.toUpperCase() === q.correct_answer.toUpperCase();
                            return (
                              <li
                                key={opt.id}
                                className={`rounded border px-3 py-1.5 text-xs ${
                                  isWinner
                                    ? "border-emerald-300 bg-sage-bg font-medium text-sage"
                                    : "border-gray-200 bg-paper text-ink-secondary"
                                }`}
                              >
                                <span className="font-mono font-semibold">{opt.id}.</span>{" "}
                                {opt.text}
                              </li>
                            );
                          })}
                        </ul>
                      )}
                      {q.options.length === 0 && (
                        <div className="mt-2 rounded border border-emerald-200 bg-sage-bg px-3 py-2 text-xs text-sage">
                          <strong>Model Answer:</strong> {q.correct_answer}
                        </div>
                      )}
                      {q.explanation && (
                        <p className="mt-2 text-xs text-ink-muted">
                          <strong>Explanation:</strong> {q.explanation}
                        </p>
                      )}
                    </>
                  )}

                  {renderCitationPills(q.cited_chunk_ids)}

                  {!q.is_locked && (
                    <div className="mt-3 flex items-center gap-2 border-t border-gray-100 pt-2.5">
                      <input
                        type="text"
                        value={regenNotes[q.id] || ""}
                        onChange={(e) =>
                          setRegenNotes((prev) => ({ ...prev, [q.id]: e.target.value }))
                        }
                        placeholder="Optional instruction (e.g., harder distractors)..."
                        className="flex-1 rounded border border-gray-200 px-2.5 py-1 text-xs focus:border-oxford focus:outline-none"
                      />
                      <button
                        type="button"
                        onClick={() => handleRegenerateQuestion(q)}
                        disabled={regenQId === q.id}
                        className="inline-flex items-center gap-1 rounded border border-gray-300 bg-white px-2.5 py-1 text-xs font-medium text-ink-secondary hover:bg-stone disabled:opacity-50"
                      >
                        <RefreshCw
                          className={`h-3 w-3 ${regenQId === q.id ? "animate-spin" : ""}`}
                        />
                        {regenQId === q.id ? "Regenerating..." : "Regenerate Item"}
                      </button>
                    </div>
                  )}
                </div>
              ))}
            </section>
          </div>

          {/* Right Pane (45% / 5 cols): Synchronized PDF Bounding-Box Proof */}
          <div className="lg:col-span-5 overflow-hidden bg-stone p-4">
            <PdfEvidenceViewer target={highlightTarget} />
          </div>
        </div>
      )}
    </div>
  );
}
