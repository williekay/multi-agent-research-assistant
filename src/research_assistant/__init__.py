"""Checkpointed multi-agent research assistant.

Three agents (planner, researcher, writer) coordinated by an orchestrator
that persists state after every completed step, so a crashed run resumes
exactly where it stopped instead of starting over.
"""

from .orchestrator import Orchestrator, SimulatedCrash

__all__ = ["Orchestrator", "SimulatedCrash"]
__version__ = "0.2.0"
