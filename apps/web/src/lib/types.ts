export type UserRole = "instructor" | "ta" | "student";

export interface UserProfile {
  id: string;
  email: string;
  full_name: string;
  default_role: string;
}

export interface AuthResponse {
  access_token: string;
  token_type: string;
  user: UserProfile;
}

export interface Course {
  id: string;
  title: string;
  code: string;
  description: string;
  invite_code: string;
  role: UserRole;
  created_at: string;
}

export interface CourseDocument {
  id: string;
  course_id: string;
  module_name: string;
  filename: string;
  file_size_bytes: number;
  page_count: number;
  chunk_count: number;
  empty_pages: number[];
  image_only_pages: number[];
  sections: string[];
  status: "queued" | "processing" | "ready" | "failed";
  error_message: string | null;
  created_at: string;
}

export interface EvidenceChunk {
  chunk_id: string;
  document_id: string;
  document_name: string;
  page_number: number;
  section_title: string | null;
  content: string;
  bboxes: number[][];
}

export interface PackSection {
  id: string;
  position: number;
  block_type: string;
  title: string;
  body_md: string;
  cited_chunk_ids: string[];
  verification_status: string;
  verification_reason: string | null;
  is_locked: boolean;
}

export interface QuizOption {
  id: string;
  text: string;
}

export interface QuizQuestion {
  id: string;
  position: number;
  question_type: "mcq" | "short_answer";
  difficulty: string;
  prompt: string;
  options: QuizOption[];
  correct_answer: string;
  explanation: string;
  cited_chunk_ids: string[];
  verification_status: string;
  verification_reason: string | null;
  distractor_flags: string[];
  is_locked: boolean;
  evidence_chunks?: Record<string, EvidenceChunk>;
}

export interface ConflictReport {
  id: string;
  topic: string;
  description: string;
  chunk_a_id: string;
  chunk_b_id: string;
  resolution_status: "unresolved" | "resolved_a" | "resolved_b" | "clarified";
  instructor_note: string | null;
}

export interface StudyPackSummary {
  id: string;
  course_id: string;
  module_name: string;
  title: string;
  topic_query: string;
  difficulty: string;
  status: "generating" | "insufficient_evidence" | "draft" | "published" | "archived" | "failed";
  version: number;
  published_at: string | null;
  created_at: string;
}

export interface StudyPackDetail extends StudyPackSummary {
  insufficient_reason: string | null;
  sections: PackSection[];
  questions: QuizQuestion[];
  conflicts: ConflictReport[];
  evidence_chunks: Record<string, EvidenceChunk>;
}

export interface JobEvent {
  job_id: string;
  status: "queued" | "running" | "completed" | "failed";
  progress_pct: number;
  current_stage: string;
  error_message: string | null;
}

export interface StudentLearnPack {
  id: string;
  course_id: string;
  module_name: string;
  title: string;
  difficulty: string;
  published_at: string | null;
  sections: Array<{
    id: string;
    position: number;
    block_type: string;
    title: string;
    body_md: string;
    cited_chunk_ids: string[];
  }>;
  questions: Array<{
    id: string;
    position: number;
    question_type: "mcq" | "short_answer";
    difficulty: string;
    prompt: string;
    options: QuizOption[];
  }>;
  evidence_chunks: Record<string, EvidenceChunk>;
}

export interface AttemptDetail {
  attempt_id: string;
  pack_id: string;
  status: "in_progress" | "submitted";
  score: number | null;
  max_score: number;
  submitted_at: string | null;
  saved_answers: Record<string, string>;
  results: Array<{
    question_id: string;
    position: number;
    question_type: string;
    prompt: string;
    student_response: string;
    correct_answer: string;
    is_correct: boolean | null;
    explanation: string;
    cited_chunk_ids: string[];
  }>;
  evidence_chunks: Record<string, EvidenceChunk>;
}

export interface PackAnalytics {
  pack_id: string;
  total_submitted_attempts: number;
  average_mcq_score_pct: number;
  concept_gaps: Array<{
    document_name: string;
    page_number: number;
    section_title: string;
    question_count: number;
    attempts_count: number;
    accuracy_pct: number;
  }>;
  question_breakdown: Array<{
    question_id: string;
    position: number;
    prompt: string;
    question_type: string;
    accuracy_pct: number | null;
    option_distribution: Record<string, number>;
  }>;
}
