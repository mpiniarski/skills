# Session Recall

A dependency-free Kiro skill and Python command-line tool for finding relevant context in local Kiro session history.

## Install

```sh
curl -fsSL https://raw.githubusercontent.com/mpiniarski/skills/main/skills/session-recall/install.sh | bash
```

The installer copies the skill to `~/.kiro/skills/session-recall`. Set `KIRO_SKILLS_DIR` to install under a different skills directory.

## Use

```sh
python3 ~/.kiro/skills/session-recall/scripts/recall.py find <term> [<term> ...]
python3 ~/.kiro/skills/session-recall/scripts/recall.py recall <term> [<term> ...]
python3 ~/.kiro/skills/session-recall/scripts/recall.py load <session-id-or-title>
```

Search matches all terms across session titles, user messages, and final assistant replies. The active session is excluded by default. Run `--help` for filters and output options.

The Kiro skill is automatically available when a request refers to resuming or locating a past session.
