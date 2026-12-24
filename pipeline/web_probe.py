"""Bounded public document previews for source-linked web proposals."""
import csv
import ipaddress
import io
import os
import logging
import re
import socket
import subprocess
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urldefrag
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree as ET

LIMIT = 6 * 1024 * 1024
FILE = re.compile(r"\.(csv|xlsx?|pdf)(?:[?#]|$)", re.I)


def public(url):
    parts = urlsplit(url)
    if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.username is not None
            or parts.port not in (None, 80, 443)):
        raise ValueError("Unsupported address")
    for address in socket.getaddrinfo(parts.hostname, None):
        ip = ipaddress.ip_address(address[4][0])
        # Opt-in for desktop proxies that map public DNS to benchmark addresses.
        if (os.getenv('WBV_FAKE_DNS') == '1' and ip in ipaddress.ip_network('198.18.0.0/15')
                and re.search('[a-z]', parts.hostname)):
            continue
        if not ip.is_global:
            raise ValueError("Nonpublic address")
    return url


class Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, public(newurl))


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.text, self.rows, self.links = [], [], []
        self.skip = False
        self.row = None

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style', 'noscript'):
            self.skip = True
        if tag == 'tr':
            self.row = []
        if tag == 'a':
            href = dict(attrs).get('href') or ''
            if FILE.search(href):
                self.links.append(href)

    def handle_endtag(self, tag):
        if tag in ('script', 'style', 'noscript'):
            self.skip = False
        if tag == 'tr' and self.row:
            self.rows.append(' '.join(self.row))
            self.row = None

    def handle_data(self, data):
        if not self.skip and data.strip():
            self.text.append(data.strip())
            if self.row is not None:
                self.row.append(data.strip())


def spreadsheet(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names = ['xl/sharedStrings.xml', 'xl/worksheets/sheet1.xml']
        if sum(z.getinfo(n).file_size for n in names if n in z.namelist()) > 16000000:
            raise ValueError("Worksheet too large")
        strings = []
        if names[0] in z.namelist():
            strings = [''.join(el.itertext()) for el in ET.fromstring(z.read(names[0]))]
        rows = ET.fromstring(z.read(names[1])).findall('.//{*}row')
        return [' '.join(strings[int(c.findtext('{*}v'))] if c.get('t') == 's' else ''.join(c.itertext())
                         for c in r) for r in rows[:10]], len(rows)


def extract(raw, url, charset=None):
    links, count = [], None
    if raw.startswith(b'%PDF'):
        kind = 'pdf'
        text = subprocess.run(['pdftotext', '-layout', '-l', '3', '-', '-'], input=raw,
                              capture_output=True, timeout=10, check=True).stdout.decode('utf8', 'replace')
    elif raw.startswith(b'PK'):
        kind = 'xlsx'
        rows, count = spreadsheet(raw)
        text = ' | '.join(rows)
    elif raw.startswith(b'\xd0\xcf'):
        raise ValueError('Legacy XLS binary')
    else:
        try:
            text = raw.decode(charset or 'utf-8-sig')
        except (LookupError, UnicodeError):
            text = raw.decode('gb18030', 'replace')
        if re.search(r'<(?:html|table|body|!doctype)\b', text, re.I):
            kind = 'html'
            page = Page()
            page.feed(text)
            text = ' '.join(page.text)
            if re.search(r'just a moment|captcha|access denied|verify you are human|安全验证|访问受限', text[:240], re.I):
                raise ValueError('Access challenge')
            if page.rows:
                count = len(page.rows)
                text = text[:250] + ' | ' + ' | '.join(page.rows[:8]) + ' ' + text
            links = list(dict.fromkeys(urldefrag(urljoin(url, h))[0] for h in page.links))
        elif urlsplit(url).path.lower().endswith('.csv'):
            kind = 'csv'
            count = sum(1 for row in csv.reader(io.StringIO(text)) if row)
        else:
            raise ValueError('Unsupported content')
    text = ' '.join(text.split())
    if len(text) < 40:
        raise ValueError('No usable text')
    return dict(format=kind, excerpt=text[:1250], observed_rows=count, links=links[:40])


def inspect(url):
    stamp = datetime.now(timezone.utc).isoformat()
    try:
        req = Request(public(url), headers={'User-Agent': 'WideBrowseVis-Pipeline'})
        with build_opener(Redirect).open(req, timeout=12) as response:
            if int(response.headers.get('Content-Length') or 0) > LIMIT:
                raise ValueError('Above preview limit')
            deadline = time.monotonic() + 20
            raw = bytearray()
            while len(raw) <= LIMIT:
                if time.monotonic() > deadline:
                    raise TimeoutError("Preview download deadline exceeded")
                chunk = response.read1(min(65536, LIMIT+1-len(raw)))
                if not chunk:
                    break
                raw.extend(chunk)
            if len(raw) > LIMIT:
                raise ValueError('Above preview limit')
            result = extract(bytes(raw), response.url, response.headers.get_content_charset())
            return dict(status='preview', retrieved_at=stamp, final_url=response.url, **result)
    except Exception as exc:
        return dict(status='unavailable', retrieved_at=stamp, error=str(exc)[:140])


def inspect_sites(websites):
    urls = sorted({s['url'] for groups in websites.values() for group in groups.values() for s in group})
    with ThreadPoolExecutor(max_workers=8) as pool:
        logging.info('Reading %d distinct web leads', len(urls))
        docs = dict(zip(urls, pool.map(inspect, urls)))
        attachments = set()
        for url in urls:
            links = docs[url].pop('links', [])
            links.sort(key=lambda u: (not re.search(r'20(?:2[0-4]|1\d)', u), not re.search(r'\.(xlsx|csv)', u, re.I)))
            docs[url]['attachments'] = links[:2]
            attachments.update(links[:2])
        extra = sorted(attachments - set(urls))
        logging.info('Checking %d linked files', len(extra))
        for url, doc in zip(extra, pool.map(inspect, extra)):
            doc.pop('links', None)
            docs[url] = doc
    return docs
