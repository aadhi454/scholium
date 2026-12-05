"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import {
  BarChart3,
  BookOpen,
  FileUp,
  Search,
  Sparkles,
  Trash2,
  AlertCircle,
  CheckCircle2,
  Clock,
} from "lucide-react";
import { Navbar } from "@/components/ui/Navbar";
import { api, getStoredToken, subscribeJobProgress } from "@/lib/api";
import type { Course, CourseDocument, JobEvent, StudyPackSummary } from "@/lib/types";

export default function CourseHubPage() {
  const params = useParams<{ courseId: string }>();
  const courseId = params.courseId;
  const router = useRouter();

  const [course, setCourse] = useState<Course | null>(null);
  const [docs, setDocs] = useState<CourseDocument[]>([]);
  const [packs, setPacks] = useState<StudyPackSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Upload state
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [fileInputKey, setFileInputKey] = useState(0);
  const [moduleName, setModuleName] = useState("Module 1");
  const [uploadJob, setUploadJob] = useState<JobEvent | null>(null);
  const [uploading, setUploading] = useState(false);

  // Hybrid search state
  const [searchQuery, setSearchQuery] = useState("");
  const [searchResults, setSearchResults] = useState<{
    sufficient_evidence: boolean;
    reason: string;
    chunks: Array<{
      chunk_id: string;
      document_name: string;
      page_number: number;
      section_title: string | null;
      content: string;
      combined_score: number;
    }>;
  } | null>(null);
  const [searching, setSearching] = useState(false);

  // Generate pack state
  const [packModule, setPackModule] = useState("Module 1");
  const [topicQuery, setTopicQuery] = useState("");
  const [difficulty, setDifficulty] = useState<"Easy" | "Medium" | "Hard">("Medium");
  const [mcqCount, setMcqCount] = useState(4);
  const [shortCount, setShortCount] = useState(2);
  const [selectedDocIds, setSelectedDocIds] = useState<string[]>([]);
  const [genJob, setGenJob] = useState<JobEvent | null>(null);
  const [generating, setGenerating] = useState(false);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [cData, dData, pData] = await Promise.all([
        api.getCourse(courseId),
        api.listDocuments(courseId),
        api.listCoursePacks(courseId),
      ]);
      setCourse(cData);
      setDocs(dData);
      setPacks(pData);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load course workspace.");
    } finally {
      setLoading(false);
    }
  }, [courseId]);

  useEffect(() => {
    if (!getStoredToken()) {
      router.replace("/");
      return;
    }
    loadAll();
  }, [loadAll, router]);

  const handleUpload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!uploadFile) return;
    setUploading(true);
    setError(null);
    setUploadJob(null);
    try {
      const res = await api.uploadDocument(courseId, uploadFile, moduleName);
      if (res.job_id) {
        setUploadJob({
          job_id: res.job_id,
          status: "queued",
          progress_pct: 5,
          current_stage: "Queued",
          error_message: null,
        });
        await subscribeJobProgress(res.job_id, (evt) => setUploadJob(evt));
      }
      setUploadFile(null);
      setFileInputKey((k) => k + 1);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload failed.");
    } finally {
      setUploading(false);
    }
  };

  const handleDeleteDoc = async (docId: string) => {
    try {
      await api.deleteDocument(docId);
      setDocs((prev) => prev.filter((d) => d.id !== docId));
      setSelectedDocIds((prev) => prev.filter((id) => id !== docId));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete document.");
    }
  };

  const handleSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!searchQuery.trim()) return;
    setSearching(true);
    setError(null);
    try {
      const res = await api.searchCorpus(courseId, searchQuery);
      setSearchResults(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Search failed.");
    } finally {
      setSearching(false);
    }
  };

  const handleGeneratePack = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!topicQuery.trim()) return;
    setGenerating(true);
    setError(null);
    setGenJob(null);
    try {
      const res = await api.generatePack(courseId, {
        module_name: packModule,
        topic_query: topicQuery,
        difficulty,
        mcq_count: mcqCount,
        short_answer_count: shortCount,
        document_ids: selectedDocIds,
      });
      setGenJob({
        job_id: res.job_id,
        status: "queued",
        progress_pct: 5,
        current_stage: "Queued",
        error_message: null,
      });
      await subscribeJobProgress(res.job_id, (evt) => setGenJob(evt));
      setTopicQuery("");
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Generation failed.");
    } finally {
      setGenerating(false);
    }
  };

  const toggleDocSelection = (id: string) => {
    setSelectedDocIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    );
  };

  const isInstructor = course?.role === "instructor" || course?.role === "ta";

  return (
    <div className="min-h-screen bg-paper">
      <Navbar
        breadcrumb={
          <>
            <Link href="/courses" className="hover:text-ink-primary">
              Courses
            </Link>
            <span>/</span>
            <span className="font-medium text-ink-primary">
              {course ? `${course.code} · ${course.title}` : "..."}
            </span>
          </>
        }
      />

      <main className="mx-auto max-w-7xl px-4 py-8 sm:px-6 space-y-8">
        {error && (
          <div className="rounded-md border border-red-200 bg-crimson-bg px-4 py-3 text-sm text-crimson">
            {error}
          </div>
        )}

        {course && (
          <div className="flex flex-wrap items-end justify-between gap-4 border-b border-gray-200 pb-6">
            <div>
              <div className="flex items-center gap-2">
                <span className="rounded bg-stone px-2 py-0.5 font-mono text-xs font-semibold text-ink-primary">
                  {course.code}
                </span>
                <span className="text-xs font-mono uppercase text-oxford">{course.role}</span>
              </div>
              <h1 className="mt-2 font-serif text-3xl font-semibold text-ink-primary">
                {course.title}
              </h1>
              {course.description && (
                <p className="mt-1 text-sm text-ink-secondary">{course.description}</p>
              )}
            </div>
            {course.invite_code && (
              <div className="rounded-lg border border-gray-200 bg-white px-4 py-2.5 text-xs">
                <span className="text-ink-muted">Student Cohort Invite Code: </span>
                <code className="ml-1 font-mono text-sm font-semibold text-oxford">
                  {course.invite_code}
                </code>
              </div>
            )}
          </div>
        )}

        {loading ? (
          <div className="rounded-lg border border-gray-200 bg-white p-10 text-center text-sm text-ink-muted">
            Loading course corpus and study packs...
          </div>
        ) : !isInstructor ? (
          /* Student Cohort View */
          <section className="space-y-4">
            <h2 className="text-lg font-semibold text-ink-primary">Published Study Packs</h2>
            {packs.length === 0 ? (
              <div className="rounded-lg border border-dashed border-gray-300 bg-white p-10 text-center text-sm text-ink-muted">
                No published study packs in this course yet.
              </div>
            ) : (
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                {packs.map((pack) => (
                  <Link
                    key={pack.id}
                    href={`/courses/${courseId}/learn/${pack.id}`}
                    className="rounded-lg border border-gray-200 bg-white p-5 hover:border-oxford/50 hover:shadow-sm transition-all"
                  >
                    <div className="flex items-center justify-between text-xs text-ink-muted">
                      <span>{pack.module_name}</span>
                      <span className="font-mono">{pack.difficulty}</span>
                    </div>
                    <h3 className="mt-2 text-base font-semibold text-ink-primary">{pack.title}</h3>
                    <div className="mt-4 inline-flex items-center gap-1.5 text-xs font-medium text-oxford">
                      <BookOpen className="h-3.5 w-3.5" />
                      Open Study Pack &amp; Quiz
                    </div>
                  </Link>
                ))}
              </div>
            )}
          </section>
        ) : (
          /* Instructor Workspace */
          <div className="grid gap-8 lg:grid-cols-12">
            {/* Left Column: Corpus Upload + Library + Live Search */}
            <div className="lg:col-span-5 space-y-6">
              {/* Upload PDF */}
              <section className="rounded-lg border border-gray-200 bg-white p-5">
                <div className="mb-3 flex items-center gap-2 text-sm font-semibold text-ink-primary">
                  <FileUp className="h-4 w-4 text-oxford" />
                  Upload Source PDF
                </div>
                <form onSubmit={handleUpload} className="space-y-3">
                  <input
                    type="text"
                    required
                    value={moduleName}
                    onChange={(e) => setModuleName(e.target.value)}
                    placeholder="Module name (e.g., Memory)"
                    className="w-full rounded-md border border-gray-300 px-3 py-1.5 text-sm focus:border-oxford focus:outline-none"
                  />
                  <input
                    key={fileInputKey}
                    type="file"
                    accept="application/pdf,.pdf"
                    required
                    onChange={(e) => setUploadFile(e.target.files?.[0] || null)}
                    className="block w-full text-xs text-ink-secondary file:mr-3 file:rounded-md file:border-0 file:bg-oxford-tint file:px-3 file:py-1.5 file:text-xs file:font-medium file:text-oxford hover:file:bg-indigo-100"
                  />
                  <button
                    type="submit"
                    disabled={uploading || !uploadFile}
                    className="w-full rounded-md bg-oxford px-3 py-2 text-sm font-medium text-white hover:bg-oxford-hover disabled:opacity-50"
                  >
                    {uploading ? "Indexing PDF..." : "Upload & Parse Geometry"}
                  </button>
                </form>

                {uploadJob && (
                  <div className="mt-3 rounded-md border border-gray-200 bg-stone p-3 text-xs">
                    <div className="flex justify-between font-medium">
                      <span>{uploadJob.current_stage}</span>
                      <span className="font-mono">{uploadJob.progress_pct}%</span>
                    </div>
                    <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-gray-200">
                      <div
                        className="h-full bg-oxford transition-all"
                        style={{ width: `${uploadJob.progress_pct}%` }}
                      />
                    </div>
                    {uploadJob.error_message && (
                      <p className="mt-1.5 text-crimson">{uploadJob.error_message}</p>
                    )}
                  </div>
                )}
              </section>

              {/* Corpus List */}
              <section className="rounded-lg border border-gray-200 bg-white p-5">
                <div className="mb-3 flex items-center justify-between">
                  <h2 className="text-sm font-semibold text-ink-primary">
                    Course Corpus ({docs.length})
                  </h2>
                  <span className="text-[11px] text-ink-muted">
                    Select PDFs to scope generation
                  </span>
                </div>
                {docs.length === 0 ? (
                  <p className="text-xs text-ink-muted">No PDFs uploaded yet.</p>
                ) : (
                  <div className="space-y-2.5">
                    {docs.map((doc) => (
                      <div
                        key={doc.id}
                        className="flex items-start justify-between gap-3 rounded-md border border-gray-200 p-3"
                      >
                        <label className="flex items-start gap-2.5 cursor-pointer min-w-0">
                          <input
                            type="checkbox"
                            checked={selectedDocIds.includes(doc.id)}
                            onChange={() => toggleDocSelection(doc.id)}
                            disabled={doc.status !== "ready"}
                            className="mt-0.5 rounded border-gray-300 text-oxford focus:ring-oxford"
                          />
                          <div className="min-w-0">
                            <div className="truncate text-xs font-semibold text-ink-primary">
                              {doc.filename}
                            </div>
                            <div className="mt-0.5 text-[11px] text-ink-muted">
                              {doc.module_name} ·{" "}
                              <span className="font-mono">
                                {doc.page_count}p / {doc.chunk_count} chunks
                              </span>
                            </div>
                            {doc.error_message && (
                              <div className="mt-1 text-[11px] text-crimson">
                                {doc.error_message}
                              </div>
                            )}
                          </div>
                        </label>
                        <div className="flex items-center gap-2 shrink-0">
                          <span
                            className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                              doc.status === "ready"
                                ? "bg-sage-bg text-sage"
                                : doc.status === "failed"
                                  ? "bg-crimson-bg text-crimson"
                                  : "bg-ochre-bg text-ochre"
                            }`}
                          >
                            {doc.status}
                          </span>
                          <button
                            type="button"
                            onClick={() => handleDeleteDoc(doc.id)}
                            title="Delete PDF"
                            className="text-ink-muted hover:text-crimson"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </section>

              {/* Hybrid Search */}
              <section className="rounded-lg border border-gray-200 bg-white p-5">
                <div className="mb-3 flex items-center gap-2 text-sm font-semibold text-ink-primary">
                  <Search className="h-4 w-4 text-oxford" />
                  Live Hybrid Evidence Search
                </div>
                <form onSubmit={handleSearch} className="flex gap-2">
                  <input
                    type="text"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder="Test retrieval for a concept..."
                    className="flex-1 rounded-md border border-gray-300 px-3 py-1.5 text-sm focus:border-oxford focus:outline-none"
                  />
                  <button
                    type="submit"
                    disabled={searching}
                    className="rounded-md border border-gray-300 bg-white px-3 py-1.5 text-xs font-medium text-ink-primary hover:bg-stone"
                  >
                    {searching ? "..." : "Search"}
                  </button>
                </form>
                {searchResults && (
                  <div className="mt-3 space-y-2">
                    <div
                      className={`rounded px-2.5 py-1.5 text-xs ${
                        searchResults.sufficient_evidence
                          ? "bg-sage-bg text-sage"
                          : "bg-ochre-bg text-ochre"
                      }`}
                    >
                      {searchResults.reason}
                    </div>
                    {searchResults.chunks.map((ch) => (
                      <div
                        key={ch.chunk_id}
                        className="rounded border border-gray-200 bg-paper p-2.5 text-xs"
                      >
                        <div className="flex justify-between font-mono text-[11px] text-ink-muted">
                          <span>
                            {ch.document_name} · p.{ch.page_number}
                          </span>
                          <span>score {ch.combined_score.toFixed(2)}</span>
                        </div>
                        <p className="mt-1 line-clamp-3 text-ink-secondary">{ch.content}</p>
                      </div>
                    ))}
                  </div>
                )}
              </section>
            </div>

            {/* Right Column: Study Pack Generator + Pack List */}
            <div className="lg:col-span-7 space-y-6">
              <section className="rounded-lg border border-gray-200 bg-white p-5">
                <div className="mb-3 flex items-center gap-2 text-sm font-semibold text-ink-primary">
                  <Sparkles className="h-4 w-4 text-oxford" />
                  Author New Verified Study Pack
                </div>
                <form onSubmit={handleGeneratePack} className="space-y-3">
                  <div className="grid gap-3 sm:grid-cols-2">
                    <div>
                      <label className="block text-xs font-medium text-ink-secondary">Module</label>
                      <input
                        type="text"
                        required
                        value={packModule}
                        onChange={(e) => setPackModule(e.target.value)}
                        className="mt-1 w-full rounded-md border border-gray-300 px-3 py-1.5 text-sm focus:border-oxford focus:outline-none"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-medium text-ink-secondary">
                        Difficulty
                      </label>
                      <select
                        value={difficulty}
                        onChange={(e) =>
                          setDifficulty(e.target.value as "Easy" | "Medium" | "Hard")
                        }
                        className="mt-1 w-full rounded-md border border-gray-300 bg-white px-3 py-1.5 text-sm focus:border-oxford focus:outline-none"
                      >
                        <option value="Easy">Easy</option>
                        <option value="Medium">Medium</option>
                        <option value="Hard">Hard</option>
                      </select>
                    </div>
                  </div>

                  <div>
                    <label className="block text-xs font-medium text-ink-secondary">
                      Topic / Chapter Focus
                    </label>
                    <input
                      type="text"
                      required
                      value={topicQuery}
                      onChange={(e) => setTopicQuery(e.target.value)}
                      placeholder="e.g., Virtual Memory Paging and Page Replacement"
                      className="mt-1 w-full rounded-md border border-gray-300 px-3 py-1.5 text-sm focus:border-oxford focus:outline-none"
                    />
                  </div>

                  <div className="grid gap-3 sm:grid-cols-2">
                    <div>
                      <label className="block text-xs font-medium text-ink-secondary">
                        MCQ Count
                      </label>
                      <input
                        type="number"
                        min={1}
                        max={20}
                        value={mcqCount}
                        onChange={(e) => setMcqCount(Number(e.target.value))}
                        className="mt-1 w-full rounded-md border border-gray-300 px-3 py-1.5 text-sm focus:border-oxford focus:outline-none"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-medium text-ink-secondary">
                        Short Answer Count
                      </label>
                      <input
                        type="number"
                        min={0}
                        max={10}
                        value={shortCount}
                        onChange={(e) => setShortCount(Number(e.target.value))}
                        className="mt-1 w-full rounded-md border border-gray-300 px-3 py-1.5 text-sm focus:border-oxford focus:outline-none"
                      />
                    </div>
                  </div>

                  <button
                    type="submit"
                    disabled={generating || docs.filter((d) => d.status === "ready").length === 0}
                    className="w-full rounded-md bg-oxford px-4 py-2 text-sm font-medium text-white hover:bg-oxford-hover disabled:opacity-50"
                  >
                    {generating
                      ? "Synthesizing & Verifying..."
                      : "Generate & Verify Study Pack"}
                  </button>
                </form>

                {genJob && (
                  <div className="mt-3 rounded-md border border-gray-200 bg-stone p-3 text-xs">
                    <div className="flex justify-between font-medium">
                      <span>{genJob.current_stage}</span>
                      <span className="font-mono">{genJob.progress_pct}%</span>
                    </div>
                    <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-gray-200">
                      <div
                        className="h-full bg-oxford transition-all"
                        style={{ width: `${genJob.progress_pct}%` }}
                      />
                    </div>
                    {genJob.error_message && (
                      <p className="mt-1.5 text-crimson">{genJob.error_message}</p>
                    )}
                  </div>
                )}
              </section>

              {/* Study Packs List */}
              <section className="rounded-lg border border-gray-200 bg-white p-5">
                <h2 className="mb-4 text-sm font-semibold text-ink-primary">
                  Course Study Packs ({packs.length})
                </h2>
                {packs.length === 0 ? (
                  <p className="text-xs text-ink-muted">
                    No study packs generated yet. Upload a ready PDF and generate your first pack
                    above.
                  </p>
                ) : (
                  <div className="space-y-3">
                    {packs.map((pack) => (
                      <div
                        key={pack.id}
                        className="flex flex-wrap items-center justify-between gap-4 rounded-lg border border-gray-200 p-4"
                      >
                        <div className="min-w-0">
                          <div className="flex items-center gap-2 text-xs">
                            <span className="font-medium text-ink-muted">{pack.module_name}</span>
                            <span className="font-mono text-ink-muted">· {pack.difficulty}</span>
                            {pack.status === "published" ? (
                              <span className="inline-flex items-center gap-1 rounded-full bg-sage-bg px-2 py-0.5 text-[11px] font-medium text-sage">
                                <CheckCircle2 className="h-3 w-3" /> Published
                              </span>
                            ) : pack.status === "insufficient_evidence" ? (
                              <span className="inline-flex items-center gap-1 rounded-full bg-ochre-bg px-2 py-0.5 text-[11px] font-medium text-ochre">
                                <AlertCircle className="h-3 w-3" /> Insufficient Evidence
                              </span>
                            ) : (
                              <span className="inline-flex items-center gap-1 rounded-full bg-stone px-2 py-0.5 text-[11px] font-medium text-ink-secondary">
                                <Clock className="h-3 w-3" /> {pack.status}
                              </span>
                            )}
                          </div>
                          <h3 className="mt-1 truncate text-sm font-semibold text-ink-primary">
                            {pack.title}
                          </h3>
                        </div>

                        <div className="flex items-center gap-2">
                          <Link
                            href={`/courses/${courseId}/studio/${pack.id}`}
                            className="rounded-md border border-oxford bg-oxford-tint px-3 py-1.5 text-xs font-medium text-oxford hover:bg-indigo-100"
                          >
                            Open Studio
                          </Link>
                          {pack.status === "published" && (
                            <Link
                              href={`/courses/${courseId}/analytics/${pack.id}`}
                              className="inline-flex items-center gap-1 rounded-md border border-gray-200 bg-white px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-stone"
                            >
                              <BarChart3 className="h-3.5 w-3.5" />
                              Analytics
                            </Link>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </section>
            </div>
          </div>
        )}
      </main>
    </div>
  );
}
