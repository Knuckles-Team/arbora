# Contract — transcript page revisions

Provider: arbora ARBORA-OPS-R980
Consumer: arbora ARBORA-OPS-R980
Provider: medulla MEDULLA-MEDIA-VOCAB-R001.101.7
Consumer: overstory OVERSTORY-APPS-R035.3

## Wire shape

- Each `meetings.transcript.subscribe` page and stream frame carries `transcript_revision`, `context_revision` (integers, 0 or more) and `finalization_digest` (64 lowercase hex or null), copied from the `MeetingTranscriptRead` answer; the caller passes both revisions to `meetings.summary.create` unchanged.

## Refusal codes

- `UNAVAILABLE` when the engine answer lacks a revision or carries a malformed digest; nothing is defaulted.

## Authoritative types

The engine's `MeetingTranscriptRead` answer.

## Test vectors

`tests/api/test_meetings_served.py::test_transcript_page_carries_transcript_and_context_revisions`.
