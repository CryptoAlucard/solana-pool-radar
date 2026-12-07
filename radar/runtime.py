from __future__ import annotations

import threading


class Runtime:
    def __init__(self, settings, db, client):
        self.settings = settings
        self.db = db
        self.client = client
        self.stop = threading.Event()


CURRENT: Runtime | None = None
