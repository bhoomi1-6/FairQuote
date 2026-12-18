/** Display helpers for the conversation list. */

/** "18 Dec 2026, 14:32" in the viewer's own language and time zone. */
export function formatWhen(epochSeconds: number, locale?: string): string {
  return new Date(epochSeconds * 1000).toLocaleString(locale, {
    day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
  });
}

/** What a card shows as its title: the first thing they typed, or a placeholder for a conversation nobody has used yet. */
export const EMPTY_TITLE = "New conversation";
export const cardTitle = (preview: string | null) => preview ?? EMPTY_TITLE;
