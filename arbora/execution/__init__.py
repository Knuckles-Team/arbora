"""Composed execution: the door side of one caller program.

Arbora runs no program text (ARBORA-PTE-R006): the harness code step runs
the script in its disposable sandbox. This package holds the two door-side
pieces the served operation in :mod:`arbora.api.ops.composed_execution`
uses: :mod:`arbora.execution.program_envelope` wraps a program into the one
script the code step runs, and :mod:`arbora.execution.run_door` is the run's
loopback endpoint with its run-scoped credential (ARBORA-PTE-R007).
"""
