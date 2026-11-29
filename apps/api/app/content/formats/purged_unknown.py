"""`purged_unknown`: a purged body whose format the backfill could not derive.

The resolver returns it only for a revision without content. It has no save
shape; its projections see no body.
"""

from app.content.formats.plain import plain_spec
from app.content.formats.spec import PURGED_UNKNOWN

SPEC = plain_spec(PURGED_UNKNOWN)
