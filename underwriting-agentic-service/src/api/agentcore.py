"""Removing a conversation from AgentCore Memory, where the app stores what the chat window shows.

AgentCore keeps each message as an "event" under an actor and a session. Deleting a conversation in FairQuote now deletes
its events there too. (An earlier note in the code said AgentCore had no delete operation; it has DeleteEvent.)
"""
import logging
import os
from typing import Optional

import boto3

from src.api.sessions import memory_ids

logger = logging.getLogger("fairquote.agentcore")

MAX_EVENTS = 10_000          # a safety stop; a conversation has a few hundred at most


def _paged(call, key: str, **kwargs):
    """Yield every item of a paginated AWS list call."""
    token = None
    while True:
        page = call(**kwargs, **({"nextToken": token} if token else {}))
        yield from page.get(key, [])
        token = page.get("nextToken")
        if not token:
            return


def list_actors(client, memory_id: str):
    return _paged(client.list_actors, "actorSummaries", memoryId=memory_id, maxResults=100)


def list_sessions(client, memory_id: str, actor_id: str):
    return _paged(client.list_sessions, "sessionSummaries", memoryId=memory_id, actorId=actor_id, maxResults=100)


def list_events(client, memory_id: str, actor_id: str, session_id: str, include_payloads: bool = False):
    return _paged(client.list_events, "events", memoryId=memory_id, actorId=actor_id, sessionId=session_id,
                  includePayloads=include_payloads, maxResults=100)


def event_messages(event: dict):
    """(role, text) for each message in an event's payload. State blobs are shown as '(state)'."""
    out = []
    for item in event.get("payload", []):
        conversational = item.get("conversational")
        if conversational:
            out.append((str(conversational.get("role", "?")), (conversational.get("content") or {}).get("text", "")))
        elif "blob" in item:
            out.append(("STATE", "(state)"))
    return out

def purge_session(session_id: str, owner_id: str, client=None, memory_id: Optional[str] = None) -> int:
    """Delete every AgentCore event of this conversation. Returns how many were deleted (0 if memory isn't configured)."""
    memory_id = memory_id or os.getenv("MEM_ID")
    if not memory_id:
        return 0
    actor_id, memory_session_id = memory_ids(session_id, owner_id)
    client = client or boto3.client("bedrock-agentcore", region_name=os.getenv("AWS_REGION", "us-east-1"))
    base = {"memoryId": memory_id, "actorId": actor_id, "sessionId": memory_session_id}

    # list everything first: deleting while paging can skip items
    event_ids = []
    for event in list_events(client, memory_id, actor_id, memory_session_id):
        event_ids.append(event["eventId"])
        if len(event_ids) >= MAX_EVENTS:
            break
    for event_id in event_ids:
        client.delete_event(**base, eventId=event_id)
    logger.info("Deleted %d AgentCore event(s) for session %s", len(event_ids), session_id)
    return len(event_ids)
