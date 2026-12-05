from __future__ import annotations

import asyncio
import re
import socket
import ssl
from datetime import datetime, timezone
from typing import Any


def normalize_domain(raw: str) -> str:
    d = (raw or "").strip().lower()
    d = re.sub(r"^https?://", "", d)
    d = d.split("/")[0].split(":")[0].strip(".")
    if not d or not re.match(r"^[a-z0-9.-]+\.[a-z]{2,}$", d):
        raise ValueError("نام دامنه معتبر نیست (مثال: example.com)")
    return d


def _check_ssl_sync(domain: str, timeout: float = 6.0) -> dict[str, Any]:
    ctx = ssl.create_default_context()
    with socket.create_connection((domain, 443), timeout=timeout) as sock:
        with ctx.wrap_socket(sock, server_hostname=domain) as ssock:
            cert = ssock.getpeercert() or {}
            issuer = dict(x[0] for x in cert.get("issuer", ())) if cert.get("issuer") else {}
            not_after = cert.get("notAfter", "")
            days_left = None
            if not_after:
                exp = datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
                days_left = (exp - datetime.now(timezone.utc)).days
            return {
                "valid": True,
                "issuer": issuer.get("organizationName") or issuer.get("commonName") or "—",
                "expires": not_after,
                "days_left": days_left,
            }


def _resolve_dns_sync(domain: str) -> list[str]:
    infos = socket.getaddrinfo(domain, None)
    return sorted({info[4][0] for info in infos})[:8]


async def inspect_domain(raw_domain: str) -> dict[str, Any]:
    import aiohttp

    domain = normalize_domain(raw_domain)
    result: dict[str, Any] = {
        "domain": domain,
        "ips": [],
        "ssl": {"valid": False, "issuer": "—", "days_left": None},
        "http": {"status": 0, "server": "—", "title": ""},
        "wayback": {"available": False, "url": "", "timestamp": ""},
    }

    try:
        result["ips"] = await asyncio.to_thread(_resolve_dns_sync, domain)
    except Exception as exc:
        result["dns_error"] = str(exc)[:100]

    try:
        result["ssl"] = await asyncio.to_thread(_check_ssl_sync, domain)
    except Exception as exc:
        result["ssl"] = {"valid": False, "error": str(exc)[:100], "issuer": "—", "days_left": None}

    timeout = aiohttp.ClientTimeout(total=10)
    async with aiohttp.ClientSession(timeout=timeout) as sess:
        try:
            async with sess.get(f"https://{domain}", allow_redirects=True) as resp:
                html = await resp.text(errors="ignore")
                m = re.search(r"<title[^>]*>([^<]{1,120})</title>", html, re.I)
                result["http"] = {
                    "status": resp.status,
                    "server": resp.headers.get("Server", "—"),
                    "title": m.group(1).strip() if m else "",
                }
        except Exception as exc:
            result["http"] = {"status": 0, "server": "—", "error": str(exc)[:100]}

        try:
            async with sess.get(f"https://archive.org/wayback/available?url={domain}") as resp:
                if resp.status == 200:
                    data = await resp.json()
                    snap = (data.get("archived_snapshots") or {}).get("closest") or {}
                    if snap.get("available"):
                        result["wayback"] = {
                            "available": True,
                            "url": snap.get("url", ""),
                            "timestamp": snap.get("timestamp", ""),
                        }
        except Exception:
            pass

    return result
