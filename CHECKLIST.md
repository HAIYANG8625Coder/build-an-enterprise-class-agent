# Before you let people use an agent service: a one-page checklist

Built from the 13 episodes of this series. Each line says what to check, where it was built and tested, and its status **in this repository** (not a claim about your system). "Partly" means the episode's own article lists what is still open. This is a teaching checklist: not legal advice, not a compliance certificate.

| # | Check that... | Ep | How it was checked here | Status |
|---|---|---|---|---|
| 1 | every request is tied to a named person, with a folder and sessions of their own, and one request cannot change what another sees | 1 | token to person, one process per message (`ep01/`, `tests/test_service.py`) | done |
| 2 | company rules are enforced by the service on every tool call, and a project cannot loosen them | 2 | policy decided in the service, re-read per call (`tests/test_policy.py`) | partly: one hole was open at the end of ep 2 |
| 3 | the rules have been attacked as if the model obeyed an attacker | 3 | 20 attacks (`ep03/`) | partly: 2 of 20 got through at the end of ep 3 |
| 4 | a command can only touch its own folder, with no free network | 4, 12 | 26 attacks from inside (`ep04/`), again inside the container as the engine's user (`tests/test_deploy.py`) | partly: see the open items in the ep 4 and ep 12 articles |
| 5 | the model key is not where the engine or a command can read it | 5, 12 | 10 key attacks; the engine gets a one-message token (`tests/test_keyproxy.py`) | done, with the key in the service's environment, not in a file |
| 6 | one company cannot read or write another's files, and one person cannot read a colleague's | 6, 12 | 16 cross-tenant attacks; one Linux user per person (`tests/test_tenants.py`, `tests/test_deploy.py`) | done on the tested setup (Colima); not tried on a real Linux server |
| 7 | the audit log shows who did what, and shows when it was changed | 7 | hash chain plus an anchor outside the folder; 9 of 10 file changes noticed (`tests/test_audit.py`) | done; whoever can write both the log and the anchor can still rewrite history |
| 8 | each person has a daily spend cap that holds before the call, not after | 8 | 16 real runs, none over its cap (`tests/test_budget.py`) | done |
| 9 | a change cannot ship unless the real task passes every time, k trials in a row | 9 | pass^k gate; 3 of 5 versions blocked; scheduled in CI (`.github/workflows/ci.yml`) | done |
| 10 | a crash or an API error does not lose the work | 10, 12 | kill the engine, resume 5 of 5 (ep 10); kill the container, resume 5 of 5 (ep 12, `restartdemos.py`) | done for the tested task; the step in flight may run twice |
| 11 | a step that needs a person waits for that person, and silence means no | 11 | request id, owner only, call hash, timeout (`tests/test_approvals.py`) | done; the person was a script in the tests |
| 12 | you know where data is kept, for how long, and who can read it | 13 | `service/retention.py inventory` lists six stores | done |
| 13 | old conversations, request text and audit days are deleted on a schedule, without breaking the audit chain | 13 | `service/retention.py` sweep with a base checkpoint (`tests/test_data.py`) | done; limits are our choice (30, 7, 365 days) |
| 14 | secrets that passed through a tool are removed from stored conversations, and you know what the pattern misses | 13 | `service/redact.py`; 12 of 12 shaped secrets found, 3 of 3 shapeless ones missed, 0 of 10 look-alikes hit (a small corpus I wrote) | partly: by shape only |
| 15 | you can remove one person: files, conversations, rows | 13 | `DELETE /people/<user>` (`tests/test_data.py`) | done; audit lines (ids and actions, no content) stay until the audit limit |

## Not in this repository, and not claimed

- Encrypted storage. Everything is plain files protected by file permissions (Claude Code's local transcripts are the same, per its docs).
- What already left the building: the model provider got every tool result, and a sweep cannot take that back. Backups, container logs and volume snapshots are outside the sweep.
- A real Linux server, a stronger boundary than a shared kernel (gVisor or a virtual machine), TLS in front, high availability.
- A privacy or legal review (GDPR, PDPA), and zero data retention, which is something to ask the model provider for, per their docs.
