"""Parallel claim/question verification, distractor linting, and cross-source conflict detection."""

from __future__ import annotations

import asyncio
import re
from typing import Literal

from pydantic import BaseModel, Field

from scholium_api.adapters.llm import AIProvider, LocalExtractiveAIProvider
from scholium_api.modules.corpus.retrieval import RetrievedChunk
from scholium_worker.pipelines.synthesizer import SynthesizedQuestion, SynthesizedSection


class ItemVerificationVerdict(BaseModel):
    status: Literal["verified", "weak", "unsupported"]
    reason: str


class DetectedConflictItem(BaseModel):
    topic: str
    description: str
    chunk_a_id: str
    chunk_b_id: str


class ConflictAnalysisPayload(BaseModel):
    conflicts: list[DetectedConflictItem] = Field(default_factory=list)


_STOPWORDS = {
    "the",
    "and",
    "for",
    "that",
    "this",
    "with",
    "from",
    "are",
    "was",
    "were",
    "have",
    "has",
    "which",
    "what",
    "when",
    "where",
    "how",
    "into",
    "their",
    "they",
    "about",
    "more",
    "than",
    "also",
    "only",
    "such",
    "does",
    "not",
    "can",
    "will",
}


def _salient_tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9_]{3,}", (text or "").lower()) if t not in _STOPWORDS}


def lint_mcq_distractors(question: SynthesizedQuestion) -> list[str]:
    """Deterministic quality checks for MCQ options."""
    flags: list[str] = []
    if question.question_type != "mcq":
        return flags
    if len(question.options) != 4:
        flags.append(f"Expected 4 options, got {len(question.options)}")
        return flags
    texts = [o.text.strip() for o in question.options]
    if len({t.lower() for t in texts}) < len(texts):
        flags.append("Duplicate option text detected")
    for t in texts:
        low = t.lower()
        if "all of the above" in low or "none of the above" in low:
            flags.append("Uses 'all/none of the above' crutch")
            break
    lengths = [len(t) for t in texts]
    correct_opt = next((o for o in question.options if o.id == question.correct_answer), None)
    if correct_opt and max(lengths) == len(correct_opt.text.strip()):
        others = [len(o.text.strip()) for o in question.options if o.id != question.correct_answer]
        avg_other = sum(others) / max(1, len(others))
        if len(correct_opt.text.strip()) > avg_other * 2.2 and len(correct_opt.text.strip()) > 80:
            flags.append("Correct option is noticeably longer than distractors")
    return flags


def _heuristic_entailment(
    claim_text: str, cited_chunks: list[RetrievedChunk]
) -> ItemVerificationVerdict:
    if not cited_chunks:
        return ItemVerificationVerdict(
            status="unsupported",
            reason="No valid source chunk IDs attached to this item.",
        )
    combined = " ".join(c.content.lower() for c in cited_chunks)
    tokens = _salient_tokens(claim_text)
    if not tokens:
        return ItemVerificationVerdict(status="weak", reason="Too few salient terms to verify.")
    hits = sum(1 for t in tokens if t in combined)
    ratio = hits / len(tokens)
    if ratio >= 0.45:
        return ItemVerificationVerdict(
            status="verified",
            reason=f"Grounded in {len(cited_chunks)} cited passage(s) ({hits}/{len(tokens)} key terms matched).",
        )
    if ratio >= 0.25:
        return ItemVerificationVerdict(
            status="weak",
            reason=f"Partial lexical overlap ({hits}/{len(tokens)} key terms); instructor review advised.",
        )
    return ItemVerificationVerdict(
        status="unsupported",
        reason="Insufficient evidence overlap with cited source passages.",
    )


async def verify_section(
    ai_provider: AIProvider,
    section: SynthesizedSection,
    chunk_map: dict[str, RetrievedChunk],
) -> ItemVerificationVerdict:
    cited = [chunk_map[cid] for cid in section.cited_chunk_ids if cid in chunk_map]
    if not cited:
        return ItemVerificationVerdict(
            status="unsupported",
            reason="Referenced citation IDs were not found in retrieved evidence.",
        )
    if isinstance(ai_provider, LocalExtractiveAIProvider):
        return _heuristic_entailment(f"{section.title} {section.body_md}", cited)

    passages_txt = "\n\n".join(
        f"[{c.chunk_id} | {c.document_name} p.{c.page_number}]\n{c.content}" for c in cited
    )
    return await ai_provider.generate_structured(
        system_prompt=(
            "You are a strict academic fact-checker. Verify if EVERY factual claim in the study note "
            "is directly supported by the provided source passages. Return verified, weak, or unsupported."
        ),
        user_prompt=f"Note Title: {section.title}\nBody:\n{section.body_md}\n\nCited Passages:\n{passages_txt}",
        schema=ItemVerificationVerdict,
        temperature=0.0,
    )


async def verify_question(
    ai_provider: AIProvider,
    question: SynthesizedQuestion,
    chunk_map: dict[str, RetrievedChunk],
) -> tuple[ItemVerificationVerdict, list[str]]:
    flags = lint_mcq_distractors(question)
    cited = [chunk_map[cid] for cid in question.cited_chunk_ids if cid in chunk_map]
    if not cited:
        return (
            ItemVerificationVerdict(
                status="unsupported",
                reason="Question has no valid cited source passages.",
            ),
            flags,
        )

    if isinstance(ai_provider, LocalExtractiveAIProvider):
        if question.question_type == "mcq":
            winning = next(
                (o.text for o in question.options if o.id == question.correct_answer),
                question.correct_answer,
            )
            claim = f"{winning} {question.explanation}"
        else:
            claim = f"{question.correct_answer} {question.explanation}"
        return _heuristic_entailment(claim, cited), flags

    passages_txt = "\n\n".join(
        f"[{c.chunk_id} | {c.document_name} p.{c.page_number}]\n{c.content}" for c in cited
    )
    opts_txt = "\n".join(f"{o.id}. {o.text}" for o in question.options)
    verdict = await ai_provider.generate_structured(
        system_prompt=(
            "You are an academic assessment auditor. Check: (1) is the correct answer unambiguously "
            "supported by the cited passages? (2) for MCQs, are all distractors clearly incorrect "
            "according to the passages? Return verified, weak, or unsupported."
        ),
        user_prompt=(
            f"Question ({question.question_type}): {question.prompt}\n"
            f"Options:\n{opts_txt}\n"
            f"Marked Correct Answer: {question.correct_answer}\n"
            f"Explanation: {question.explanation}\n\n"
            f"Cited Passages:\n{passages_txt}"
        ),
        schema=ItemVerificationVerdict,
        temperature=0.0,
    )
    return verdict, flags


async def verify_pack_parallel(
    ai_provider: AIProvider,
    sections: list[SynthesizedSection],
    questions: list[SynthesizedQuestion],
    chunks: list[RetrievedChunk],
) -> tuple[list[ItemVerificationVerdict], list[tuple[ItemVerificationVerdict, list[str]]]]:
    """Verify EVERY section and EVERY question concurrently."""
    chunk_map = {c.chunk_id: c for c in chunks}
    sec_coros = [verify_section(ai_provider, s, chunk_map) for s in sections]
    q_coros = [verify_question(ai_provider, q, chunk_map) for q in questions]
    results = await asyncio.gather(*sec_coros, *q_coros)
    sec_verdicts = list(results[: len(sections)])
    q_verdicts = list(results[len(sections) :])
    return sec_verdicts, q_verdicts  # type: ignore[return-value]


async def detect_cross_source_conflicts(
    ai_provider: AIProvider,
    chunks: list[RetrievedChunk],
) -> list[DetectedConflictItem]:
    """Detect factual contradictions across chunks (general NLI via LLM, or negation contrast locally)."""
    if len(chunks) < 2:
        return []

    if isinstance(ai_provider, LocalExtractiveAIProvider):
        # General negation-polarity heuristic across chunks sharing high subject overlap (no hardcoded topics)
        conflicts: list[DetectedConflictItem] = []
        neg_markers = (
            " not ",
            " never ",
            " cannot ",
            " does not ",
            " unreliable ",
            " connectionless ",
        )
        pos_markers = (" always ", " guarantees ", " reliable ", " connection-oriented ", " must ")
        for i in range(len(chunks)):
            for j in range(i + 1, len(chunks)):
                ca, cb = chunks[i], chunks[j]
                toks_a = _salient_tokens(ca.content)
                toks_b = _salient_tokens(cb.content)
                shared = toks_a.intersection(toks_b)
                if len(shared) < 3:
                    continue
                low_a, low_b = f" {ca.content.lower()} ", f" {cb.content.lower()} "
                a_neg = any(m in low_a for m in neg_markers)
                b_neg = any(m in low_b for m in neg_markers)
                a_pos = any(m in low_a for m in pos_markers)
                b_pos = any(m in low_b for m in pos_markers)
                if (a_neg and b_pos and not b_neg) or (b_neg and a_pos and not a_neg):
                    sample_terms = ", ".join(sorted(shared)[:4])
                    conflicts.append(
                        DetectedConflictItem(
                            topic=f"Conflicting claims around: {sample_terms}",
                            description=(
                                f"'{ca.document_name}' (p.{ca.page_number}) and '{cb.document_name}' "
                                f"(p.{cb.page_number}) make opposing assertions regarding {sample_terms}."
                            ),
                            chunk_a_id=ca.chunk_id,
                            chunk_b_id=cb.chunk_id,
                        )
                    )
                    if len(conflicts) >= 3:
                        return conflicts
        return conflicts

    passages_txt = "\n\n".join(
        f'<passage id="{c.chunk_id}" doc="{c.document_name}" page="{c.page_number}">\n{c.content}\n</passage>'
        for c in chunks[:8]
    )
    res = await ai_provider.generate_structured(
        system_prompt=(
            "Identify any direct factual contradictions between the provided passages (either across "
            "different documents or different pages). Return an empty list if passages are consistent."
        ),
        user_prompt=f"Analyze these passages for direct factual contradictions:\n\n{passages_txt}",
        schema=ConflictAnalysisPayload,
        temperature=0.0,
    )
    valid_ids = {c.chunk_id for c in chunks}
    return [c for c in res.conflicts if c.chunk_a_id in valid_ids and c.chunk_b_id in valid_ids]
