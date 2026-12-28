"""Storage primitives shared by the caption runner and the annotation editor."""

from collections.abc import Sequence
from uuid import uuid4

from sqlalchemy import Connection, text

from egoflow.core.contracts import content_digest
from egoflow.datasets.annotations.model import AnnotationScope, Segment
from egoflow.datasets.annotations.timeline import summarize
from egoflow.datasets.preview_contracts import GalleryError
from egoflow.persistence.common import rows, timestamp


def resolve_scope(c: Connection, item_id: str, set_id: str | None = None) -> AnnotationScope:
    if set_id:
        bound = (
            c.execute(
                text("""SELECT a.recording_id,a.source_revision_id,a.reference_stream_id,
                   a.episode_id,a.start_us,a.end_us
            FROM segment_set_revisions z JOIN annotation_scopes a ON a.id=z.scope_id
            WHERE z.id=:id"""),
                dict(id=set_id),
            )
            .mappings()
            .one()
        )
        return AnnotationScope.model_validate(bound)
    matches = rows(
        c,
        """SELECT i.recording_id, i.source_revision_id, i.video_stream_id AS reference_stream_id,
        coalesce(a.episode_id,e.id) AS episode_id,
        coalesce(act.first_pts_us,e.start_us,0) AS start_us,
        coalesce(act.end_us,e.end_us,r.duration_us) AS end_us
        FROM dataset_version_items i JOIN recordings r ON r.id=i.recording_id
        LEFT JOIN action_samples act ON act.id=i.action_id
        LEFT JOIN segment_set_revisions z ON z.id=act.segment_set_id
        LEFT JOIN annotation_scopes a ON a.id=z.scope_id
        LEFT JOIN episodes e ON e.recording_id=i.recording_id AND i.action_id IS NULL
        WHERE i.id=:item""",
        item=item_id,
    )
    if (
        len(matches) != 1
        or not matches[0]["end_us"]
        or matches[0]["end_us"] <= matches[0]["start_us"]
    ):
        raise GalleryError("SCOPE_UNRESOLVED", "请先确定唯一的任务范围及有效时长")
    return AnnotationScope.model_validate(matches[0])


def scope_id(c: Connection, dataset: str, scope: AnnotationScope) -> str:
    data = dict(scope.model_dump(), dataset=dataset)
    known = c.scalar(
        text("""SELECT id FROM annotation_scopes WHERE dataset_id=:dataset
        AND recording_id=:recording_id AND reference_stream_id=:reference_stream_id
        AND episode_id IS :episode_id AND start_us=:start_us AND end_us=:end_us"""),
        data,
    )
    if known:
        return str(known)
    identifier = str(uuid4())
    c.execute(
        text("""INSERT INTO annotation_scopes
        (id,dataset_id,source_revision_id,recording_id,episode_id,reference_stream_id,
         start_us,end_us,created_at)
        VALUES (:id,:dataset,:source_revision_id,:recording_id,:episode_id,:reference_stream_id,
         :start_us,:end_us,:now)"""),
        dict(data, id=identifier, now=timestamp()),
    )
    return identifier


def selected(c: Connection, set_id: str | None) -> tuple[Segment, ...]:
    if set_id is None:
        return ()
    return tuple(
        Segment.model_validate(row)
        for row in rows(
            c,
            """SELECT
        r.id AS revision_id,r.segment_id,r.track,r.start_us,r.end_us,
        r.description,r.review_state,r.origin
        FROM segment_set_members m JOIN segment_revisions r ON r.id=m.revision_id
        WHERE m.set_id=:z ORDER BY m.position""",
            z=set_id,
        )
    )


def store_set(
    c: Connection,
    scope: str,
    duration_us: int,
    previous: str | None,
    segments: Sequence[Segment],
    *,
    actor: str,
    policy: str,
) -> str:
    """Persist only changed revisions. Deferred FKs allow sealing the set last."""
    before = {s.segment_id: s for s in selected(c, previous)}
    new_set = str(uuid4())
    now = timestamp()
    additions = []
    members = []
    for position, s in enumerate(segments):
        old = before.get(s.segment_id)
        if old != s:
            content = s.model_dump(mode="json", exclude={"segment_id", "revision_id"})
            additions.append(
                dict(
                    s.model_dump(),
                    scope=scope,
                    parent=old.revision_id if old else None,
                    digest=content_digest(content),
                    actor=actor,
                    now=now,
                )
            )
        members.append(
            dict(z=new_set, scope=scope, pos=position, segment=s.segment_id, rev=s.revision_id)
        )
    if additions:
        c.execute(
            text("""INSERT INTO segment_revisions (id,scope_id,segment_id,parent_revision_id,
            track,start_us,end_us,description,review_state,origin,content_hash,created_by,created_at)
            VALUES (:revision_id,:scope,:segment_id,:parent,:track,:start_us,:end_us,:description,
            :review_state,:origin,:digest,:actor,:now)"""),
            additions,
        )
    if members:
        c.execute(
            text("""INSERT INTO segment_set_members(set_id,scope_id,position,segment_id,revision_id)
            VALUES (:z,:scope,:pos,:segment,:rev)"""),
            members,
        )
    summary = summarize(segments, duration_us)
    c.execute(
        text("""INSERT INTO segment_set_revisions
        (id,scope_id,parent_set_id,policy_version,content_hash,segment_count,covered_us,
         gap_count,needs_review_count,created_by,created_at)
        VALUES (:z,:scope,:previous,:policy,:digest,:count,:covered,:gaps,:review,:actor,:now)"""),
        dict(
            z=new_set,
            scope=scope,
            previous=previous,
            policy=policy,
            digest=content_digest([s.revision_id for s in segments]),
            count=len(segments),
            covered=summary.covered_us,
            gaps=len(summary.gaps),
            review=summary.needs_review_count,
            actor=actor,
            now=now,
        ),
    )
    return new_set


def released_sets(c: Connection, sid: str) -> dict[str, dict[str, object]]:
    """Include empty sets too. Fetch all member rows in one ordered scan."""
    scopes = rows(
        c,
        """SELECT z.id AS set_id,a.recording_id,a.source_revision_id,a.episode_id,
        a.reference_stream_id,a.start_us,a.end_us
        FROM dataset_snapshot_items x JOIN segment_set_revisions z ON z.id=x.segment_set_id
        JOIN annotation_scopes a ON a.id=z.scope_id WHERE x.snapshot_id=:sid""",
        sid=sid,
    )
    segments: dict[str, list[Segment]] = {a["set_id"]: [] for a in scopes}
    for row in rows(
        c,
        """SELECT m.set_id,r.id AS revision_id,r.segment_id,r.track,
        r.start_us,r.end_us,r.description,r.review_state,r.origin FROM dataset_snapshot_items x
        JOIN segment_set_members m ON m.set_id=x.segment_set_id
        JOIN segment_revisions r ON r.id=m.revision_id
        WHERE x.snapshot_id=:sid ORDER BY m.set_id,m.position""",
        sid=sid,
    ):
        segments[row.pop("set_id")].append(Segment.model_validate(row))
    result: dict[str, dict[str, object]] = {}
    for row in scopes:
        key = row.pop("set_id")
        result[key] = {"scope": row, "segments": segments[key]}
    return result
