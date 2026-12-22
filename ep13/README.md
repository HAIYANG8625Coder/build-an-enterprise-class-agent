# ep13: data

Episode 12's stack plus the answer to "what is kept, for how long, and who can read it". Nothing here is a new wall; it is a look at the data the walls leave behind, and a sweep that removes it on a schedule.

| what | where |
|---|---|
| every place the service keeps data: where, who writes it, who reads it, whether it holds content | `service/retention.py` (`inventory`, CLI: `python3 service/retention.py inventory`) |
| find key-like strings by shape and replace them; rewrite a saved conversation with the same owner and mode | `service/redact.py` |
| the sweep: old sessions, old request text, old audit days (after a base checkpoint), redaction of idle conversations, old spend rows | `service/retention.py` (`sweep`), `POST /retention/sweep` (admin, own company), once a day in the service (`AGENTD_SWEEP_SECONDS`) |
| the audit chain after a sweep: `anchors/<tenant>.base` holds the number and hash of the last deleted line; `verify` starts there | `service/audit.py` |
| remove one person: folder, conversations, rows. Their audit lines stay | `service/retention.py` (`erase_person`), `DELETE /people/<user>` (admin, own company) |
| 31 tests with a fake clock and a scripted model; 18 switch-offs | `tests/test_data.py`, `tests/mutations.py "Data:"` |
| real runs with a made-up secret; the same log with and without the base | `datademos.py`, `auditsweepdemo.py`, `demo/` |
| the one-page checklist for the whole series | `../CHECKLIST.md` |

```bash
python3 tests/test_data.py                      # no key, no Docker
python3 tests/mutations.py "Data:"              # protections switched off one at a time
echo "MODEL_KEY=<your key>" > .env              # not in git
docker compose up -d --build
python3 datademos.py run 5                      # real model, fake secret, then the sweep
docker compose exec -T agentd python3 service/retention.py inventory
```

## Limits (the limits of the limits)

- Retention days are our choice: 30 days for conversations, 7 for the text of a request, 365 for the audit log, 400 for spend rows (`RETENTION_*_DAYS`). Not legal advice.
- Redaction is by shape. A password written in a sentence is not found; a long word that looks like a key can be.
- A sweep cannot take back what the model provider already received, or what is in a backup, a container log or a volume snapshot.
- Erasing a person leaves their audit lines (ids and actions, no content) until the audit limit.
