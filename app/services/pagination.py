from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from app.schemas.common import decode_cursor, encode_cursor


def paginate(db: Session, query, model, limit: int, cursor: str | None, descending: bool = False, sort_col=None):
    """Keyset pagination on (sort_col, id); sort_col defaults to created_at and must be a non-null datetime.

    Returns (rows, next_cursor); each row's first element is `model`.
    """
    col = sort_col if sort_col is not None else model.created_at
    if cursor:
        ts, id_ = decode_cursor(cursor)
        if descending:
            query = query.where(or_(col < ts, and_(col == ts, model.id < id_)))
        else:
            query = query.where(or_(col > ts, and_(col == ts, model.id > id_)))
    order = (col.desc(), model.id.desc()) if descending else (col, model.id)
    rows = db.execute(query.order_by(*order).limit(limit + 1)).all()
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1][0]
        next_cursor = encode_cursor(getattr(last, col.key), last.id)
    return rows, next_cursor
