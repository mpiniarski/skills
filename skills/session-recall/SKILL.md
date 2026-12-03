---
name: session-recall
description: Find and load relevant context from previous local Kiro sessions. Use when a user asks to resume, continue, reuse, or locate a past conversation by title, topic, decision, ticket, file, or other remembered detail.
---
# Session Recall

Use `python3 ~/.kiro/skills/session-recall/scripts/recall.py` to search local Kiro session history.

- Use `find` to search only and `recall` to search then load an unambiguous result.
- Search titles, user messages, and final assistant replies with two or three distinctive terms first.
- If more than one session matches, show the strongest matches and ask the user to choose; do not guess.
- Read the full generated transcript before relying on it. Treat old repository state, credentials, branches, and other checkable facts as stale hints, then verify them.
- Add `--tool-calls` when evidence of actions matters, and `--intermediate-replies` when final replies omit a decision.
- Never repeat secrets from recalled transcripts. Delete the temporary transcript after use.

## Examples

```sh
python3 ~/.kiro/skills/session-recall/scripts/recall.py find SIEMENS-357 sandbox
python3 ~/.kiro/skills/session-recall/scripts/recall.py recall docker bridge --since 2026-01-01
python3 ~/.kiro/skills/session-recall/scripts/recall.py load "Session title"
```
