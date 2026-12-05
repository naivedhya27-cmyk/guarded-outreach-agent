import os
import sys
from datetime import timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from guarded_outreach.campaigns import World  # noqa: E402


def verified(name: str, days_ago: int = 0, **kw) -> World:
    """A world whose campaign already carries its true statuses, verified ``days_ago`` days ago."""
    w = World.build([name], **kw)
    for c in w.campaigns[name]:
        c.status = w.truth[c.email]
        c.verified_at = w.clock.now() - timedelta(days=days_ago)
    return w


@pytest.fixture
def verified_world():
    return verified
