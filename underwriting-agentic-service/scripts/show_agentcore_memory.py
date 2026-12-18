"""Look at what FairQuote has stored in AgentCore Memory. Read-only.

    python scripts/show_agentcore_memory.py                      every actor (one per user) and their sessions
    python scripts/show_agentcore_memory.py --session <uuid>     one FairQuote conversation (the id in the page URL, ?sid=...)
    python scripts/show_agentcore_memory.py --session <uuid> --text     ... including the message text

Message text is hidden unless you ask for it (--text): it is customer data.
Uses MEM_ID, AWS_REGION and the AWS keys from ../.env (or the environment).
"""
import argparse
import os
import sys

import boto3
from dotenv import load_dotenv

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
load_dotenv(os.path.join(ROOT, "..", ".env"))

from src.api import agentcore  # noqa: E402


def show_session(client, memory_id, actor_id, session_id, text):
    events = list(agentcore.list_events(client, memory_id, actor_id, session_id, include_payloads=text))
    print(f"  session {session_id}: {len(events)} event(s)")
    if not text:
        return
    for event in events:
        for role, content in agentcore.event_messages(event):
            print(f"    {role:10} {content[:300]!r}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--session", help="a FairQuote session id (the ?sid= value)")
    parser.add_argument("--text", action="store_true", help="also print the message text")
    args = parser.parse_args(argv)

    memory_id = os.getenv("MEM_ID")
    if not memory_id:
        sys.exit("MEM_ID is not set (check ../.env)")
    client = boto3.client("bedrock-agentcore", region_name=os.getenv("AWS_REGION", "us-east-1"))
    wanted = f"s-{args.session.lower()}" if args.session else None

    print(f"memory {memory_id}")
    found = False
    for actor in agentcore.list_actors(client, memory_id):
        actor_id = actor["actorId"]
        sessions = [s["sessionId"] for s in agentcore.list_sessions(client, memory_id, actor_id)]
        if wanted and wanted not in sessions:
            continue
        print(f"actor {actor_id}: {len(sessions)} session(s)")
        for session_id in sessions:
            if wanted and session_id != wanted:
                continue
            found = True
            show_session(client, memory_id, actor_id, session_id, args.text)
    if wanted and not found:
        print(f"no AgentCore events for session {args.session}")


if __name__ == "__main__":
    main()
