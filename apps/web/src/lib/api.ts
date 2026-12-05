import type {
  AttemptDetail,
  AuthResponse,
  ConflictReport,
  Course,
  CourseDocument,
  EvidenceChunk,
  JobEvent,
  PackAnalytics,
  PackSection,
  QuizQuestion,
  StudentLearnPack,
  StudyPackDetail,
  StudyPackSummary,
  UserProfile,
} from "./types";

const API_BASE = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\/$/, "");
const TOKEN_KEY = "scholium_jwt_token";
const USER_KEY = "scholium_user_profile";

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

export function getStoredToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(TOKEN_KEY);
}

export function getStoredUser(): UserProfile | null {
  if (typeof window === "undefined") return null;
  const raw = window.localStorage.getItem(USER_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw) as UserProfile;
  } catch {
    return null;
  }
}

export function storeAuthSession(auth: AuthResponse): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(TOKEN_KEY, auth.access_token);
  window.localStorage.setItem(USER_KEY, JSON.stringify(auth.user));
}

export function clearAuthSession(): void {
  if (typeof window === "undefined") return;
  window.localStorage.removeItem(TOKEN_KEY);
  window.localStorage.removeItem(USER_KEY);
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getStoredToken();
  const headers = new Headers(init.headers);
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers,
  });

  if (!res.ok) {
    if (res.status === 401 && path !== "/v1/auth/login") {
      clearAuthSession();
    }
    let msg = `Request failed (${res.status})`;
    try {
      const errBody = await res.json();
      msg = errBody.message || errBody.detail || msg;
    } catch {
      // ignore non-json
    }
    throw new ApiError(msg, res.status);
  }
  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

export const api = {
  health: () => request<Record<string, unknown>>("/v1/health"),

  register: (payload: {
    email: string;
    full_name: string;
    password: string;
    default_role: "instructor" | "student";
  }) =>
    request<AuthResponse>("/v1/auth/register", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  login: (payload: { email: string; password: string }) =>
    request<AuthResponse>("/v1/auth/login", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  me: () => request<UserProfile>("/v1/auth/me"),

  listCourses: () => request<Course[]>("/v1/courses"),

  getCourse: (courseId: string) => request<Course>(`/v1/courses/${courseId}`),

  createCourse: (payload: { title: string; code: string; description: string }) =>
    request<Course>("/v1/courses", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  joinCourse: (inviteCode: string) =>
    request<Course>("/v1/courses/join", {
      method: "POST",
      body: JSON.stringify({ invite_code: inviteCode }),
    }),

  listDocuments: (courseId: string) =>
    request<CourseDocument[]>(`/v1/courses/${courseId}/documents`),

  uploadDocument: (courseId: string, file: File, moduleName: string) => {
    const form = new FormData();
    form.append("file", file);
    form.append("module_name", moduleName);
    return request<{
      document: CourseDocument;
      job_id: string | null;
      duplicate: boolean;
      message: string;
    }>(`/v1/courses/${courseId}/documents`, {
      method: "POST",
      body: form,
    });
  },

  deleteDocument: (documentId: string) =>
    request<{ deleted: boolean }>(`/v1/documents/${documentId}`, { method: "DELETE" }),

  getDocumentViewUrl: (documentId: string) =>
    request<{ document_id: string; filename: string; url: string }>(
      `/v1/documents/${documentId}/view-url`
    ),

  searchCorpus: (courseId: string, query: string) =>
    request<{
      query: string;
      sufficient_evidence: boolean;
      reason: string;
      chunks: Array<EvidenceChunk & { combined_score: number }>;
    }>(`/v1/courses/${courseId}/search`, {
      method: "POST",
      body: JSON.stringify({ query, top_k: 6 }),
    }),

  listCoursePacks: (courseId: string) =>
    request<StudyPackSummary[]>(`/v1/courses/${courseId}/packs`),

  generatePack: (
    courseId: string,
    payload: {
      module_name: string;
      topic_query: string;
      difficulty: "Easy" | "Medium" | "Hard";
      mcq_count: number;
      short_answer_count: number;
      document_ids: string[];
    }
  ) =>
    request<{ pack_id: string; job_id: string; status: string }>(
      `/v1/courses/${courseId}/packs/generate`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),

  getPackStudio: (packId: string) => request<StudyPackDetail>(`/v1/packs/${packId}`),

  updateSection: (
    packId: string,
    sectionId: string,
    payload: { title?: string; body_md?: string; is_locked?: boolean }
  ) =>
    request<PackSection>(`/v1/packs/${packId}/sections/${sectionId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  updateQuestion: (
    packId: string,
    questionId: string,
    payload: {
      prompt?: string;
      options?: Array<{ id: string; text: string }>;
      correct_answer?: string;
      explanation?: string;
      is_locked?: boolean;
    }
  ) =>
    request<QuizQuestion>(`/v1/packs/${packId}/questions/${questionId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  regenerateQuestion: (packId: string, questionId: string, instruction: string) =>
    request<QuizQuestion>(`/v1/packs/${packId}/questions/${questionId}/regenerate`, {
      method: "POST",
      body: JSON.stringify({ instruction }),
    }),

  resolveConflict: (
    packId: string,
    conflictId: string,
    payload: { resolution_status: "resolved_a" | "resolved_b" | "clarified"; instructor_note: string }
  ) =>
    request<ConflictReport>(`/v1/packs/${packId}/conflicts/${conflictId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  publishPack: (packId: string) =>
    request<StudyPackSummary>(`/v1/packs/${packId}/publish`, { method: "POST" }),

  getLearnPack: (packId: string) => request<StudentLearnPack>(`/v1/packs/${packId}/learn`),

  startAttempt: (packId: string, forceNew = false) =>
    request<{
      attempt_id: string;
      pack_id: string;
      status: string;
      saved_answers: Record<string, string>;
    }>(`/v1/packs/${packId}/attempts${forceNew ? "?force_new=true" : ""}`, { method: "POST" }),

  getMyLatestAttempt: (packId: string) =>
    request<AttemptDetail | null>(`/v1/packs/${packId}/my-latest-attempt`),

  saveAnswers: (attemptId: string, answers: Record<string, string>) =>
    request<{ saved: boolean }>(`/v1/attempts/${attemptId}/answers`, {
      method: "PUT",
      body: JSON.stringify({ answers }),
    }),

  submitAttempt: (attemptId: string) =>
    request<AttemptDetail>(`/v1/attempts/${attemptId}/submit`, { method: "POST" }),

  getPackAnalytics: (packId: string) => request<PackAnalytics>(`/v1/packs/${packId}/analytics`),
};

export async function subscribeJobProgress(
  jobId: string,
  onEvent: (evt: JobEvent) => void
): Promise<void> {
  const token = getStoredToken();
  const res = await fetch(`${API_BASE}/v1/jobs/${jobId}/events`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!res.ok || !res.body) {
    throw new Error("Could not connect to job stream.");
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const parts = buffer.split("\n\n");
    buffer = parts.pop() || "";
    for (const part of parts) {
      const line = part
        .split("\n")
        .find((l) => l.startsWith("data: "));
      if (!line) continue;
      try {
        const parsed = JSON.parse(line.slice(6)) as JobEvent;
        onEvent(parsed);
        if (parsed.status === "completed" || parsed.status === "failed") {
          return;
        }
      } catch {
        // ignore malformed chunk
      }
    }
  }
}
