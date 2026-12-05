"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { BookOpenCheck, CheckCircle2, FileSearch, ShieldCheck } from "lucide-react";
import { api, getStoredToken, storeAuthSession } from "@/lib/api";

export default function AuthLandingPage() {
  const router = useRouter();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<"instructor" | "student">("instructor");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (getStoredToken()) {
      router.replace("/courses");
    }
  }, [router]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const auth =
        mode === "login"
          ? await api.login({ email, password })
          : await api.register({
              email,
              full_name: fullName,
              password,
              default_role: role,
            });
      storeAuthSession(auth);
      router.push("/courses");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <main className="min-h-screen bg-paper">
      <div className="mx-auto grid min-h-screen max-w-6xl grid-cols-1 items-center gap-12 px-6 py-12 lg:grid-cols-12">
        {/* Left Editorial Pitch */}
        <section className="lg:col-span-7 space-y-6">
          <div className="inline-flex items-center gap-2 rounded-full border border-indigo-200 bg-oxford-tint px-3 py-1 text-xs font-medium text-oxford">
            <BookOpenCheck className="h-3.5 w-3.5" />
            Source-Grounded Curriculum Studio
          </div>
          <h1 className="font-serif text-4xl font-semibold tracking-tight text-ink-primary sm:text-5xl">
            Every concept proven. Every question anchored.
          </h1>
          <p className="max-w-xl text-base leading-relaxed text-ink-secondary">
            Scholium turns your course PDFs into structured study packs and diagnostic quizzes—with
            bounding-box proof on the original page, automated claim verification, and cohort
            concept-gap analytics.
          </p>

          <div className="grid gap-4 pt-2 sm:grid-cols-3">
            <div className="rounded-lg border border-gray-200 bg-white p-4">
              <FileSearch className="mb-2 h-5 w-5 text-oxford" />
              <div className="text-sm font-semibold text-ink-primary">Click-to-Page Proof</div>
              <p className="mt-1 text-xs text-ink-muted">
                Inspect every generated claim directly on the highlighted source PDF page.
              </p>
            </div>
            <div className="rounded-lg border border-gray-200 bg-white p-4">
              <ShieldCheck className="mb-2 h-5 w-5 text-sage" />
              <div className="text-sm font-semibold text-ink-primary">Parallel Fact Audit</div>
              <p className="mt-1 text-xs text-ink-muted">
                Every note block, answer key, and distractor is checked before publishing.
              </p>
            </div>
            <div className="rounded-lg border border-gray-200 bg-white p-4">
              <CheckCircle2 className="mb-2 h-5 w-5 text-ochre" />
              <div className="text-sm font-semibold text-ink-primary">Concept Mastery Loop</div>
              <p className="mt-1 text-xs text-ink-muted">
                See which textbook pages students miss most and refine instruction fast.
              </p>
            </div>
          </div>
        </section>

        {/* Right Auth Card */}
        <section className="lg:col-span-5">
          <div className="rounded-xl border border-gray-200 bg-white p-6 shadow-sm sm:p-8">
            <div className="mb-6 flex rounded-lg bg-stone p-1">
              <button
                type="button"
                onClick={() => {
                  setMode("login");
                  setError(null);
                }}
                className={`flex-1 rounded-md py-1.5 text-sm font-medium transition-colors ${
                  mode === "login"
                    ? "bg-white text-ink-primary shadow-sm"
                    : "text-ink-muted hover:text-ink-primary"
                }`}
              >
                Sign in
              </button>
              <button
                type="button"
                onClick={() => {
                  setMode("register");
                  setError(null);
                }}
                className={`flex-1 rounded-md py-1.5 text-sm font-medium transition-colors ${
                  mode === "register"
                    ? "bg-white text-ink-primary shadow-sm"
                    : "text-ink-muted hover:text-ink-primary"
                }`}
              >
                Create account
              </button>
            </div>

            {error && (
              <div className="mb-4 rounded-md border border-red-200 bg-crimson-bg px-3 py-2 text-xs text-crimson">
                {error}
              </div>
            )}

            <form onSubmit={handleSubmit} className="space-y-4">
              {mode === "register" && (
                <>
                  <div>
                    <label className="block text-xs font-medium text-ink-secondary">
                      Full Name
                    </label>
                    <input
                      type="text"
                      required
                      value={fullName}
                      onChange={(e) => setFullName(e.target.value)}
                      placeholder="Prof. Ada Lovelace"
                      className="mt-1 w-full rounded-md border border-gray-300 px-3 py-2 text-sm focus:border-oxford focus:outline-none"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-ink-secondary">
                      Account Role
                    </label>
                    <select
                      value={role}
                      onChange={(e) => setRole(e.target.value as "instructor" | "student")}
                      className="mt-1 w-full rounded-md border border-gray-300 bg-white px-3 py-2 text-sm focus:border-oxford focus:outline-none"
                    >
                      <option value="instructor">Instructor / Curriculum Designer</option>
                      <option value="student">Student</option>
                    </select>
                  </div>
                </>
              )}

              <div>
                <label className="block text-xs font-medium text-ink-secondary">Email</label>
                <input
                  type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="you@university.edu"
                  className="mt-1 w-full rounded-md border border-gray-300 px-3 py-2 text-sm focus:border-oxford focus:outline-none"
                />
              </div>

              <div>
                <label className="block text-xs font-medium text-ink-secondary">Password</label>
                <input
                  type="password"
                  required
                  minLength={8}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Minimum 8 characters"
                  className="mt-1 w-full rounded-md border border-gray-300 px-3 py-2 text-sm focus:border-oxford focus:outline-none"
                />
              </div>

              <button
                type="submit"
                disabled={loading}
                className="w-full rounded-md bg-oxford px-4 py-2.5 text-sm font-medium text-white hover:bg-oxford-hover disabled:opacity-60 transition-colors"
              >
                {loading
                  ? "Authenticating..."
                  : mode === "login"
                    ? "Sign in to Scholium"
                    : "Create Workspace Account"}
              </button>
            </form>
          </div>
        </section>
      </div>
    </main>
  );
}
