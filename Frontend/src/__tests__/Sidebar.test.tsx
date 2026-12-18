import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { Sidebar } from "@/components/Sidebar";
import { cardTitle, formatWhen } from "@/lib/conversations";
import type { SessionSummary } from "@/lib/types";

const WHEN = 1_797_033_600;               // 12 Dec 2026
const A: SessionSummary = { session_id: "a", created_at: WHEN, preview: "I want a quote for my Corolla" };
const B: SessionSummary = { session_id: "b", created_at: WHEN - 86_400, preview: "Do you cover young drivers?" };
const EMPTY: SessionSummary = { session_id: "c", created_at: WHEN + 60, preview: null };

function setup(props: Partial<React.ComponentProps<typeof Sidebar>> = {}) {
  const handlers = { onClose: vi.fn(), onSelect: vi.fn(), onNew: vi.fn(), onDelete: vi.fn().mockResolvedValue(undefined) };
  const user = userEvent.setup();
  render(<Sidebar conversations={[A, B]} limit={5} activeId="a" busy={false} open={false} {...handlers} {...props} />);
  return { user, ...handlers };
}

describe("the conversation cards", () => {
  it("show the first message and when each conversation started", () => {
    setup();
    const list = screen.getByRole("list");
    expect(within(list).getByText("I want a quote for my Corolla")).toBeInTheDocument();
    expect(within(list).getByText("Do you cover young drivers?")).toBeInTheDocument();
    expect(within(list).getAllByText(/2026/)).toHaveLength(2);              // a date and time on each
    expect(screen.getByText("2 of 5 conversations")).toBeInTheDocument();
  });

  it("show a placeholder for a conversation nobody has typed in yet", () => {
    setup({ conversations: [EMPTY], activeId: "c" });
    expect(within(screen.getByRole("list")).getByText("New conversation")).toBeInTheDocument();
  });

  it("say so when there are none", () => {
    setup({ conversations: [], activeId: null });
    expect(screen.getByText("No conversations yet.")).toBeInTheDocument();
    expect(screen.getByText("0 of 5 conversations")).toBeInTheDocument();
  });

  it("mark the open one", () => {
    setup();
    const open = screen.getByRole("button", { name: /^I want a quote/ });
    expect(open).toHaveAttribute("aria-current", "true");
    expect(screen.getByRole("button", { name: /^Do you cover young drivers/ })).not.toHaveAttribute("aria-current");
  });

  it("open a conversation when clicked", async () => {
    const { user, onSelect } = setup();
    await user.click(screen.getByRole("button", { name: /^Do you cover young drivers/ }));
    expect(onSelect).toHaveBeenCalledWith("b");
  });

  it("start a new conversation from the top button", async () => {
    const { user, onNew } = setup();
    await user.click(screen.getByRole("button", { name: "+ New conversation" }));
    expect(onNew).toHaveBeenCalledTimes(1);
  });
});

describe("deleting a card", () => {
  it("asks first, and only deletes when confirmed", async () => {
    const { user, onDelete } = setup();
    await user.click(screen.getByRole("button", { name: "Delete conversation: Do you cover young drivers?" }));
    expect(screen.getByText(/Delete this conversation\?/)).toBeInTheDocument();
    expect(onDelete).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Yes, delete" }));
    expect(onDelete).toHaveBeenCalledWith("b");
    expect(screen.queryByText(/Delete this conversation\?/)).toBeNull();     // back to the normal card
  });

  it("can be cancelled", async () => {
    const { user, onDelete } = setup();
    await user.click(screen.getByRole("button", { name: /Delete conversation: I want a quote/ }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onDelete).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: /^I want a quote/ })).toBeInTheDocument();
  });

  it("only one card asks at a time, and the others keep their buttons", async () => {
    const { user } = setup();
    await user.click(screen.getByRole("button", { name: /Delete conversation: I want a quote/ }));
    expect(screen.getAllByText(/Delete this conversation\?/)).toHaveLength(1);
    expect(screen.getByRole("button", { name: /Delete conversation: Do you cover/ })).toBeInTheDocument();
  });

  it("gives every card its own small delete button, named after its message", () => {
    setup({ conversations: [A, B, EMPTY] });
    expect(screen.getAllByRole("button", { name: /^Delete conversation:/ })).toHaveLength(3);
    expect(screen.getByRole("button", { name: "Delete conversation: New conversation" })).toBeInTheDocument();
  });
});

describe("while a reply is being written", () => {
  it("blocks starting, switching to another conversation, and deleting the open one", () => {
    setup({ busy: true });
    expect(screen.getByRole("button", { name: "+ New conversation" })).toBeDisabled();
    expect(screen.getByRole("button", { name: /^Do you cover young drivers/ })).toBeDisabled();
    expect(screen.getByRole("button", { name: /Delete conversation: I want a quote/ })).toBeDisabled();
  });

  it("still allows deleting a different conversation", () => {
    setup({ busy: true });
    expect(screen.getByRole("button", { name: /Delete conversation: Do you cover/ })).toBeEnabled();
  });
});

describe("on a small screen", () => {
  it("slides out when open and closes from the backdrop", async () => {
    const { user, onClose } = setup({ open: true });
    expect(screen.getByRole("complementary", { name: "Conversations" })).toHaveClass("translate-x-0");
    await user.click(document.querySelector(".fixed.inset-0") as HTMLElement);
    expect(onClose).toHaveBeenCalled();
  });

  it("is tucked away when closed (and always shown on wide screens)", () => {
    setup({ open: false });
    const panel = screen.getByRole("complementary", { name: "Conversations" });
    expect(panel).toHaveClass("-translate-x-full");
    expect(panel).toHaveClass("md:translate-x-0");
    expect(document.querySelector(".fixed.inset-0")).toBeNull();
  });
});

describe("display helpers", () => {
  it("format the time in the viewer's language", () => {
    expect(formatWhen(WHEN, "en-GB")).toMatch(/^\d{1,2} Dec 2026, \d{2}:\d{2}$/);
    expect(formatWhen(WHEN, "en-US")).toMatch(/Dec \d{1,2}, 2026/);
  });

  it("use the first message as the title, with a placeholder when there isn't one", () => {
    expect(cardTitle("hello")).toBe("hello");
    expect(cardTitle(null)).toBe("New conversation");
  });
});
