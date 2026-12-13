"""Public plugin contracts, independent of discovery and execution."""

from galadril_plugin_sdk.contracts import Binding, PluginManifest, PluginScope
from galadril_plugin_sdk.frontend import (
    BusinessContext,
    FrontendCondition,
    FrontendDescriptor,
    FrontendEntry,
    FrontendField,
    FrontendOption,
    FrontendResult,
    FrontendStep,
    VaultRequirement,
)
from galadril_plugin_sdk.installation import (
    InstallationDependency,
    InstallationInput,
    InstallationParameters,
    MarketplaceInstallation,
)
from galadril_plugin_sdk.marketplace import (
    MarketplaceDescriptor,
    MarketplaceIllustration,
)

__all__ = [
    "Binding",
    "BusinessContext",
    "FrontendCondition",
    "FrontendDescriptor",
    "FrontendEntry",
    "FrontendField",
    "FrontendOption",
    "FrontendResult",
    "FrontendStep",
    "InstallationDependency",
    "InstallationInput",
    "InstallationParameters",
    "MarketplaceDescriptor",
    "MarketplaceIllustration",
    "MarketplaceInstallation",
    "PluginManifest",
    "PluginScope",
    "VaultRequirement",
]
