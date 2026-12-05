"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { BarChart3, Target, Users } from "lucide-react";
import { Navbar } from "@/components/ui/Navbar";
import { api, getStoredToken } from "@/lib/api";
import type { PackAnalytics } from "@/lib/types";

export default function PackAnalyticsPage() {
  const params = useParams<{ courseId: string; packId: string }>();
  const { courseId, packId } = params;
  const router = useRouter();

  const [data, setData] = useState<PackAnalytics | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!getStoredToken()) {
      router.replace("/");
      return;
    }
    api
      .getPackAnalytics(packId)
      .then(setData)
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load analytics."))
      .finally(() => setLoading(false));
  }, [packId, router]);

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
              Workspace
            </Link>
            <span>/</span>
            <span className="font-medium text-ink-primary">Concept Mastery Analytics</span>
          </>
        }
      />

      <main className="mx-auto max-w-6xl px-4 py-8 sm:px-6 space-y-6">
        <div>
          <h1 className="font-serif text-3xl font-semibold text-ink-primary">
            Concept-Gap Mastery Analytics
          </h1>
          <p className="mt-1 text-sm text-ink-secondary">
            Student quiz accuracy mapped directly back to source textbook sections and page numbers.
          </p>
        </div>

        {error && (
          <div className="rounded-md border border-red-200 bg-crimson-bg px-4 py-3 text-sm text-crimson">
            {error}
          </div>
        )}

        {loading ? (
          <div className="rounded-lg border border-gray-200 bg-white p-10 text-center text-sm text-ink-muted">
            Loading cohort analytics...
          </div>
        ) : !data ? null : (
          <>
            <div className="grid gap-4 sm:grid-cols-2">
              <div className="rounded-lg border border-gray-200 bg-white p-5">
                <div className="flex items-center gap-2 text-xs text-ink-muted">
                  <Users className="h-4 w-4 text-oxford" />
                  Submitted Attempts
                </div>
                <div className="mt-2 font-mono text-3xl font-semibold text-ink-primary">
                  {data.total_submitted_attempts}
                </div>
              </div>
              <div className="rounded-lg border border-gray-200 bg-white p-5">
                <div className="flex items-center gap-2 text-xs text-ink-muted">
                  <Target className="h-4 w-4 text-sage" />
                  Cohort Average MCQ Score
                </div>
                <div className="mt-2 font-mono text-3xl font-semibold text-ink-primary">
                  {data.average_mcq_score_pct}%
                </div>
              </div>
            </div>

            {/* Source-Page Concept Gap Heatmap */}
            <section className="rounded-lg border border-gray-200 bg-white p-6">
              <h2 className="mb-4 flex items-center gap-2 text-sm font-semibold text-ink-primary">
                <BarChart3 className="h-4 w-4 text-oxford" />
                Mastery by Source Page &amp; Section (Lowest First)
              </h2>
              {data.concept_gaps.length === 0 ? (
                <p className="text-xs text-ink-muted">
                  No submitted MCQ attempts recorded yet.
                </p>
              ) : (
                <div className="space-y-3">
                  {data.concept_gaps.map((gap, idx) => (
                    <div key={idx} className="space-y-1">
                      <div className="flex items-center justify-between text-xs">
                        <span className="font-medium text-ink-primary">
                          {gap.document_name} · p.{gap.page_number} — {gap.section_title}
                        </span>
                        <span className="font-mono font-semibold text-ink-primary">
                          {gap.accuracy_pct}% ({gap.attempts_count} responses)
                        </span>
                      </div>
                      <div className="h-2.5 w-full overflow-hidden rounded-full bg-stone">
                        <div
                          className={`h-full transition-all ${
                            gap.accuracy_pct >= 75
                              ? "bg-sage"
                              : gap.accuracy_pct >= 50
                                ? "bg-ochre"
                                : "bg-crimson"
                          }`}
                          style={{ width: `${Math.max(4, gap.accuracy_pct)}%` }}
                        />
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </section>

            {/* Per-Question Distractor Breakdown */}
            <section className="rounded-lg border border-gray-200 bg-white p-6">
              <h2 className="mb-4 text-sm font-semibold text-ink-primary">
                Question &amp; Distractor Breakdown
              </h2>
              <div className="space-y-3">
                {data.question_breakdown.map((q) => (
                  <div
                    key={q.question_id}
                    className="rounded-md border border-gray-200 bg-paper p-4"
                  >
                    <div className="flex items-center justify-between text-xs">
                      <span className="font-mono font-semibold text-oxford">
                        Q{q.position} ({q.question_type})
                      </span>
                      <span className="font-mono text-ink-primary">
                        {q.accuracy_pct !== null ? `${q.accuracy_pct}% correct` : "Manual review"}
                      </span>
                    </div>
                    <p className="mt-1 text-sm text-ink-primary">{q.prompt}</p>
                    {Object.keys(q.option_distribution).length > 0 && (
                      <div className="mt-2 flex flex-wrap gap-2">
                        {Object.entries(q.option_distribution).map(([opt, count]) => (
                          <span
                            key={opt}
                            className="rounded border border-gray-200 bg-white px-2 py-0.5 font-mono text-xs text-ink-secondary"
                          >
                            Option {opt}: {count}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </section>
          </>
        )}
      </main>
    </div>
  );
}
