class NoxFlowError(Exception):
    """Base for errors safe to map at application boundaries."""


class ConfigurationError(NoxFlowError):
    pass


class PersistenceError(NoxFlowError):
    pass


class DiagnosticError(NoxFlowError):
    pass


class ExternalToolError(DiagnosticError):
    pass


class ValidationError(NoxFlowError):
    pass
