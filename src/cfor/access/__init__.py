"""Only the trusted UserMgr proxy can supply a protected request's identity."""

APP_ID = "cfor"
MOUNT = "/cfor"


class ConfigurationError(ValueError):
    """Safe to report without configuration values."""
