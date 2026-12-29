"""Typed errors. The API layer maps these to status codes; the CLI maps
them to exit codes. Callers never have to string-match exception text."""
from __future__ import annotations

class ResearchError(Exception):
    """Base error with a stable machine-readable code."""
    code = "error"
    status = 500
    def __init__(self, message: str, *, code: str | None = None):
        super().__init__(message)
        if code:
            self.code = code

class ValidationError(ResearchError):
    code = "validation_error"; status = 400

class NotFoundError(ResearchError):
    code = "not_found"; status = 404

class ConflictError(ResearchError):
    code = "conflict"; status = 409

class ConfigError(ResearchError):
    code = "config_error"; status = 500

class StorageError(ResearchError):
    code = "storage_error"; status = 500
