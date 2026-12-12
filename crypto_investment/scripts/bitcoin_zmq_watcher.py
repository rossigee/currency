#!/usr/bin/env python3
"""ZMQ watcher for Bitcoin Core -> Odoo XPUB sync trigger.

Subscribes to Bitcoin Core ZMQ rawblock/rawtx notifications and triggers the
Odoo crypto Core sync endpoint. This provides event-driven sync; Odoo cron
remains the long-poll fallback.

Environment variables:
  BITCOIN_ZMQ_ENDPOINT  e.g. tcp://bitcoin:28332 (rawblock) or comma-separated
  ODOO_SYNC_URL         e.g. https://odoo.example.com/crypto/bitcoin/core/sync
  ODOO_API_KEY          API key bearer token (from Vault/secret, not hardcoded)
  DEBOUNCE_SECONDS      default 5
"""

import logging
import os
import time

import requests

try:
    import zmq
except Exception as e:
    raise SystemExit(f"pyzmq is required: {e}") from e
logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
log = logging.getLogger("bitcoin-zmq-watcher")


def trigger_sync(url, api_key):
    resp = requests.post(
        url, headers={"Authorization": f"Bearer {api_key}"}, timeout=30
    )
    resp.raise_for_status()
    log.info("sync triggered: %s", resp.text[:200])


def main():
    endpoints = [
        e.strip()
        for e in os.environ.get("BITCOIN_ZMQ_ENDPOINT", "tcp://127.0.0.1:28332").split(
            ","
        )
        if e.strip()
    ]
    sync_url = os.environ["ODOO_SYNC_URL"]
    api_key = os.environ["ODOO_API_KEY"]
    debounce = float(os.environ.get("DEBOUNCE_SECONDS", "5"))
    ctx = zmq.Context()
    sockets = []
    poller = zmq.Poller()
    for endpoint in endpoints:
        s = ctx.socket(zmq.SUB)
        s.connect(endpoint)
        s.setsockopt(zmq.SUBSCRIBE, b"rawblock")
        s.setsockopt(zmq.SUBSCRIBE, b"rawtx")
        poller.register(s, zmq.POLLIN)
        sockets.append(s)
        log.info("subscribed %s", endpoint)
    last_trigger = 0.0
    pending = False
    while True:
        timeout_ms = (
            1000
            if not pending
            else max(0, int((debounce - (time.time() - last_trigger)) * 1000))
        )
        events = dict(poller.poll(timeout_ms))
        if events:
            for s in events:
                try:
                    topic, body, _seq = s.recv_multipart()
                    log.debug("zmq %s %s bytes", topic, len(body))
                    pending = True
                except Exception:
                    log.exception("zmq recv failed")
        if pending and time.time() - last_trigger >= debounce:
            try:
                trigger_sync(sync_url, api_key)
                last_trigger = time.time()
                pending = False
            except Exception:
                log.exception("sync trigger failed")
                time.sleep(5)


if __name__ == "__main__":
    main()
