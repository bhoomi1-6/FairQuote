# AgentCore Memory

The chat window shows the conversation from **Bedrock AgentCore Memory**. Each message is stored there as an *event*,
under an *actor* (one per user) and a *session* (one per conversation). The database tables (`customer_messages`,
`assistant_messages`) are separate: they are what the intake checks use, not what the chat window shows.

FairQuote's ids in AgentCore:

| In AgentCore | Value |
|---|---|
| memory | `MEM_ID` from `.env` |
| actor | `u-` + the first 32 hex characters of the SHA-256 of the user's id |
| session | `s-` + the FairQuote session id (the `?sid=` value in the page URL) |

## Look at what is stored

Read-only. Message text is hidden unless you ask for it, because it is customer data.

```bash
cd underwriting-agentic-service
venv/bin/python scripts/show_agentcore_memory.py                         # every actor and how many events per session
venv/bin/python scripts/show_agentcore_memory.py --session <sid>         # one conversation
venv/bin/python scripts/show_agentcore_memory.py --session <sid> --text  # ...with the messages
```

The same with the AWS CLI (it needs credentials configured; `MEM_ID` is in `.env`):

```bash
aws bedrock-agentcore list-actors   --memory-id <MEM_ID> --region <region>
aws bedrock-agentcore list-sessions --memory-id <MEM_ID> --actor-id <actor> --region <region>
aws bedrock-agentcore list-events   --memory-id <MEM_ID> --actor-id <actor> --session-id s-<sid> --include-payloads --region <region>
```

The AWS console (Amazon Bedrock AgentCore -> Memory) shows the memory resource and its settings. For the individual
events, use the script or the CLI.

## Deleting

Deleting a conversation in the app removes its database rows **and** its AgentCore events (`DeleteEvent`). If AWS can't
be reached at that moment, the database copy is still deleted and the API reports `"memory_purged": false`. To remove
leftovers by hand:

```bash
aws bedrock-agentcore delete-event --memory-id <MEM_ID> --actor-id <actor> --session-id s-<sid> --event-id <id> --region <region>
```

To check a delete worked, run the script with `--session <sid>` before and after: it should go from N events to none.

## Not covered

If the memory resource also has *long-term memory* strategies, AgentCore may keep extracted summaries ("memory records")
separately from the events. Deleting a conversation does not remove those. They are listed with `list-memory-records`
and removed with `delete-memory-record`.

## Cleaning up leftovers

Conversations deleted before the app purged AgentCore (and anything the database no longer has) can still sit in memory.

```bash
cd underwriting-agentic-service
venv/bin/python scripts/show_agentcore_memory.py --prune          # dry run: lists orphaned sessions
venv/bin/python scripts/show_agentcore_memory.py --prune --yes    # deletes their events
```

It compares AgentCore against the `sessions` table of the database in `DATABASE_URL` and prints which database it used, so check
that it says Postgres before `--yes`. It refuses to run if that database has no sessions. Add `--legacy` to include the old
`orchestrator_*` prototype entries. Empty session shells stay listed; AgentCore has no way to remove them.
