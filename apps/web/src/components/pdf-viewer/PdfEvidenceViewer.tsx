"use client";

import { useEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, FileText, ZoomIn, ZoomOut } from "lucide-react";
import { api } from "@/lib/api";

export interface PdfHighlightTarget {
  documentId: string;
  documentName: string;
  pageNumber: number;
  sectionTitle?: string | null;
  bboxes: number[][];
}

interface PdfRenderTask {
  promise: Promise<void>;
  cancel: () => void;
}

interface PdfPageProxy {
  getViewport: (opts: { scale: number }) => { width: number; height: number };
  render: (opts: {
    canvasContext: CanvasRenderingContext2D;
    viewport: { width: number; height: number };
  }) => PdfRenderTask;
}

interface PdfDocProxy {
  numPages: number;
  getPage: (pageNumber: number) => Promise<PdfPageProxy>;
}

export function PdfEvidenceViewer({
  target,
}: {
  target: PdfHighlightTarget | null;
}) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [pdfDoc, setPdfDoc] = useState<PdfDocProxy | null>(null);
  const [numPages, setNumPages] = useState(0);
  const [currentPage, setCurrentPage] = useState(1);
  const [scale, setScale] = useState(1.15);
  const [canvasSize, setCanvasSize] = useState<{ width: number; height: number }>({
    width: 0,
    height: 0,
  });
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const loadedDocIdRef = useRef<string | null>(null);
  const renderTaskRef = useRef<PdfRenderTask | null>(null);

  // Load PDF document when target.documentId changes
  useEffect(() => {
    if (!target?.documentId) return;
    setCurrentPage(Math.max(1, target.pageNumber || 1));

    if (loadedDocIdRef.current === target.documentId && pdfDoc) {
      return;
    }

    let cancelled = false;
    async function loadPdf() {
      if (!target) return;
      setLoading(true);
      setError(null);
      try {
        const viewData = await api.getDocumentViewUrl(target.documentId);
        const pdfjs = await import("pdfjs-dist");
        pdfjs.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.js";
        const loadingTask = pdfjs.getDocument(viewData.url);
        const doc = (await loadingTask.promise) as unknown as PdfDocProxy;
        if (cancelled) return;
        loadedDocIdRef.current = target.documentId;
        setPdfDoc(doc);
        setNumPages(doc.numPages);
        setCurrentPage(Math.min(Math.max(1, target.pageNumber || 1), doc.numPages));
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Failed to load PDF document.");
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    loadPdf();
    return () => {
      cancelled = true;
    };
  }, [target, pdfDoc]);

  // Render active page onto canvas with clean renderTask cancellation
  useEffect(() => {
    if (!pdfDoc || !canvasRef.current) return;
    let cancelled = false;

    async function renderPage() {
      if (!pdfDoc) return;
      try {
        if (renderTaskRef.current) {
          renderTaskRef.current.cancel();
          renderTaskRef.current = null;
        }
        const page = await pdfDoc.getPage(currentPage);
        if (cancelled || !canvasRef.current) return;
        const viewport = page.getViewport({ scale });
        const canvas = canvasRef.current;
        const ctx = canvas.getContext("2d");
        if (!ctx) return;

        const dpr = window.devicePixelRatio || 1;
        canvas.width = Math.floor(viewport.width * dpr);
        canvas.height = Math.floor(viewport.height * dpr);
        canvas.style.width = `${Math.floor(viewport.width)}px`;
        canvas.style.height = `${Math.floor(viewport.height)}px`;
        setCanvasSize({
          width: Math.floor(viewport.width),
          height: Math.floor(viewport.height),
        });

        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        const task = page.render({ canvasContext: ctx, viewport });
        renderTaskRef.current = task;
        await task.promise;
      } catch (err) {
        if (
          !cancelled &&
          !(err instanceof Error && err.name === "RenderingCancelledException")
        ) {
          setError(err instanceof Error ? err.message : "Failed to render PDF page.");
        }
      }
    }

    renderPage();
    return () => {
      cancelled = true;
      if (renderTaskRef.current) {
        renderTaskRef.current.cancel();
        renderTaskRef.current = null;
      }
    };
  }, [pdfDoc, currentPage, scale]);

  if (!target) {
    return (
      <div className="flex h-full min-h-[480px] flex-col items-center justify-center rounded-lg border border-dashed border-gray-300 bg-stone/60 p-8 text-center">
        <FileText className="mb-3 h-10 w-10 text-ink-muted" />
        <p className="text-sm font-medium text-ink-primary">Evidence Proof Canvas</p>
        <p className="mt-1 max-w-xs text-xs text-ink-muted">
          Click any citation pill on a study note or quiz question to jump directly to the
          highlighted passage in the source PDF.
        </p>
      </div>
    );
  }

  const showHighlights =
    target.pageNumber === currentPage && target.bboxes && target.bboxes.length > 0;

  return (
    <div className="flex h-full flex-col overflow-hidden rounded-lg border border-gray-200 bg-white shadow-sm">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-gray-200 bg-stone px-3 py-2">
        <div className="min-w-0">
          <div className="truncate text-xs font-semibold text-ink-primary">
            {target.documentName}
          </div>
          {target.sectionTitle && (
            <div className="truncate text-[11px] text-ink-muted">{target.sectionTitle}</div>
          )}
        </div>

        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
            disabled={currentPage <= 1}
            className="rounded border border-gray-200 bg-white p-1 text-ink-secondary hover:bg-gray-50 disabled:opacity-40"
            aria-label="Previous page"
          >
            <ChevronLeft className="h-3.5 w-3.5" />
          </button>
          <span className="px-1.5 font-mono text-xs text-ink-primary">
            {currentPage} / {numPages || "?"}
          </span>
          <button
            type="button"
            onClick={() => setCurrentPage((p) => Math.min(numPages || p, p + 1))}
            disabled={!numPages || currentPage >= numPages}
            className="rounded border border-gray-200 bg-white p-1 text-ink-secondary hover:bg-gray-50 disabled:opacity-40"
            aria-label="Next page"
          >
            <ChevronRight className="h-3.5 w-3.5" />
          </button>

          <div className="mx-1 h-4 w-px bg-gray-300" />

          <button
            type="button"
            onClick={() => setScale((s) => Math.max(0.7, Number((s - 0.15).toFixed(2))))}
            className="rounded border border-gray-200 bg-white p-1 text-ink-secondary hover:bg-gray-50"
            aria-label="Zoom out"
          >
            <ZoomOut className="h-3.5 w-3.5" />
          </button>
          <span className="w-10 text-center font-mono text-[11px] text-ink-secondary">
            {Math.round(scale * 100)}%
          </span>
          <button
            type="button"
            onClick={() => setScale((s) => Math.min(2.0, Number((s + 0.15).toFixed(2))))}
            className="rounded border border-gray-200 bg-white p-1 text-ink-secondary hover:bg-gray-50"
            aria-label="Zoom in"
          >
            <ZoomIn className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* PDF Canvas + Bounding Box Highlight Overlays */}
      <div className="relative flex-1 overflow-auto bg-gray-100 p-4">
        {loading && (
          <div className="mb-3 rounded-md border border-indigo-200 bg-oxford-tint px-3 py-2 text-xs text-oxford">
            Loading source PDF page...
          </div>
        )}
        {error && (
          <div className="mb-3 rounded-md border border-red-200 bg-crimson-bg px-3 py-2 text-xs text-crimson">
            {error}
          </div>
        )}
        <div
          className="relative mx-auto shadow-md bg-white"
          style={{
            width: canvasSize.width || "auto",
            height: canvasSize.height || "auto",
          }}
        >
          <canvas ref={canvasRef} className="block" />
          {showHighlights &&
            canvasSize.width > 0 &&
            target.bboxes.map((rect, idx) => {
              const [x0, y0, x1, y1] = rect;
              return (
                <div
                  key={idx}
                  style={{
                    left: `${x0 * 100}%`,
                    top: `${y0 * 100}%`,
                    width: `${Math.max(0.01, x1 - x0) * 100}%`,
                    height: `${Math.max(0.01, y1 - y0) * 100}%`,
                  }}
                  className="pointer-events-none absolute rounded-[2px] border border-amber-500/70 bg-amber-300/35"
                />
              );
            })}
        </div>
      </div>
    </div>
  );
}
