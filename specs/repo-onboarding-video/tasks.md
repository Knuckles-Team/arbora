# ARBORA-VIDEO — Implementation tasks

Governing spec: [spec.md](spec.md). Design: [plan.md](plan.md). Rows: [requirements.md](requirements.md).

- [x] T001 [P] [US1] ARBORA-VIDEO-R001.1 Commit the narration source: docs/video/script.json and docs/video/scene.json, grounded in the repository's own documents.
- [x] T002 [US1] ARBORA-VIDEO-R001.1 Bind the contract test and scan all three committed video files as public surfaces.
- [ ] T003 [US1] ARBORA-VIDEO-R001.2 Publish the video as a release asset of the dedicated immutable `video-<version>` release, record the scene content digest in docs/video/digest.json and link the video from README.md by release asset URL.
- [x] T004 [US1] ARBORA-VIDEO-R001.3 Declare the scene per sentence in docs/video/script.json and bind the scene test in tests/test_repo_video_doc.py.
- [x] T005 [US1] ARBORA-VIDEO-R001.5 Make the committed narration complete, closed and ramped — every set fully named, every diagram act closed with its plain summary, every term ramped at first use — and bind the docs test.
