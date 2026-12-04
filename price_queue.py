"""A single Yahoo request queue shared by company searches and manual refreshes."""
import logging
import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import requests

import market_data as market


def retry_seconds(value, fallback, now):
    try:
        return max(1, int(value))
    except (TypeError, ValueError):
        if value:
            try:
                return max(1, parsedate_to_datetime(value).timestamp() - now)
            except (TypeError, ValueError, OverflowError):
                pass
        return fallback


class PriceQueue:
    def __init__(self, data):
        self.data = data
        self.condition = threading.Condition()
        self.pending = {}
        self.states = {}
        self.checked = {}
        self.failures = {}
        self.blocked_until = 0
        self.throttles = 0
        self.active = None
        self.thread = None
        self.stopping = False
        self.universe = None
        self.background = iter(())
        self.next_sweep = 0

    def start(self, universe=None):
        self.universe = universe
        if market.yahoo_enabled():
            self.thread = threading.Thread(target=self._run, name="yahoo-prices", daemon=True)
            self.thread.start()

    def close(self):
        with self.condition:
            self.stopping = True
            self.condition.notify_all()
        if self.thread:
            self.thread.join()

    def request(self, symbol, force=False):
        with self.condition:
            if self.thread is None or self.stopping or symbol == self.active or symbol in self.pending:
                return
            now = time.time()
            if not force and now - self.checked.get(symbol, 0) < 900:
                return
            self.pending[symbol] = now
            self.states[symbol] = {"state":"queued", "status":"Yahoo 시세 조회 대기"}
            self.condition.notify()

    def info(self, symbol):
        with self.condition:
            if not market.yahoo_enabled():
                return {"state":"off", "status":"Yahoo 자동 조회 꺼짐"}
            state = self.states.get(symbol, {})
            if symbol in self.pending and self.blocked_until > time.time():
                return self._retry_state("Yahoo 요청 제한", max(self.blocked_until, self.pending[symbol]))
            return state.copy()

    @staticmethod
    def _retry_state(reason, when):
        return {"state":"retry", "status":reason+" · 자동 재시도 예정",
                "retry_at":datetime.fromtimestamp(when,timezone.utc).isoformat()}

    def _run(self):
        while True:
            with self.condition:
                while not self.stopping:
                    now = time.time()
                    if self.blocked_until > now:
                        self.condition.wait(self.blocked_until-now)
                        continue
                    if self.pending and min(self.pending.values()) <= now:
                        symbol = min(self.pending, key=self.pending.get)
                        del self.pending[symbol]
                    else:
                        symbol = self._next_background(now)
                    if symbol:
                        self.active = symbol
                        self.states[symbol] = {"state":"loading", "status":"Yahoo 시세 조회 중"}
                        break
                    wake_at = list(self.pending.values())
                    if self.universe:
                        wake_at.append(self.next_sweep)
                    self.condition.wait(max(.1,min(wake_at)-now) if wake_at else None)
                if self.stopping:
                    return
            error = None
            try:
                market.refresh_prices(symbol, self.data)
                try:
                    from consensus import refresh_cap
                    refresh_cap(symbol,self.data)
                except (requests.RequestException,ValueError,OSError) as cap_error:
                    logging.getLogger(__name__).info("Yahoo market cap %s: %s",symbol,cap_error)
            except Exception as exc:
                error = exc
                logging.getLogger(__name__).warning("Yahoo %s: %s", symbol, exc)
            with self.condition:
                self._finish(symbol, error, time.time())
                self.active = None

    def _next_background(self, now):
        if self.universe is None:
            return None
        if now >= self.next_sweep:
            # Refresh older/missing histories first; an interrupted sweep resumes from the saved files.
            seen={p.stem:p.stat().st_mtime for p in (self.data/"prices").glob("*.csv")}
            stocks=(r["ticker"] for r in self.universe())
            self.background=iter(sorted(stocks,key=lambda t:(seen.get(t,0),t)))
            self.next_sweep=now+86400
        for symbol in self.background:
            if symbol in self.pending or now-self.checked.get(symbol,0)<86400:
                continue
            path=self.data/"prices"/(symbol+".csv")
            if not path.exists() or now-path.stat().st_mtime>=86400:
                return symbol
        return None

    def _finish(self, symbol, error, now):
        response = getattr(error, "response", None)
        code = response.status_code if response is not None else None
        if code == 429:
            fallback = (60, 300, 900)[min(self.throttles, 2)]
            self.throttles += 1
            self.blocked_until = now + retry_seconds(response.headers.get("Retry-After"), fallback, now)
            self.pending[symbol] = self.blocked_until
            self.states[symbol] = self._retry_state("Yahoo 요청 제한", self.blocked_until)
            return
        if isinstance(error, (requests.ConnectionError, requests.Timeout)) or code is not None and 500 <= code < 600:
            attempt = self.failures.get(symbol, 0)
            self.failures[symbol] = attempt + 1
            when = now + (60, 300, 900)[min(attempt, 2)]
            self.pending[symbol] = when
            self.states[symbol] = self._retry_state("Yahoo 일시적 연결 오류", when)
            return
        self.checked[symbol] = now
        self.failures.pop(symbol, None)
        if error is None:
            self.states.pop(symbol, None)
            self.throttles = 0
            self.blocked_until = 0
        else:
            reason = f"Yahoo 조회 실패 (HTTP {code})" if code else "Yahoo 시세 데이터 확인 실패"
            self.states[symbol] = {"state":"error", "status":reason, "refresh_error":True}
