"""Composed execution: one caller program over exactly the admitted tools.

The package holds the worker boundary only (ARBORA-PTE-R001 to R006):
:mod:`arbora.execution.supervisor` owns the host side of the process --
spawn, budgets, settle and reap -- and :mod:`arbora.execution.worker` is the
stdlib-only child that runs program text and bridges every tool call back to
the host. The served operation that rides this boundary lives in
:mod:`arbora.api.ops.composed_execution`; this package imports no arbora
module and holds no authority of its own.
"""
