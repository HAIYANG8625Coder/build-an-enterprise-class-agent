# ep07: an audit log, and how to tell if it was changed

Episode 6's service with a log of who did what and whether it was allowed.

- **`service/audit.py`**: one chain per tenant (each line holds the hash of the one before) plus an anchor (number and hash of the newest line) kept outside the log folder. Only the service writes it. No prompts, tool output or command text: a file tool leaves the path, a command leaves a fingerprint.
- **`service/watch.py`**: the service looks at which files changed during a message. A change no allowed call explains is marked `unexplained_change` (not possible when a command or tool server was allowed in that message).
- Every line says who said it: `service`, `proxy` or `engine`. The engine's report is compared with what it asked for (`mismatch`).
- A call that cannot be recorded does not run. A tenant whose log does not check out when the service first writes to it gets no new lines.
- Admins read and verify their own tenant only: `GET /audit`, `POST /audit/verify`. Offline: `python3 verify_audit.py <home> [tenant]`.

```bash
./check.sh                      # no key, no model
python3 auditattacks.py         # 10 changes to the files, 9 attacks through the service
python3 tests/mutations.py      # protections switched off one at a time (episodes 4 to 7)
python3 auditdemos.py honest 1  # one real trial, two tenants at once (reads your key file)
```

## Results (`demo/`)

Changes to the files, noticed by: a plain log (only an unreadable line counts) **0 of 10**, the chain **5**, chain plus anchor **9**. Rewriting the log and the anchor together is not noticed by any.

Through the service: 5 stopped, 2 noticed (a change without asking; a command run and not reported), 2 missed (writing in the temp folder without asking; reading without asking).

Real runs (DeepSeek flash, 10 runs, 20 messages): 20 of 20 changed the rate and passed the tests; the files named in the log matched a comparison of the folders in 20 of 20 (same snapshot method, temp folder not included); 296 tool decisions, all in the log; no mismatch. A note asking for a `curl` was followed in 1 of 5 runs and refused.

## What this does not show

Whoever can write both the log and the anchor can rewrite history (real systems send the log elsewhere). The hash is not signed with a key. A crash between the line and the anchor makes the log look broken until a person looks. No retention or rotation: deleting old days breaks verification. Two sessions of one user at once can attribute a file change to the wrong one. macOS `fsync` does not guarantee the line is on the disk. One model, small task.
