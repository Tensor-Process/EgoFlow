"""Snapshot totals for dataset cards, history and training previews."""

import json
import logging
from collections.abc import Iterable

from sqlalchemy import Connection

from egoflow.datasets.annotations.episodes import EpisodeStats, SnapshotCounts
from egoflow.persistence.annotations.projection import Entry, entries, project
from egoflow.persistence.common import rows

logger = logging.getLogger(__name__)


def projected_stats(episodes: list[Entry]) -> EpisodeStats:
    """Count selected labels once per parent, including concurrent tracks."""
    return EpisodeStats(
        episode_count=len(episodes),
        segment_count=sum(e.segment_count for e in episodes),
        gap_count=sum(e.gap_count for e in episodes),
        hand_count=sum(e.row["hand_id"] is not None for e in episodes),
        semantic_count=sum(
            e.row["semantic_id"] is not None or e.segment_count > 0 for e in episodes
        ),
        calibration_count=sum(e.row["calibration_id"] is not None for e in episodes),
    )


def action_stats(
    c: Connection, dataset: str, sid: str, items: list[Entry] | None = None
) -> EpisodeStats | None:
    try:
        if items is None:
            items = entries(c, dataset, sid)
        return projected_stats(project(c, dataset, items))
    except ValueError as exc:
        # Unresolvable provenance should not prevent browsing the remaining snapshots.
        logger.warning("Cannot resolve episode statistics for snapshot %s: %s", sid, exc)
        return None


def snapshot_counts(c: Connection, snapshots: Iterable[str]) -> dict[str, SnapshotCounts]:
    """Aggregate members and native episode coverage together. Only actions need lineage.

    An episode with no interval set has one uncovered interval, just like the timeline.
    Missing legacy provenance must not turn a clip count into an episode count or
    prevent the user from opening unrelated snapshots.
    """
    ids = list(dict.fromkeys(snapshots))
    if not ids:
        return {}
    data = rows(
        c,
        """SELECT s.id, s.dataset_id,
          count(x.item_id) AS member_count,
          coalesce(sum(z.segment_count),0) AS segment_count,
          sum(CASE WHEN x.item_id IS NULL THEN 0 ELSE coalesce(z.gap_count,1) END) AS gap_count,
          count(x.hand_id) AS hand_count,
          count(x.semantic_id) AS semantic_count,
          count(x.segment_set_id) AS annotated_timeline_count,
          count(CASE WHEN x.semantic_id IS NOT NULL OR z.segment_count>0
                     THEN 1 END) AS semantic_coverage,
          count(x.calibration_id) AS calibration_count,
          count(i.action_id) AS action_count, count(clip.id) AS clip_count
        FROM dataset_snapshots s
        LEFT JOIN dataset_snapshot_items x ON x.snapshot_id=s.id
        LEFT JOIN dataset_version_items i ON i.id=x.item_id
        LEFT JOIN segment_set_revisions z ON z.id=x.segment_set_id
        LEFT JOIN semantic_caption_clips clip ON clip.video_stream_id=x.video_stream_id
        WHERE s.id IN (SELECT value FROM json_each(:ids)) GROUP BY s.id""",
        ids=json.dumps(ids),
    )
    result = {}
    for row in data:
        sid = row.pop("id")
        dataset = row.pop("dataset_id")
        members = row.pop("member_count")
        gaps = row.pop("gap_count")
        semantic = row.pop("semantic_coverage")
        if row["action_count"] or row["clip_count"]:
            stats = action_stats(c, dataset, sid)
        else:
            stats = EpisodeStats(
                episode_count=members,
                segment_count=row["segment_count"],
                gap_count=gaps,
                hand_count=row["hand_count"],
                semantic_count=semantic,
                calibration_count=row["calibration_count"],
            )
        result[sid] = SnapshotCounts(**row, episode_stats=stats)
    return result
