"""Paginated Episode cards backed by the same projection as snapshot totals."""

from sqlalchemy import Connection

from egoflow.persistence.annotations.projection import entries, project
from egoflow.persistence.annotations.statistics import projected_stats
from egoflow.persistence.versioning import history
from egoflow.persistence.versioning.history import Record


def page(c: Connection, dataset: str, sid: str, offset: int, limit: int) -> Record:
    history.snapshot(c, dataset, sid)
    episodes = project(c, dataset, entries(c, dataset, sid))
    page_rows = episodes[offset : offset + limit]
    sources = {e.source.snapshot for e in page_rows}
    cards = {
        (root, row["item_id"]): row
        for root in sources
        for row in history.samples(
            c,
            dataset,
            root,
            item_ids=[e.source.item for e in page_rows if e.source.snapshot == root],
        )
    }
    result = []
    for e in page_rows:
        ref = e.source
        card = cards[ref.snapshot, ref.item]
        result.append(
            dict(
                card,
                segment_count=e.segment_count,
                segment_set_id=None if e.projected is not None else ref.segment_set,
                covered_us=e.row["covered_us"] or 0,
                gap_count=e.gap_count,
                projected_segments=e.projected,
            )
        )
    stats = projected_stats(episodes)
    return dict(
        total=stats.episode_count,
        segment_count=stats.segment_count,
        gap_count=stats.gap_count,
        items=result,
    )
