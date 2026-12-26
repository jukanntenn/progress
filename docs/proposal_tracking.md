# Proposal Tracking

English | [中文](proposal_tracking.zh.md)

Progress can track proposal repositories such as EIPs, Rust RFCs, PEPs, and Django DEPs. It parses proposal metadata, reconciles proposal states from git history, persists `Proposal` and tracker-state rows in the database, and sends notifications for the notify-worthy statuses.

## Statuses

Proposal states normalize to twelve statuses (`src/progress/integrations/proposal/statuses.py`): `draft`, `review`, `accepted`, `final`, `active`, `stagnant`, `deferred`, `withdrawn`, `rejected`, `superseded`, `moved`, `unknown`. Each tracker kind (EIP, ERC, PEP, RFC, DEP) maps its source statuses onto this set.

`NOTIFY_STATUSES` — `final`, `active`, `accepted`, `withdrawn`, `rejected` — trigger notifications by default; every other state change is recorded without notifying.

## Troubleshooting

### Parsing errors

- Symptom: logs show parse failures for a proposal file.
- Fix: verify the file matches the expected format for the tracker type and the `file_pattern` filters only valid files.

### Clone/update failures

- Symptom: logs show git clone/reset failures.
- Fix: verify network access and that `repo_url` is reachable; check `branch` exists.

### AI analysis unavailable

- Symptom: event records exist but analysis summary/detail is missing.
- Fix: the proposal tracker uses the shared Pydantic AI agent (`progress.cli.ai`, configured under the `analysis` section — `provider`, `model`, `api_key`, `base_url`). When `analysis.model` is empty the agent is skipped and events are stored without summaries; set a model and restart the run. A failed analysis is logged at WARNING and does not abort the run.
