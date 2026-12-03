"""Graph rows of one recorded machine, ``alpha`` (ARBORA-OPS-R959.9)."""

from __future__ import annotations

from typing import Any

CORE = "https://knuckles-team.github.io/ontology/core#"
MACHINE = "urn:machine:uuid:" + "a" * 32


def _row(subject: str, name: str, obj: Any) -> tuple[str, str, Any]:
    return (subject, CORE + name, obj)


def alpha_rows() -> list[tuple[str, str, Any]]:
    cpu0, cpu1 = "urn:machine-part:" + "1" * 32, "urn:machine-part:" + "2" * 32
    ram = "urn:machine-part:" + "3" * 32
    disk = "urn:machine-part:" + "4" * 32
    nic = "urn:machine-part:" + "5" * 32
    gpu = "urn:machine-part:" + "6" * 32
    bmc = "urn:machine-part:" + "7" * 32
    probe = "urn:machine-probe:" + "8" * 32
    step = "urn:machine-transition:" + "9" * 32
    return [
        _row(MACHINE, "machineName", "alpha"),
        _row(MACHINE, "identityTier", "uuid"),
        _row(MACHINE, "machineLifecycleState", "active"),
        _row(MACHINE, "machineRole", "storage"),
        _row(MACHINE, "machineRole", "compute"),
        _row(MACHINE, "machineGroup", "rack-1"),
        _row(MACHINE, "machineAddress", "10.0.0.5"),
        _row(MACHINE, "machineAddress", "10.0.0.4"),
        _row(MACHINE, "managementAddress", "10.0.1.5"),
        _row(MACHINE, "operatingSystem", "Linux 6.8"),
        _row(MACHINE, "architecture", "x86_64"),
        _row(MACHINE, "memoryTotalBytes", 34359738368),
        _row(MACHINE, "hasProcessor", cpu1),
        _row(MACHINE, "hasProcessor", cpu0),
        _row(cpu0, "socketIndex", 0),
        _row(cpu0, "model", "Xeon E5"),
        _row(cpu0, "coreCount", 8),
        _row(cpu0, "threadCount", 16),
        _row(cpu1, "socketIndex", 1),
        _row(cpu1, "model", "Xeon E5"),
        _row(cpu1, "coreCount", 8),
        _row(cpu1, "threadCount", 16),
        _row(MACHINE, "hasMemoryModule", ram),
        _row(ram, "componentSlot", "DIMM_A1"),
        _row(ram, "capacityBytes", 17179869184),
        _row(MACHINE, "hasStorageDevice", disk),
        _row(disk, "deviceName", "nvme0n1"),
        _row(disk, "storageMedium", "nvme"),
        _row(disk, "capacityBytes", 1000204886016),
        _row(MACHINE, "hasNetworkInterface", nic),
        _row(nic, "interfaceName", "eno1"),
        _row(nic, "macAddress", "aa:bb:cc:dd:ee:01"),
        _row(nic, "speedMegabits", 10000),
        _row(nic, "linkState", "up"),
        _row(MACHINE, "hasAccelerator", gpu),
        _row(gpu, "acceleratorKind", "gpu"),
        _row(gpu, "pciAddress", "0000:03:00.0"),
        _row(gpu, "model", "Tesla T4"),
        _row(MACHINE, "hasManagementController", bmc),
        _row(bmc, "controllerId", "aa:bb:cc:dd:ee:ff"),
        _row(bmc, "managementAddress", "10.0.1.5"),
        _row(probe, "observes", MACHINE),
        _row(probe, "probeKind", "system"),
        _row(probe, "connector", "tunnel-manager-mcp"),
        _row(probe, "tool", "tm_system_get_hardware"),
        _row(probe, "probeDigest", "sha256:" + "ab" * 32),
        _row(probe, "observedAt", "2026-12-01T00:00:00.000Z"),
        _row(step, "transitionOf", MACHINE),
        _row(step, "previousState", "commissioned"),
        _row(step, "nextState", "active"),
        _row(step, "appliedEdgeId", "H01"),
        _row(step, "firedByEvent", "BecameHealthy"),
        _row(step, "observedAt", "2026-12-01T00:00:00.000Z"),
    ]
