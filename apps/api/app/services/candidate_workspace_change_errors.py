"""The change-set compile error, shared by the compilers and the staged-output lookup."""

from __future__ import annotations


class CandidateWorkspaceChangeCompilerError(ValueError):
    pass
