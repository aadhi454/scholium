import { AlertTriangle, CheckCircle2, Pencil, ShieldAlert, Clock } from "lucide-react";

export function VerificationBadge({
  status,
  reason,
}: {
  status: string;
  reason?: string | null;
}) {
  const norm = (status || "pending").toLowerCase();

  if (norm === "verified") {
    return (
      <span
        title={reason || "Verified against cited passages"}
        className="inline-flex items-center gap-1 rounded-full bg-sage-bg px-2.5 py-0.5 text-xs font-medium text-sage border border-emerald-200"
      >
        <CheckCircle2 className="h-3.5 w-3.5" />
        Verified
      </span>
    );
  }
  if (norm === "weak") {
    return (
      <span
        title={reason || "Weak evidential support; review recommended"}
        className="inline-flex items-center gap-1 rounded-full bg-ochre-bg px-2.5 py-0.5 text-xs font-medium text-ochre border border-amber-200"
      >
        <AlertTriangle className="h-3.5 w-3.5" />
        Weak Support
      </span>
    );
  }
  if (norm === "unsupported") {
    return (
      <span
        title={reason || "Unsupported by cited passages"}
        className="inline-flex items-center gap-1 rounded-full bg-crimson-bg px-2.5 py-0.5 text-xs font-medium text-crimson border border-red-200"
      >
        <ShieldAlert className="h-3.5 w-3.5" />
        Unsupported
      </span>
    );
  }
  if (norm === "edited_by_human") {
    return (
      <span
        title="Edited directly by instructor"
        className="inline-flex items-center gap-1 rounded-full bg-oxford-tint px-2.5 py-0.5 text-xs font-medium text-oxford border border-indigo-200"
      >
        <Pencil className="h-3.5 w-3.5" />
        Instructor Edited
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-full bg-stone px-2.5 py-0.5 text-xs font-medium text-ink-secondary border border-gray-200">
      <Clock className="h-3.5 w-3.5" />
      {status}
    </span>
  );
}
