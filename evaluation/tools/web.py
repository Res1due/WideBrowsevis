"""Trusted public HTTP, DeepSeek search and immutable resource downloads."""
from __future__ import annotations
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import http.client
import ipaddress
import json
import os
import socket
import ssl
import time
import urllib.parse
from .. import common, usage as accounting
from ..common import InfrastructureFailure


class HTTPFailure(OSError):
    def __init__(self, status, message):
        self.status_code = status
        super().__init__(f'HTTP {status}: {message}')


@lru_cache(maxsize=256)
def verified_public_dns(host):
    """Resolve through fixed public DoH bootstrap only for local Fake-IP DNS networks."""
    connection = http.client.HTTPSConnection('cloudflare-dns.com', timeout=10)
    sock = socket.create_connection(('1.1.1.1', 443), timeout=10)
    try:
        connection.sock = ssl.create_default_context().wrap_socket(sock, server_hostname='cloudflare-dns.com')
        connection.request('GET', '/dns-query?' + urllib.parse.urlencode({'name': host, 'type': 'A'}),
                           headers={'Accept': 'application/dns-json'})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError('Public DNS verification failed')
        data = json.loads(response.read(65536))
        addresses = [a['data'] for a in data.get('Answer', []) if a.get('type') == 1]
        if not addresses or any(not ipaddress.ip_address(a).is_global for a in addresses):
            raise ValueError('Public DNS did not verify a public destination')
        return addresses
    finally:
        connection.close()
        sock.close()


def public_target(url):
    p = urllib.parse.urlsplit(url)
    if p.scheme not in {'http', 'https'} or not p.hostname or p.username or p.password:
        raise ValueError('Only public HTTP(S) URLs without credentials are allowed')
    port = p.port or (443 if p.scheme == 'https' else 80)
    if port not in {80, 443}:
        raise ValueError('Download ports are restricted to 80 and 443')
    addresses = list(dict.fromkeys(a[4][0] for a in socket.getaddrinfo(p.hostname, port, type=socket.SOCK_STREAM)))
    fake_range = ipaddress.ip_network('198.18.0.0/15')
    if addresses and all(ipaddress.ip_address(a) in fake_range for a in addresses):
        try:
            ipaddress.ip_address(p.hostname)
        except ValueError:
            addresses = verified_public_dns(p.hostname)
    if not addresses or any(not ipaddress.ip_address(a).is_global for a in addresses):
        raise ValueError('Private, loopback, link-local and non-public addresses are forbidden')
    return p, port, addresses[0]


def public_request(url, *, payload=None, token=None, timeout=30, max_bytes=50 * 1024 * 1024):
    """Pin the validated IP for the connection, including each redirect (no DNS-rebind gap)."""
    for _ in range(6):
        p, port, address = public_target(url)
        connection = http.client.HTTPSConnection(p.hostname, port, timeout=timeout) if p.scheme == 'https' else http.client.HTTPConnection(p.hostname, port, timeout=timeout)
        sock = socket.create_connection((address, port), timeout=timeout)
        headers = {'User-Agent': 'WideBrowseVis-Agent/1.0', 'Accept-Encoding': 'identity'}
        body = None
        if payload is not None:
            body = json.dumps(payload, allow_nan=False).encode()
            headers['Content-Type'] = 'application/json'
        if token:
            headers['Authorization'] = 'Bearer ' + token
        try:
            connection.sock = ssl.create_default_context().wrap_socket(sock, server_hostname=p.hostname) if p.scheme == 'https' else sock
            connection.request('POST' if payload is not None else 'GET', urllib.parse.urlunsplit(('', '', p.path or '/', p.query, '')), body=body, headers=headers)
            response = connection.getresponse()
            if response.status in {301, 302, 303, 307, 308}:
                if token or payload is not None:
                    raise ValueError('Authenticated search redirects are not allowed')
                location = response.getheader('Location')
                if not location:
                    raise ValueError('Redirect without Location')
                url = urllib.parse.urljoin(url, location)
                continue
            if response.status != 200:
                raise HTTPFailure(response.status, response.read(1000).decode(errors='replace'))
            chunks, size = [], 0
            while chunk := response.read(65536):
                size += len(chunk)
                if size > max_bytes:
                    raise ValueError('Resource exceeds download size limit')
                chunks.append(chunk)
            return b''.join(chunks), response.getheader('Content-Type', ''), url
        finally:
            connection.close()
            sock.close()
    raise ValueError('Too many redirects')


def resource_kind(raw, content_type, url):
    if raw.startswith(b'%PDF'):
        return 'pdf'
    if raw.startswith(b'PK') and ('spreadsheet' in content_type or urllib.parse.urlsplit(url).path.lower().endswith('.xlsx')):
        return 'xlsx'
    if 'json' in content_type or raw.lstrip().startswith((b'{', b'[')):
        return 'json'
    if 'html' in content_type or raw.lstrip().lower().startswith((b'<!doctype html', b'<html')):
        return 'html'
    if 'csv' in content_type or urllib.parse.urlsplit(url).path.lower().endswith('.csv'):
        return 'csv'
    return 'txt'


def search(workspace, query):
    if not isinstance(query, str) or not query.strip() or not 1 <= len(query) <= 128:
        return {'ok': False, 'error': 'Search query must contain 1 to 128 characters and cannot be blank'}
    settings = workspace.config['agent']
    workspace.event('search_request', provider='deepseek', query=query)
    attempts = []
    max_retries = workspace.limits['search_max_retries']
    for attempt in range(max_retries + 1):
        try:
            with accounting.request('search', 'deepseek', 'text_search') as call:
                raw, _, _ = public_request(settings['search_url'],
                    payload={'query': query, 'count': 5, 'need_content': False},
                    token=os.environ[settings['search_api_key_env']],
                    timeout=workspace.remaining(workspace.limits['http_timeout_seconds']), max_bytes=2 * 1024 * 1024)
                response = common.strict_json(raw.decode())
                call['body'] = response
            common.save_json(workspace.root / f'search_{workspace.sequence:04d}.json', response)
            if not isinstance(response, dict):
                raise ValueError('DeepSeek search response must be an object')
            if response.get('error'):
                raise ValueError(str(response['error']))
            if not isinstance(response.get('results'), list):
                raise ValueError('DeepSeek search response must contain a results array')
            result = {'ok': True, 'provider': 'deepseek', 'results': [
                {'title': r.get('title'), 'url': r.get('url'),
                 'content': (r.get('summary') or r.get('snippet') or r.get('content') or '')[:800]}
                for r in response['results']], 'usage': response.get('usage')}
            workspace.event('search_result', provider='deepseek', result=result, attempts=attempts)
            return result
        except Exception as exc:
            status = getattr(exc, 'status_code', None)
            attempts.append({'attempt': attempt + 1, 'status': status, 'error': str(exc)})
            if status == 402 or common.is_billing_error(exc):
                workspace.event('search_error', attempts=attempts, retryable=False)
                raise InfrastructureFailure('DeepSeek search: Insufficient Balance or account quota exhausted: ' + str(exc)) from exc
            transient = status in {408, 429} or (isinstance(status, int) and status >= 500) or (
                isinstance(exc, OSError) and not isinstance(exc, HTTPFailure))
            workspace.event('search_error', attempts=attempts)
            if not transient or attempt == max_retries:
                raise InfrastructureFailure('DeepSeek search service failed: ' + str(exc)) from exc
            time.sleep(min(2 ** attempt, workspace.remaining()))


def fetch(workspace, urls):
    if not isinstance(urls, list) or not 1 <= len(urls) <= 10 or not all(isinstance(u, str) for u in urls):
        return {'ok': False, 'error': 'Pass one to ten URL strings'}
    results = []
    for url in urls:
        workspace.remaining()
        cached = next((s for s in workspace.manifest if s['url'] == url), None)
        if cached:
            results.append({'ok': True, **cached, 'cached': True})
            continue
        try:
            raw, content_type, final_url = public_request(url, timeout=workspace.remaining(workspace.limits['http_timeout_seconds']))
            kind = resource_kind(raw, content_type, final_url)
            resource_id = f'R{len(workspace.manifest) + 1:04d}'
            name = resource_id + '.' + kind
            path = workspace.resources / name
            path.write_bytes(raw)
            path.chmod(0o444)
            record = {'resource_id': resource_id, 'file': name, 'url': url, 'final_url': final_url,
                      'kind': kind, 'content_type': content_type, 'bytes': len(raw),
                      'sha256': hashlib.sha256(raw).hexdigest(), 'retrieved_at': datetime.now(timezone.utc).isoformat()}
            workspace.manifest.append(record)
            common.save_json(workspace.root / 'resources.json', workspace.manifest)
            result = {'ok': True, **record}
        except Exception as exc:
            result = {'ok': False, 'url': url, 'error': str(exc)}
        results.append(result)
        workspace.event('fetch', result=result)
    return {'ok': all(r['ok'] for r in results), 'results': results}


