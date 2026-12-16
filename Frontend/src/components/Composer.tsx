"use client";

import { useRef, useState, type FormEvent, type KeyboardEvent } from "react";

// Vercel rejects request bodies over about 4.5 MB before they reach the app, so stay under it.
export const MAX_UPLOAD_BYTES = 4 * 1024 * 1024;
const ACCEPTED_TYPES = ["application/pdf", "image/png", "image/jpeg"];

export function checkUpload(file: Pick<File, "type" | "size">): string | null {
  if (!ACCEPTED_TYPES.includes(file.type)) return "Please choose a PDF, PNG or JPEG file.";
  if (file.size > MAX_UPLOAD_BYTES) return "That file is over 4 MB. Please choose a smaller one.";
  if (file.size === 0) return "That file is empty.";
  return null;
}

interface Props {
  busy: boolean;
  onSend: (text: string) => void;
  onUpload: (file: File) => void;
}

export function Composer({ busy, onSend, onUpload }: Props) {
  const [text, setText] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  function submit(event?: FormEvent) {
    event?.preventDefault();
    const value = text.trim();
    if (!value || busy) return;
    setText("");
    onSend(value);
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      submit();
    }
  }

  function choose(chosen: File | undefined) {
    if (!chosen) return;
    const problem = checkUpload(chosen);
    setFileError(problem);
    setFile(problem ? null : chosen);
  }

  function upload() {
    if (!file || busy) return;
    onUpload(file);
    setFile(null);
    if (fileInput.current) fileInput.current.value = "";
  }

  return (
    <div className="space-y-2">
      {(file || fileError) && (
        <div className="flex flex-wrap items-center gap-2 text-sm">
          {file && (
            <>
              <span className="rounded-full border border-border bg-card px-3 py-1">📎 {file.name}</span>
              <button type="button" onClick={upload} disabled={busy}
                className="rounded-lg bg-accent px-3 py-1 text-accent-foreground disabled:opacity-60">
                Upload document
              </button>
              <button type="button" onClick={() => setFile(null)} className="text-muted underline">Remove</button>
            </>
          )}
          {fileError && <span role="alert" className="text-error-fg">{fileError}</span>}
        </div>
      )}
      <form onSubmit={submit} className="flex items-end gap-2">
        <input
          ref={fileInput}
          type="file"
          hidden
          aria-label="Choose a document"
          accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg"
          onChange={(e) => choose(e.target.files?.[0])}
        />
        <button type="button" onClick={() => fileInput.current?.click()} aria-label="Attach a document"
          className="rounded-xl border border-border bg-card px-3 py-2.5 text-lg" title="Attach your driving licence or other document">
          📎
        </button>
        <textarea
          aria-label="Your message"
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={onKeyDown}
          rows={1}
          maxLength={8000}
          placeholder="Ask about insurance, upload a document, or get a quote…"
          className="max-h-40 min-h-[2.75rem] flex-1 resize-y rounded-xl border border-border bg-card px-4 py-2.5 text-sm"
        />
        <button type="submit" disabled={busy || !text.trim()}
          className="rounded-xl bg-accent px-5 py-2.5 text-sm font-medium text-accent-foreground disabled:opacity-50">
          Send
        </button>
      </form>
    </div>
  );
}
