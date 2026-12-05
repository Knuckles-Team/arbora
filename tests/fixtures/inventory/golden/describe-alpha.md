# alpha

| Field | Value |
|---|---|
| Machine | alpha |
| Lifecycle | active |
| Identity | uuid |
| Roles | build, compute |
| Groups | rack-1 |
| Addresses | 192.0.2.11, 192.0.2.12 |
| Management address | 198.51.100.11 |
| Operating system | Debian 13 |
| Architecture | x86_64 |
| Memory | 128.0 GiB |

## Processors

| Socket | Model | Cores | Threads |
|---|---|---|---|
| 0 | Xeon E5-2680 | 8 | 16 |
| 1 | Xeon E5-2680 | 8 | 16 |

## Memory modules

| Slot | Size | Serial | Model |
|---|---|---|---|
| DIMM_A1 | 32.0 GiB | M1 | DDR3 |
| DIMM_B1 | 32.0 GiB | M2 |  |

## Storage devices

| Device | Model | Serial | Size | Medium |
|---|---|---|---|---|
| sda | Samsung 860 |  | 465.7 GiB | ssd |

## Network interfaces

| Interface | MAC | Speed (Mb/s) | Link |
|---|---|---|---|
| eno1 | aa:bb:cc:00:00:01 | 1000 | up |
| eno2 | aa:bb:cc:00:00:02 | 1000 | up |

## Network bonds

| Bond | Mode | Members |
|---|---|---|
| bond0 | 802.3ad | eno1, eno2 |

## Accelerators

None recorded.

## Management controller

| Controller | Address | Firmware | Model |
|---|---|---|---|
| aa:bb:cc:00:01:01 | 198.51.100.11 | 2.65 |  |

## Observed by

| Connector | Probe | Tool | Digest | Observed at |
|---|---|---|---|---|
| fan-manager-mcp | management | fan_manager_ipmi_inventory | sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb | 2026-12-01T00:00:00.000Z |
| tunnel-manager-mcp | system | tm_system_get_hardware | sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa | 2026-12-01T00:00:00.000Z |

## Lifecycle history

| Observed at | From | To | Edge | Event |
|---|---|---|---|---|
| 2026-12-01T00:00:00.000Z | commissioned | active | H01 | Ready |
