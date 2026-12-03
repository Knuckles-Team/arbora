# alpha

| Field | Value |
|---|---|
| Machine | urn:machine:uuid:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa |
| Lifecycle | active |
| Identity | uuid |
| Roles | compute, storage |
| Groups | rack-1 |
| Addresses | 10.0.0.4, 10.0.0.5 |
| Management address | 10.0.1.5 |
| Operating system | Linux 6.8 |
| Architecture | x86_64 |
| Memory | 32.0 GiB |

## Processors

| Socket | Model | Cores | Threads |
|---|---|---|---|
| 0 | Xeon E5 | 8 | 16 |
| 1 | Xeon E5 | 8 | 16 |

## Memory modules

| Slot | Size | Model | Serial |
|---|---|---|---|
| DIMM_A1 | 16.0 GiB | - | - |

## Storage devices

| Device | Medium | Size | Model | Serial |
|---|---|---|---|---|
| nvme0n1 | nvme | 931.5 GiB | - | - |

## Network interfaces

| Interface | MAC | Speed (Mb/s) | Link |
|---|---|---|---|
| eno1 | aa:bb:cc:dd:ee:01 | 10000 | up |

## Network bonds

None recorded.

## Accelerators

| Kind | PCI address | Model | Memory | Serial |
|---|---|---|---|---|
| gpu | 0000:03:00.0 | Tesla T4 | - | - |

## Management controller

| Controller | Address | Firmware | Model |
|---|---|---|---|
| aa:bb:cc:dd:ee:ff | 10.0.1.5 | - | - |

## Observed by

| Connector | Probe | Tool | Digest | Observed at |
|---|---|---|---|---|
| tunnel-manager-mcp | system | tm_system_get_hardware | sha256:abababababababababababababababababababababababababababababababab | 2026-12-01T00:00:00.000Z |

## Lifecycle history

| Observed at | Edge | From | To | Event |
|---|---|---|---|---|
| 2026-12-01T00:00:00.000Z | H01 | commissioned | active | BecameHealthy |
