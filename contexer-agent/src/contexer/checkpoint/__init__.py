"""Per-attempt snapshots so a bad attempt can be undone exactly."""

from contexer.checkpoint.shadow import PartlyRestored, ShadowRepo, SnapshotError

__all__ = ["PartlyRestored", "ShadowRepo", "SnapshotError"]
