"""Offline wiring fixtures for v0.11. These are not empirical model results."""
from .uncertainty_offline import UncertaintyOfflineClient, ReviewedFixtureRunner


class ObjectiveOfflineClient(UncertaintyOfflineClient):
    """Use the same predetermined fixtures in E0/E1 to test matched orchestration.

    The additional objective never changes these programmed outputs. Their role
    is to validate records, disclosure boundaries, accounting and analysis paths.
    No network, credentials or model inference are used.
    """


OfflineClient = ObjectiveOfflineClient
