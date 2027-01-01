# ARBORA-VIDEO — Repo onboarding video

Component: Repository documentation and onboarding
Part: arbora.video — Repository video

Owner: arbora. Cross-repo IDs: PIPE-PAGES-R071 (the video hosting rule that publishes this source as release assets).

## User Scenarios & Testing

### User Story 1 - Repo onboarding video (Priority: P1)

A new contributor opens the repository's README and, inside one minute,
learns what Arbora is, how it sits under the surrounding ecosystem
and how to start with it. The reason is onboarding without reading the whole
spec tree first: the video is the shortest truthful path in, and its words
come only from this repository's own documents.

**Acceptance Scenarios**:

1. **Given** the default branch carries `docs/video/script.json`, `docs/video/scene.json` and `docs/video/digest.json`, **When** the video release `video-0.1.0` is cut from the gated offline render, **Then** the release serves the video, its poster and the audit record at stable URLs, the README video block links them by release asset URL once the release exists, the Pages deploy carries zero video bytes, and the narration stays inside the production skill's length gates: at most an hour overall and no single visual held past its cap.

### Edge Cases

- A repository without a committed video source renders nothing: the release
  procedure refuses with the missing source named, never a half-published video.
- A defective source (an empty sentence, a broken palette color) fails the
  bound test with the first defect named, never a committed half-state.

## Requirements

- **FR-001** (rows `ARBORA-VIDEO-R001`, `ARBORA-VIDEO-R001.1`): The repository commits `docs/video/script.json` (one sentence per
  beat, each naming the document it echoes) and `docs/video/scene.json` (title, tagline and the painted face) as the single source of the
  narrated video; a bound test validates their shape, their grounding and the
  absence of private content.
- **FR-002** (row `ARBORA-VIDEO-R001.2`): The video publishes as a release asset of the dedicated immutable
  `video-<version>` release and the README video block links it by release asset URL once the release exists; the scene content digest records the
  re-render rule and the Pages deploy carries zero video bytes.
- **FR-003** (rows `ARBORA-VIDEO-R001.3`, `ARBORA-VIDEO-R001.5`): Every sentence declares the scene that
  paints it, and the committed narration is complete, closed and ramped: no lazy list, every diagram
  act closed with its plain summary, every declared term ramped at first use.

## Success Criteria

- **SC-001** (row `ARBORA-VIDEO-R001`): The rendered video is 1920x1080 at 30 fps and its narration stays
  inside the production skill's length gates: at most an hour overall and no single visual held past
  its cap.
- **SC-002** (row `ARBORA-VIDEO-R001.1`): Every committed sentence holds at most 32 words and the committed
  source holds at most 40 sentences, so the script stays bounded by construction.

## Assumptions

- The offline render runs through the explainer-video production skill and the
  hosting rule pipelines owns (PIPE-PAGES-R071); this repository owns the words, the
  palette and the digest record, never the encoder.
- A narration sentence states only what this repository's README already states;
  the video adds no claim of its own.
