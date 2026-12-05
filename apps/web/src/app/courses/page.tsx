"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowRight, BookOpen, KeyRound, Plus } from "lucide-react";
import { Navbar } from "@/components/ui/Navbar";
import { api, getStoredToken, getStoredUser } from "@/lib/api";
import type { Course, UserProfile } from "@/lib/types";

export default function CoursesPage() {
  const router = useRouter();
  const [user, setUser] = useState<UserProfile | null>(null);
  const [courses, setCourses] = useState<Course[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Create course form
  const [title, setTitle] = useState("");
  const [code, setCode] = useState("");
  const [description, setDescription] = useState("");
  const [creating, setCreating] = useState(false);

  // Join course form
  const [inviteCode, setInviteCode] = useState("");
  const [joining, setJoining] = useState(false);

  const loadCourses = async () => {
    setLoading(true);
    setError(null);
    try {
      const list = await api.listCourses();
      setCourses(list);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load courses.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!getStoredToken()) {
      router.replace("/");
      return;
    }
    setUser(getStoredUser());
    loadCourses();
  }, [router]);

  const handleCreateCourse = async (e: React.FormEvent) => {
    e.preventDefault();
    setCreating(true);
    setError(null);
    try {
      const created = await api.createCourse({ title, code, description });
      setTitle("");
      setCode("");
      setDescription("");
      setCourses((prev) => [created, ...prev]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create course.");
    } finally {
      setCreating(false);
    }
  };

  const handleJoinCourse = async (e: React.FormEvent) => {
    e.preventDefault();
    setJoining(true);
    setError(null);
    try {
      const joined = await api.joinCourse(inviteCode);
      setInviteCode("");
      setCourses((prev) => [joined, ...prev.filter((c) => c.id !== joined.id)]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Invalid invite code.");
    } finally {
      setJoining(false);
    }
  };

  const isInstructor = user?.default_role !== "student";

  return (
    <div className="min-h-screen bg-paper">
      <Navbar breadcrumb={<span>Courses</span>} />

      <main className="mx-auto max-w-6xl px-4 py-8 sm:px-6">
        <div className="mb-8">
          <h1 className="font-serif text-3xl font-semibold text-ink-primary">Your Courses</h1>
          <p className="mt-1 text-sm text-ink-secondary">
            {isInstructor
              ? "Select a course to manage source PDFs, author verified study packs, and view concept mastery."
              : "Join a course with your instructor's invite code or open a published study module."}
          </p>
        </div>

        {error && (
          <div className="mb-6 rounded-md border border-red-200 bg-crimson-bg px-4 py-3 text-sm text-crimson">
            {error}
          </div>
        )}

        <div className="grid gap-8 lg:grid-cols-12">
          {/* Course List */}
          <div className="lg:col-span-8 space-y-4">
            {loading ? (
              <div className="rounded-lg border border-gray-200 bg-white p-8 text-center text-sm text-ink-muted">
                Loading courses...
              </div>
            ) : courses.length === 0 ? (
              <div className="rounded-lg border border-dashed border-gray-300 bg-white p-10 text-center">
                <BookOpen className="mx-auto mb-3 h-8 w-8 text-ink-muted" />
                <div className="text-sm font-medium text-ink-primary">No courses yet</div>
                <p className="mt-1 text-xs text-ink-muted">
                  {isInstructor
                    ? "Create your first course on the right to start uploading textbooks."
                    : "Enter a course invite code on the right to join your class."}
                </p>
              </div>
            ) : (
              courses.map((course) => (
                <Link
                  key={course.id}
                  href={`/courses/${course.id}`}
                  className="block rounded-lg border border-gray-200 bg-white p-5 hover:border-oxford/50 hover:shadow-sm transition-all"
                >
                  <div className="flex items-start justify-between gap-4">
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="rounded bg-stone px-2 py-0.5 font-mono text-xs font-semibold text-ink-primary">
                          {course.code}
                        </span>
                        <span className="rounded-full bg-oxford-tint px-2 py-0.5 text-[11px] font-medium text-oxford uppercase">
                          {course.role}
                        </span>
                      </div>
                      <h2 className="mt-2 text-lg font-semibold text-ink-primary">{course.title}</h2>
                      {course.description && (
                        <p className="mt-1 text-sm text-ink-secondary">{course.description}</p>
                      )}
                      {course.invite_code && (
                        <p className="mt-2 text-xs text-ink-muted">
                          Student Invite Code:{" "}
                          <code className="rounded bg-stone px-1.5 py-0.5 font-mono font-semibold text-ink-primary">
                            {course.invite_code}
                          </code>
                        </p>
                      )}
                    </div>
                    <ArrowRight className="h-5 w-5 shrink-0 text-ink-muted" />
                  </div>
                </Link>
              ))
            )}
          </div>

          {/* Action Sidebar */}
          <div className="lg:col-span-4 space-y-6">
            {isInstructor && (
              <div className="rounded-lg border border-gray-200 bg-white p-5">
                <div className="mb-4 flex items-center gap-2 text-sm font-semibold text-ink-primary">
                  <Plus className="h-4 w-4 text-oxford" />
                  Create New Course
                </div>
                <form onSubmit={handleCreateCourse} className="space-y-3">
                  <div>
                    <label className="block text-xs font-medium text-ink-secondary">
                      Course Code
                    </label>
                    <input
                      type="text"
                      required
                      value={code}
                      onChange={(e) => setCode(e.target.value)}
                      placeholder="CS301"
                      className="mt-1 w-full rounded-md border border-gray-300 px-3 py-1.5 text-sm focus:border-oxford focus:outline-none"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-ink-secondary">
                      Course Title
                    </label>
                    <input
                      type="text"
                      required
                      value={title}
                      onChange={(e) => setTitle(e.target.value)}
                      placeholder="Operating Systems"
                      className="mt-1 w-full rounded-md border border-gray-300 px-3 py-1.5 text-sm focus:border-oxford focus:outline-none"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-ink-secondary">
                      Description (optional)
                    </label>
                    <textarea
                      rows={2}
                      value={description}
                      onChange={(e) => setDescription(e.target.value)}
                      placeholder="Memory, concurrency, and file systems"
                      className="mt-1 w-full rounded-md border border-gray-300 px-3 py-1.5 text-sm focus:border-oxford focus:outline-none"
                    />
                  </div>
                  <button
                    type="submit"
                    disabled={creating}
                    className="w-full rounded-md bg-oxford px-3 py-2 text-sm font-medium text-white hover:bg-oxford-hover disabled:opacity-60"
                  >
                    {creating ? "Creating..." : "Create Course"}
                  </button>
                </form>
              </div>
            )}

            <div className="rounded-lg border border-gray-200 bg-white p-5">
              <div className="mb-3 flex items-center gap-2 text-sm font-semibold text-ink-primary">
                <KeyRound className="h-4 w-4 text-oxford" />
                Join Course via Invite Code
              </div>
              <form onSubmit={handleJoinCourse} className="space-y-3">
                <input
                  type="text"
                  required
                  value={inviteCode}
                  onChange={(e) => setInviteCode(e.target.value)}
                  placeholder="Enter 6-8 char invite code"
                  className="w-full rounded-md border border-gray-300 px-3 py-1.5 font-mono text-sm uppercase focus:border-oxford focus:outline-none"
                />
                <button
                  type="submit"
                  disabled={joining}
                  className="w-full rounded-md border border-gray-300 bg-white px-3 py-2 text-sm font-medium text-ink-primary hover:bg-stone disabled:opacity-60"
                >
                  {joining ? "Joining..." : "Join Cohort"}
                </button>
              </form>
            </div>
          </div>
        </div>
      </main>
    </div>
  );
}
