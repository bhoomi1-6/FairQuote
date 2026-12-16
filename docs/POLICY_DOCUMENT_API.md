# Policy document (frontend contract)

The policy document is stored by the backend when the policy agent finishes. It reaches the customer
from the backend's store, never from the assistant's chat text, so the assistant only summarises it.

## In the chat response

`POST /chat` (and `/chat/upload`) return `documents`, filled by the server, and only when a policy was
generated during that turn and is still current:

```json
{"message": "...", "documents": [{"type": "policy", "url": "/sessions/<id>/policy", "policy_type": "COMP"}]}
```

When `documents` has a `policy` entry, show the document (the app fetches it from `url`).

## `GET /sessions/{id}/policy`

Owner only (404 for anyone else, or if no document has been generated yet).

| Request | Response |
|---|---|
| `GET /sessions/{id}/policy` | `{"session_id", "policy_type", "generated_at", "markdown"}` |
| `GET /sessions/{id}/policy?format=markdown` | the Markdown as a download (`Content-Disposition: attachment`) |
| any other `format` (including `pdf`) | 422. No PDF library is in the dependencies, so PDF isn't offered. |

**409** means the customer's details changed after the document was generated (it is stale). Don't show the
old text; tell the customer to ask for a new policy document. Asking the assistant again generates one.
