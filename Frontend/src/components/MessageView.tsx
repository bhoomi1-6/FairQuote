import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { ChatMessage } from "@/lib/types";

/** Assistant text is Markdown. react-markdown renders no raw HTML, and unsafe link schemes are dropped. */
export function Markdown({ children }: { children: string }) {
  return (
    <div className="markdown">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{ a: (props) => <a {...props} target="_blank" rel="noopener noreferrer" /> }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}

export function MessageView({ message }: { message: ChatMessage }) {
  switch (message.role) {
    case "user":
      return (
        <div className="flex justify-end">
          <p className="max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-accent px-4 py-2.5 text-accent-foreground">
            {message.content}
          </p>
        </div>
      );
    case "notice":
      return (
        <p role="status" className="whitespace-pre-line rounded-xl border border-warn-border bg-warn-bg px-4 py-3 text-sm text-warn-fg">
          {message.content}
        </p>
      );
    case "info":
      return (
        <p role="status" className="whitespace-pre-line rounded-xl border border-border px-4 py-2.5 text-sm text-muted">
          ✓ {message.content}
        </p>
      );
    case "error":
      return (
        <p role="alert" className="whitespace-pre-line rounded-xl bg-error-bg px-4 py-3 text-sm text-error-fg">
          {message.content}
        </p>
      );
    default:
      return (
        <div className="max-w-[92%] rounded-2xl rounded-bl-md border border-border bg-card px-4 py-3">
          <Markdown>{message.content}</Markdown>
        </div>
      );
  }
}
