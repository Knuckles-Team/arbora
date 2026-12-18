# Robot world reads

Seam between the engine's robotics records and the served robot world reads.

Provider: medulla MEDULLA-ROBOTICS-MODALITIES-R012
Provider: medulla MEDULLA-ROBOTICS-MODALITIES-R013.2
Provider: medulla MEDULLA-ROBOTICS-MODALITIES-R014
Provider: medulla MEDULLA-ROBOTICS-MODALITIES-R015
Consumer: arbora ARBORA-WORLD-R010
Consumer: arbora ARBORA-WORLD-R011

## Wire shape

- Episode read: episode id, step grid, channel list; rows of step time, channel values or gaps and the alignment uncertainty.
- Latent search: query embedding or a frame and tile, optional episode set, window and direction cone; hits of episode, step, tile, direction and distance.
- Prediction error: episode id, horizon list, direction filter; series points and change points.
- Rollouts: step reference; cycles with candidate cost, selected flag and realised trajectory reference.
- Every item carries `estimateKind` (observed, predicted or inferred), the model artifact digest when derived, its step and its uncertainty.

## Refusal codes

- `INVALID_ARGUMENT`, `NOT_FOUND`, `UNAVAILABLE` at the door.
- Engine: `EPISODE_WINDOW_EMPTY`, `LATENT_QUERY_DIM_MISMATCH`, `PREDICTION_TARGET_MISSING`.

## Authoritative types

- `arbora/world/world_ports.py` and `arbora/api/ops/world.py` (planned by R010 and R011).
- The robotics vocabulary classes `Episode`, `LatentState`, `PredictionRecord` and `Rollout` of the engine.

## Test vectors

`tests/world/test_robot_world_reads.py::test_an_episode_reads_on_a_step_grid_through_the_door` (planned); the shared fixture holds one episode, one latent hit and one prediction series.
