# Confirming DVLA and document details (frontend contract)

DVLA lookups and uploaded documents do not fill in the customer's details directly. The server stores
what it could read as **pending** values. They are not used for pricing until the session's owner
confirms them with the endpoints below. The AI agent has no tool that confirms anything.

Both endpoints need the usual `Authorization: Bearer ...` header and return **404** for a session the
caller doesn't own.

## When to show the card

Show a "Confirm these details" card whenever there are pending values. Fetch them:
- after every chat reply (cheap: one small GET), and
- after `POST /chat/upload`, whose response also includes `intake_pending` (the field names).

## `GET /sessions/{id}/intake/pending`

```json
{
  "version": "9f2c1a7b3d4e5f60",
  "pending": [
    {"field": "year", "value": 2018, "source": "dvla"},
    {"field": "insurance_grade", "value": 6, "source": "dvla"},
    {"field": "age", "value": 41, "source": "document"}
  ]
}
```

`version` identifies exactly this set. Send it back unchanged when confirming. An empty `pending`
list means there is nothing to show.

## `POST /sessions/{id}/intake/confirm`

```json
{
  "version": "9f2c1a7b3d4e5f60",
  "confirm": ["year", "insurance_grade"],
  "corrections": {"age": 42}
}
```

- `confirm`: pending fields the customer accepted as shown.
- `corrections`: pending fields the customer edited, with the new value. Corrected fields count as confirmed.
  Values go through the same normalisation and validation as chat input.
- Both lists may only name fields that are currently pending.

| Status | Meaning | What the card should do |
|---|---|---|
| 200 | Saved. Body: `{"confirmed": [...], "ready": bool, "version": ..., "pending": [...]}` (what is still pending). `ready` is true when nothing else is missing | Close the card. Only if `ready` is true, send the follow-up message below; otherwise let the customer carry on typing |
| 409 | The pending set changed since the card was loaded (for example a new lookup) | Reload with GET and show the new values |
| 422 | `detail.problems` lists `{field, kind, reason}` for rejected corrections, or a string if a field wasn't pending / nothing was sent | Show the reason next to the field, keep the card open |
| 404 | Not the session's owner, or no such session | Treat as an error |

Fields the customer types directly into the chat need no confirmation.

## Card behaviour

- One row per pending field: label, editable value, and where it came from ("From your DVLA lookup",
  "From your uploaded document").
- A single "Confirm" button posts every row: unchanged rows in `confirm`, edited rows in `corrections`.
- After a 200 with `ready: true`, tell the agent by sending a chat message (marked `"kind": "app_confirmation"`); it then
  finalises and quotes. With `ready: false` don't send anything: the customer still has details to give, and a message
  here would only make the assistant ask for them all again. It sees what was confirmed the next time they write. A new DVLA lookup or upload replaces the pending values for its source and clears their confirmation.
