#!/usr/bin/env python3
"""Bounded HTTP availability experiment for the isolated SSLE lab."""

from __future__ import annotations

import argparse
import ipaddress
import json
import socket
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from urllib.parse import urlparse
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

MAX_REQUESTS = 5000
MAX_CONCURRENCY = 40

class NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, msg, headers, new_url):
        return None


OPENER = build_opener(NoRedirectHandler())


@dataclass
class Result:
    ok: bool
    status: int | None
    elapsed_ms: float
    error: str | None = None


def resolve_private_target(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("target must be an http(s) URL with a hostname")
    if parsed.username or parsed.password:
        raise ValueError("credentials in target URLs are not allowed")
    addresses = {info[4][0] for info in socket.getaddrinfo(parsed.hostname, parsed.port, type=socket.SOCK_STREAM)}
    if not addresses:
        raise ValueError("target hostname did not resolve")
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if not (ip.is_loopback or ip.is_private):
            raise ValueError(f"target resolved outside the private lab networks: {address}")


def request_once(url: str, timeout: float) -> Result:
    started = time.perf_counter()
    try:
        request = Request(url, headers={"User-Agent": "ssle-bounded-lab-load/1.0"})
        with OPENER.open(request, timeout=timeout) as response:
            response.read(1024)
            status = response.status
        return Result(status < 500, status, (time.perf_counter() - started) * 1000)
    except HTTPError as error:
        return Result(False, error.code, (time.perf_counter() - started) * 1000, str(error))
    except Exception as error:  # noqa: BLE001 - report each bounded request failure
        return Result(False, None, (time.perf_counter() - started) * 1000, str(error))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", help="private lab HTTP(S) URL")
    parser.add_argument("--requests", type=int, default=40)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--timeout", type=float, default=5.0)
    parser.add_argument("--confirm-lab", action="store_true", required=True)
    args = parser.parse_args()

    if args.requests < 1 or args.requests > MAX_REQUESTS:
        parser.error(f"--requests must be between 1 and {MAX_REQUESTS}")
    if args.concurrency < 1 or args.concurrency > MAX_CONCURRENCY:
        parser.error(f"--concurrency must be between 1 and {MAX_CONCURRENCY}")
    if not 0.1 <= args.timeout <= 10:
        parser.error("--timeout must be between 0.1 and 10 seconds")
    try:
        resolve_private_target(args.target)
    except ValueError as error:
        parser.error(str(error))

    results: list[Result] = []
    with ThreadPoolExecutor(max_workers=args.concurrency) as executor:
        futures = [executor.submit(request_once, args.target, args.timeout) for _ in range(args.requests)]
        for future in as_completed(futures):
            results.append(future.result())

    successful = sum(result.ok for result in results)
    failed = len(results) - successful
    latencies = sorted(result.elapsed_ms for result in results)
    p95_index = min(len(latencies) - 1, max(0, int(len(latencies) * 0.95) - 1))
    summary = {
        "target": args.target,
        "requests": len(results),
        "concurrency": args.concurrency,
        "successful": successful,
        "failed_or_5xx": failed,
        "median_ms": round(latencies[len(latencies) // 2], 2),
        "p95_ms": round(latencies[p95_index], 2),
        "errors": [result.error for result in results if result.error][:5],
    }
    print(json.dumps(summary, indent=2))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
