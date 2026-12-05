"""One fixture inventory file shared by the endpoint operation tests (ARBORA-DEPLOY-R604)."""

from __future__ import annotations

from pathlib import Path

INVENTORY = """\
# Host inventory: edited by operators, never by scripts.
homelab:
  hosts:
    host-a:
      services:
        - name: embed-main   # the live embedder
          kind: embedder
          state: serving
          state_since: "2026-01-01"
          role: primary
          endpoint: "http://embed-main.invalid/v1"
        - name: web
          port: 80
    host-b:
      services:
        - name: embed-next
          kind: embedder
          state: planned
          state_since: 2026-02-01
          endpoint: "http://embed-next.invalid/v1"
extras:
  note: not an endpoint group
"""


def write_inventory(directory: Path, text: str = INVENTORY) -> Path:
    path = directory / "inventory.yml"
    path.write_text(text)
    return path
