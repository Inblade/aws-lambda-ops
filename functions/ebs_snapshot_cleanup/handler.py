"""EBS snapshot cleanup Lambda.

Deletes EBS snapshots owned by this account that are older than
``RETENTION_DAYS``, unless they are protected by a tag or referenced
by a registered AMI.

Environment variables:
    RETENTION_DAYS  Snapshots older than this are candidates (default: 30).
    DRY_RUN         "true" (default) logs what would be deleted, "false" deletes.
    PROTECT_TAG_KEY Tag key that protects a snapshot from deletion
                    (default: "Retain"). Any non-empty value protects.

The function is safe by default: it must be explicitly configured with
DRY_RUN=false before it deletes anything.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any

import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger()
logger.setLevel(logging.INFO)

RETENTION_DAYS: int = int(os.environ.get("RETENTION_DAYS", "30"))
DRY_RUN: bool = os.environ.get("DRY_RUN", "true").lower() != "false"
PROTECT_TAG_KEY: str = os.environ.get("PROTECT_TAG_KEY", "Retain")

ec2 = boto3.client("ec2")


def _ami_referenced_snapshot_ids() -> set[str]:
    """Return snapshot IDs referenced by AMIs owned by this account.

    Deleting a snapshot that backs a registered AMI breaks the AMI, so
    those snapshots are always excluded.
    """
    snapshot_ids: set[str] = set()
    paginator = ec2.get_paginator("describe_images")
    for page in paginator.paginate(Owners=["self"]):
        for image in page["Images"]:
            for mapping in image.get("BlockDeviceMappings", []):
                snapshot_id = mapping.get("Ebs", {}).get("SnapshotId")
                if snapshot_id:
                    snapshot_ids.add(snapshot_id)
    return snapshot_ids


def _is_protected(snapshot: dict[str, Any]) -> bool:
    """A snapshot is protected if it carries the protect tag with any value."""
    for tag in snapshot.get("Tags", []):
        if tag["Key"] == PROTECT_TAG_KEY and tag.get("Value", "").strip():
            return True
    return False


def _expired_snapshots(cutoff: datetime) -> list[dict[str, Any]]:
    """Return snapshots owned by this account started before ``cutoff``."""
    expired: list[dict[str, Any]] = []
    paginator = ec2.get_paginator("describe_snapshots")
    for page in paginator.paginate(OwnerIds=["self"]):
        for snapshot in page["Snapshots"]:
            if snapshot["StartTime"] < cutoff:
                expired.append(snapshot)
    return expired


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Entry point. Returns a summary of deleted / skipped snapshots."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS)
    logger.info(
        "Scanning snapshots older than %s days (cutoff=%s, dry_run=%s)",
        RETENTION_DAYS,
        cutoff.isoformat(),
        DRY_RUN,
    )

    ami_snapshots = _ami_referenced_snapshot_ids()
    deleted: list[str] = []
    skipped_protected: list[str] = []
    skipped_ami: list[str] = []
    errors: list[str] = []

    for snapshot in _expired_snapshots(cutoff):
        snapshot_id = snapshot["SnapshotId"]

        if snapshot_id in ami_snapshots:
            skipped_ami.append(snapshot_id)
            continue
        if _is_protected(snapshot):
            skipped_protected.append(snapshot_id)
            continue

        age_days = (datetime.now(timezone.utc) - snapshot["StartTime"]).days
        if DRY_RUN:
            logger.info(
                "[dry-run] would delete %s (%s GiB, %s days old)",
                snapshot_id,
                snapshot["VolumeSize"],
                age_days,
            )
            deleted.append(snapshot_id)
            continue

        try:
            ec2.delete_snapshot(SnapshotId=snapshot_id)
            logger.info("Deleted %s (%s days old)", snapshot_id, age_days)
            deleted.append(snapshot_id)
        except ClientError as exc:
            # e.g. InvalidSnapshot.InUse — keep going, report at the end.
            logger.warning("Failed to delete %s: %s", snapshot_id, exc)
            errors.append(snapshot_id)

    summary = {
        "dry_run": DRY_RUN,
        "retention_days": RETENTION_DAYS,
        "deleted": len(deleted),
        "skipped_protected": len(skipped_protected),
        "skipped_ami_backed": len(skipped_ami),
        "errors": len(errors),
    }
    logger.info("Summary: %s", summary)
    return summary
