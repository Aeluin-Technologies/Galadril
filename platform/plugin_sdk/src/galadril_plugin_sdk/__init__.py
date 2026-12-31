"""Public plugin contracts, independent of discovery and execution."""

from galadril_pipeline.config import (
    IngestionContract,
    IngestionFormat,
    ModelRequirement,
    SecondaryIngestion,
)
from galadril_pipeline.model_contracts import ModelDefinition

from galadril_plugin_sdk.analytics import (
    AnalyticalDashboard,
    AnalyticalField,
    AnalyticalHierarchy,
    AnalyticalMeasure,
    AnalyticalRelation,
    AnalyticalSource,
    AnalyticalWidget,
    DashboardTemplate,
    FrontendAnalytics,
    ProcessRole,
    ProcessTemplate,
    ProcessTransition,
    SourceProjection,
)
from galadril_plugin_sdk.contracts import (
    Binding,
    IngestionRequirement,
    PluginManifest,
    PluginScope,
    SourceContribution,
)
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
from galadril_plugin_sdk.science import (
    ProposalHandler,
    ScientificContract,
    ScientificOperation,
    ScientificProvider,
    scientific_provider,
    scientific_providers,
)

__all__ = [
    "AnalyticalDashboard",
    "AnalyticalField",
    "AnalyticalHierarchy",
    "AnalyticalMeasure",
    "AnalyticalRelation",
    "AnalyticalSource",
    "AnalyticalWidget",
    "Binding",
    "BusinessContext",
    "DashboardTemplate",
    "FrontendAnalytics",
    "FrontendCondition",
    "FrontendDescriptor",
    "FrontendEntry",
    "FrontendField",
    "FrontendOption",
    "FrontendResult",
    "FrontendStep",
    "IngestionContract",
    "IngestionFormat",
    "IngestionRequirement",
    "SecondaryIngestion",
    "InstallationDependency",
    "InstallationInput",
    "InstallationParameters",
    "MarketplaceDescriptor",
    "ModelDefinition",
    "ModelRequirement",
    "MarketplaceIllustration",
    "MarketplaceInstallation",
    "PluginManifest",
    "SourceContribution",
    "PluginScope",
    "ProcessRole",
    "ProcessTemplate",
    "ProcessTransition",
    "SourceProjection",
    "VaultRequirement",
    "ProposalHandler",
    "ScientificContract",
    "ScientificOperation",
    "ScientificProvider",
    "scientific_provider",
    "scientific_providers",
]
