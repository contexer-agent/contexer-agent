"""Per-attempt snapshots so a bad attempt can be undone exactly."""

from contexer.checkpoint.shadow import MEANWHILE, PartlyRestored, ShadowRepo, SnapshotError

__all__ = ["MEANWHILE", "PartlyRestored", "ShadowRepo", "SnapshotError"]
