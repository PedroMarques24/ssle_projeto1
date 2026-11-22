#!/usr/bin/env python3
"""Telemetry fraud and reputation scoring experiment for the SSLE lab."""

from __future__ import annotations

import argparse
import ipaddress
import json
import socket
import sys
import time
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


def resolve_private_target(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("target must be an http(s) URL with a hostname")
    if parsed.username or parsed.password:
        raise ValueError("credentials in target URLs are not allowed")
    addresses = {
        info[4][0]
        for info in socket.getaddrinfo(parsed.hostname, parsed.port, type=socket.SOCK_STREAM)
    }
    if not addresses:
        raise ValueError("target hostname did not resolve")
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if not (ip.is_loopback or ip.is_private):
            raise ValueError(f"target resolved outside private lab networks: {address}")


def send_telemetry(url: str, device_id: str, temperature: float, timeout: float = 5.0) -> dict:
    payload = json.dumps({"device_id": device_id, "temperature": temperature}).encode("utf-8")
    req = Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": "ssle-telemetry-test/1.0"},
        method="POST",
    )
    started = time.perf_counter()
    try:
        with urlopen(req, timeout=timeout) as resp:
            elapsed_ms = (time.perf_counter() - started) * 1000
            headers = dict(resp.headers)
            body = json.loads(resp.read().decode("utf-8"))
            return {
                "status": resp.status,
                "elapsed_ms": round(elapsed_ms, 2),
                "spam_flag": headers.get("X-Spam-Flag", "NO"),
                "fraud_score": headers.get("X-Fraud-Score", "0.0"),
                "body": body,
            }
    except HTTPError as err:
        elapsed_ms = (time.perf_counter() - started) * 1000
        headers = dict(err.headers)
        try:
            body = json.loads(err.read().decode("utf-8"))
        except Exception:
            body = {"error": str(err)}
        return {
            "status": err.code,
            "elapsed_ms": round(elapsed_ms, 2),
            "spam_flag": headers.get("X-Spam-Flag", "UNKNOWN"),
            "fraud_score": headers.get("X-Fraud-Score", "N/A"),
            "body": body,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", help="Ingestion URL (e.g. http://localhost:5001/ingest)")
    parser.add_argument("--confirm-lab", action="store_true", required=True)
    args = parser.parse_args()

    try:
        resolve_private_target(args.target)
    except ValueError as err:
        parser.error(str(err))

    print(f"=== Testing Telemetry Ingestion & Reputation at {args.target} ===\n")

    # Test 1: Legitimate reading
    print("[1] Sending legitimate sensor reading (device_id=sensor-001, temp=22.5)...")
    res1 = send_telemetry(args.target, "sensor-001", 22.5)
    print(f"    Status: {res1['status']} | Spam-Flag: {res1['spam_flag']} | Score: {res1['fraud_score']}")
    print(f"    Response: {res1['body']}\n")

    # Test 2: Out of bounds + untrusted device
    print("[2] Sending fraudulent reading from untrusted device (device_id=rogue-bot-99, temp=98.0)...")
    res2 = send_telemetry(args.target, "rogue-bot-99", 98.0)
    print(f"    Status: {res2['status']} | Spam-Flag: {res2['spam_flag']} | Score: {res2['fraud_score']}")
    print(f"    Response: {res2['body']}\n")

    # Test 3: Sudden abnormal jump on legitimate sensor
    print("[3] Sending sudden erratic jump on sensor-001 (temp=75.0)...")
    res3 = send_telemetry(args.target, "sensor-001", 75.0)
    print(f"    Status: {res3['status']} | Spam-Flag: {res3['spam_flag']} | Score: {res3['fraud_score']}")
    print(f"    Response: {res3['body']}\n")

    print("=== Test Summary ===")
    print(f"Legitimate reading accepted: {res1['status'] in (200, 201)}")
    print(f"Fraudulent readings rejected (HTTP 422): {res2['status'] == 422}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
