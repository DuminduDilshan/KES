"""KES exception hierarchy."""


class KESError(Exception):
    """Base class for all KES errors."""


class ConfigurationError(KESError):
    """Invalid or unreadable configuration."""


class KiCadNotFoundError(KESError):
    """The KiCad CLI executable could not be located."""


class KiCadCommandError(KESError):
    """A KiCad CLI command failed."""

    def __init__(self, message: str, returncode: int | None = None, stderr: str = ""):
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr


class ProjectError(KESError):
    """A KiCad project is missing, invalid or could not be processed."""


class BackupError(KESError):
    """A backup could not be created."""


class ImportSecurityError(KESError):
    """An imported archive failed a safety check."""


class LibraryTableError(KESError):
    """A KiCad library table could not be read or updated."""


class ParseError(KESError):
    """A KiCad file could not be parsed."""
