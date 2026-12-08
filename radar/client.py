"""CoinGecko on-chain client.

Keyless calls go to GeckoTerminal. COINGECKO_API_KEY switches the same paths
to the Pro on-chain API. COINGECKO_DEMO_API_KEY is used only when the Pro key
is empty. Megafilter, top holders, and the holders chart are Pro/Analyst
calls: they are not sent on the keyless or Demo clients.
"""

from __future__ import annotations

import logging
import time
from collections import deque

import httpx

from radar.config import Settings

log = logging.getLogger("radar.client")

PAUSE_DRIFT_SECONDS = 5.0


class ApiError(Exception):
    def __init__(self, status: int, path: str):
        self.status = status
        self.path = path
        super().__init__(f"HTTP {status} for {path}")


class Pace:
    def __init__(self, per_minute: int, min_interval: float, sleep, clock):
        self.per_minute = per_minute
        self.min_interval = min_interval
        self.sleep = sleep
        self.clock = clock
        self.stamps: deque[float] = deque()
        self.wall = time.time

    def sync_after_pause(self) -> bool:
        """Detect a machine pause: the wall clock advanced but the monotonic clock did not.

        Returns True when the wall clock ran ahead of the monotonic clock by more
        than PAUSE_DRIFT_SECONDS since the previous call.
        """
        offset = self.wall() - self.clock()
        previous = getattr(self, "_offset", None)
        self._offset = offset
        return previous is not None and offset - previous > PAUSE_DRIFT_SECONDS

    def wait(self) -> None:
        if self.sync_after_pause():
            self.stamps.clear()
            log.warning("wall clock jumped ahead of monotonic clock (machine pause); pacing history cleared")
        now = self.clock()
        self._drop(now)
        if self.stamps and self.min_interval > 0:
            gap = now - self.stamps[-1]
            if gap < self.min_interval:
                self.sleep(self.min_interval - gap)
                now = self.clock()
                self._drop(now)
        while len(self.stamps) >= self.per_minute:
            before = now
            delay = 60 - (now - self.stamps[0]) + 0.05
            self.sleep(min(max(delay, 0), 60.0))
            now = self.clock()
            self._drop(now)
            if now <= before:
                break
        self.stamps.append(self.clock())

    def _drop(self, now: float) -> None:
        while self.stamps and now - self.stamps[0] >= 60:
            self.stamps.popleft()


class OnchainClient:
    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep=time.sleep,
        clock=time.monotonic,
        min_interval: float | None = None,
        per_minute: int | None = None,
    ):
        self.settings = settings
        default_per_minute, default_interval = settings.pace
        self._pace = Pace(
            per_minute if per_minute is not None else default_per_minute,
            default_interval if min_interval is None else min_interval,
            sleep,
            clock,
        )
        self._http = httpx.Client(
            transport=transport,
            timeout=httpx.Timeout(connect=10.0, read=20.0, write=10.0, pool=10.0),
            follow_redirects=False,
        )
        self.requests_made = 0
        self.pro_blocked = False

    @property
    def supports_pro(self) -> bool:
        return self.settings.mode == "pro" and not self.pro_blocked

    def close(self) -> None:
        self._http.close()

    def _get(self, path: str, params: dict | None = None) -> dict:
        url = self.settings.base_url.rstrip("/") + "/" + path.lstrip("/")
        headers = self.settings.request_headers()
        last_status = 0
        for attempt in range(4):
            self._pace.wait()
            try:
                response = self._http.get(url, params=params, headers=headers)
            except httpx.HTTPError as exc:
                log.warning("request failed on %s (%s)", path, type(exc).__name__)
                if attempt == 3:
                    raise ApiError(0, path) from None
                self._pace.sleep(min(2**attempt, 8))
                continue
            self.requests_made += 1
            if response.status_code == 429:
                last_status = 429
                retry_after = response.headers.get("Retry-After")
                try:
                    hinted = float(retry_after) if retry_after is not None else 0.0
                except ValueError:
                    hinted = 0.0
                delay = min(max(hinted, 20.0), 60.0)
                log.info("rate limited on %s; backing off %.0fs", path, delay)
                self._pace.sleep(delay)
                if attempt >= 1:
                    raise ApiError(429, path)
                continue
            if response.status_code >= 500:
                last_status = response.status_code
                if attempt == 3:
                    raise ApiError(response.status_code, path)
                self._pace.sleep(min(2**attempt, 8))
                continue
            if response.status_code >= 300:
                raise ApiError(response.status_code, path)
            try:
                return response.json()
            except ValueError:
                raise ApiError(response.status_code, path) from None
        raise ApiError(last_status, path)

    def _pro_get(self, path: str, params: dict | None = None) -> dict | None:
        if not self.supports_pro:
            return None
        try:
            return self._get(path, params)
        except ApiError as err:
            if err.status in {401, 403}:
                self.pro_blocked = True
                log.warning("Pro endpoint returned %s; further Pro-only calls are paused", err.status)
            else:
                log.info("Pro endpoint skipped: %s", err)
            return None

    def new_pools(self, page: int = 1) -> dict:
        return self._get(
            f"/networks/{self.settings.network}/new_pools",
            {"page": page, "include": "base_token,quote_token,dex"},
        )

    def trending_pools(self, page: int = 1) -> dict:
        return self._get(
            f"/networks/{self.settings.network}/trending_pools",
            {"page": page, "include": "base_token,quote_token,dex"},
        )

    def token_info(self, address: str) -> dict:
        return self._get(f"/networks/{self.settings.network}/tokens/{address}/info")

    def pools_multi(self, addresses: list[str]) -> dict:
        joined = ",".join(addresses)
        return self._get(
            f"/networks/{self.settings.network}/pools/multi/{joined}",
            {"include": "base_token,quote_token"},
        )

    def pool_ohlcv(
        self,
        address: str,
        *,
        timeframe: str,
        aggregate: int,
        limit: int,
        before_timestamp: int,
    ) -> dict:
        return self._get(
            f"/networks/{self.settings.network}/pools/{address}/ohlcv/{timeframe}",
            {
                "aggregate": aggregate,
                "limit": limit,
                "currency": "usd",
                "token": "base",
                "before_timestamp": before_timestamp,
            },
        )

    def megafilter_newest(self) -> dict | None:
        """Young Solana pools with at least $5k reserve. Pro/Analyst only."""
        return self._pro_get(
            "/pools/megafilter",
            {
                "networks": self.settings.network,
                "sort": "pool_created_at_desc",
                "pool_created_hour_max": 6,
                "reserve_in_usd_min": 5000,
                "include": "base_token,quote_token,dex",
                "page": 1,
            },
        )

    def top_holders(self, address: str) -> dict | None:
        return self._pro_get(
            f"/networks/{self.settings.network}/tokens/{address}/top_holders",
            {"holders": "10"},
        )

    def holders_chart(self, address: str) -> dict | None:
        return self._pro_get(
            f"/networks/{self.settings.network}/tokens/{address}/holders_chart",
            {"days": "7"},
        )
