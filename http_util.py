"""Tiny HTTP helper built on the standard library (no pip install needed).

Retries on network errors and on 429 / 5xx responses, waiting a little longer
each time, and waits between calls so we stay polite to the public APIs.
"""
import json
import time
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "ku-funding-tracker/1.0 (student research project)"
MIN_SECONDS_BETWEEN_CALLS = 1.0   # NIH asks for no more than 1 request per second

_last_call = 0.0


def _wait_turn():
    global _last_call
    gap = time.time() - _last_call
    if gap < MIN_SECONDS_BETWEEN_CALLS:
        time.sleep(MIN_SECONDS_BETWEEN_CALLS - gap)
    _last_call = time.time()


def request_json(url, payload=None, params=None, retries=4, timeout=60):
    """GET (payload=None) or POST JSON (payload=dict) and return the parsed reply."""
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"

    for attempt in range(retries + 1):
        _wait_turn()
        req = urllib.request.Request(url, data=data, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            body = err.read().decode("utf-8", "replace")[:500]
            if err.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(2 ** attempt * 2)
                continue
            raise RuntimeError(f"HTTP {err.code} from {url}\n{body}") from err
        except (urllib.error.URLError, TimeoutError) as err:
            if attempt < retries:
                time.sleep(2 ** attempt * 2)
                continue
            raise RuntimeError(f"Could not reach {url}: {err}") from err
