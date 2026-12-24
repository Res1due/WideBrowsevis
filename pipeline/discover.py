"""Search the web for leads and public data catalogs for inspectable editions."""

import json
import logging
import os
import re
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from itertools import zip_longest
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from mine import DIMENSION_JUNK, dimensions, edition, entity_field, numeric_measures


class PublicRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if req.has_header("Authorization"):
            raise ValueError("Authenticated API redirected; check the endpoint in config.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def request_json(url, *, payload=None, key=None, timeout=25):
    headers = {"Accept": "application/json", "User-Agent": "WideBrowseVis-Pipeline"}
    if key:
        if urlsplit(url).scheme != "https":
            raise ValueError("An authenticated API requires HTTPS.")
        headers["Authorization"] = f"Bearer {key}"
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode()
    req = Request(url, data=data, headers=headers)
    for attempt in range(2):
        try:
            with build_opener(PublicRedirect).open(req, timeout=timeout) as response:
                return json.load(response)
        except (HTTPError, URLError, TimeoutError) as exc:
            if (data is not None or attempt or
                    isinstance(exc, HTTPError) and exc.code not in {408, 429, 500, 502, 503, 504}):
                raise
            time.sleep(1)


def chat(messages, llm, *, timeout=25):
    key = os.environ.get(llm["api_key_env"])
    if not key:
        raise ValueError(f"Set {llm['api_key_env']} to generate search topics or web drafts.")
    body = request_json(f"{llm['base_url'].rstrip('/')}/chat/completions", key=key, payload={
        "model": llm["model"], "messages": messages, "temperature": 0.2,
    }, timeout=timeout)
    try:
        return body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise ValueError("Unexpected LLM response: missing message content.") from None


def generate_topics(domains, languages, llm, last_year):
    """One bounded multilingual plan for the whole registry, before any search."""
    if (not isinstance(languages, list) or not languages or
            not all(isinstance(lang, str) and re.fullmatch("[a-z]{2,3}", lang) for lang in languages)
            or len(set(languages)) != len(languages)):
        raise ValueError("web_search.languages must contain distinct lowercase language codes")
    prompt = (
        "Return only a JSON object keyed by the exact supplied domain names. Each value is "
        "an object keyed by every requested language code, with one concise native-language "
        "search query string per code. Choose DIFFERENT concrete subjects and local institutions "
        "across languages, not translations. Target China for zh and diverse countries elsewhere. "
        "Seek primary public archives with comparable annual or monthly tables across many entities, "
        "stable historical statistics, official reports or structured downloads. Prefer non-US sources. "
        "No URLs, commentary, search operators or invented figures. Keep each query under 100 characters. "
        f"Prioritize authoritative historical datasets with observations through {last_year}. "
        f"Do not propose observations, events, or membership criteria after December 31, {last_year}. "
        "Later publications reporting eligible historical data are allowed. Keep continuously updated "
        "databases with long historical records discoverable; do not exclude a source from its title "
        "or latest update date alone."
    )
    content = chat([{"role": "system", "content": prompt},
                    {"role": "user", "content": json.dumps({"domains": domains, "languages": languages},
                                                          ensure_ascii=False)}], llm, timeout=120)
    if not isinstance(content, str):
        raise ValueError("Missing topic plan")
    plan = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", content.strip(), flags=re.I))
    if not isinstance(plan, dict):
        raise ValueError("Expected a topic plan keyed by domain")
    output = {}
    for domain in domains:
        group = plan.get(domain)
        output[domain] = {}
        for lang in languages:
            value = group.get(lang) if isinstance(group, dict) else None
            query = " ".join(value.split()) if isinstance(value, str) else ""
            if not 2 <= len(query) <= 128 or "://" in query or query.casefold() in {
                    q.casefold() for q in output[domain].values()}:
                raise ValueError(f"Missing, duplicate or invalid search query for {domain} ({lang})")
            output[domain][lang] = query
    return output


def words(text):
    # Catalog field names and URL paths often use underscores between words.
    return set(re.findall(r"[^\W_]+", text.casefold()))


def mentions_domain(text, domain):
    tokens = words(text)
    for word in words(domain) - {"and", "of", "the"}:
        if word in tokens or (word.endswith("s") and word[:-1] in tokens):
            return True
    return False


def contains_topic(text, topic):
    return re.search(rf"\b{re.escape(topic.casefold())}\b", text.casefold().replace("_", " ")) is not None


def search_web(domain, topic, config, *, direct=False):
    query = topic if direct else " ".join(dict.fromkeys((domain, topic, "official statistics datasets archives")))[:128]
    key = os.environ.get(config["api_key_env"])
    if not key:
        raise ValueError(f"Set {config['api_key_env']} or disable web_search in config/settings.json.")
    body = request_json(config["url"], key=key, payload={
        "query": query, "count": config["results_per_topic"], "need_content": False,
    })
    if not isinstance(body.get("results"), list) or body.get("error"):
        raise ValueError("DeepSeek Search did not return a results list.")
    terms = {t for t in words(topic) if len(t) > 2} - {"the", "and", "for"}
    links = []
    for hit in body["results"]:
        context = " ".join(str(hit.get(k) or "") for k in ("url", "title", "summary", "snippet")).casefold()
        if direct or (terms <= words(context) and mentions_domain(context, domain)):
            links.append((hit.get("url"), hit.get("title")))
    return links


def catalog_hits(term, config):
    url = config["url"] + "?" + urlencode({"q": term, "only": "datasets", "limit": config["results_per_query"]})
    hits = []
    for hit in request_json(url)["results"]:
        item, host = hit["resource"], hit["metadata"]["domain"]
        if (item.get("type") == "dataset" and item.get("provenance") == "official"
                and re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}", host)
                and urlsplit(hit.get("permalink") or "").hostname == host
                and re.fullmatch(r"[a-z0-9]{4}-[a-z0-9]{4}", item["id"])):
            hits.append(hit)
    return hits


def related_topics(seed, hits):
    """Rank publisher tags supported by dataset titles, using independent portals first."""
    noise = set(("annual monthly daily historical deprecated data dataset statistics report reports "
                 "city state county government administration agency open public map maps years").split())
    labels = {"guide", "department", "administration", "office", "registry", "zip", "code"}
    excluded = noise | set(re.findall(r"\w+", seed.casefold()))
    titles = [h["resource"]["name"].casefold() for h in hits]
    hosts, occurrences = defaultdict(set), defaultdict(int)
    for hit in hits:
        tags = hit.get("classification", {}).get("domain_tags", [])
        for tag in dict.fromkeys(t.strip().casefold() for t in tags if isinstance(t, str)):
            if (not 4 <= len(tag) <= 48 or len(tag.split()) > 5 or not tag.replace(" ", "").isalpha()
                    or labels.intersection(tag.split()) or not set(tag.split()) - excluded
                    or not contains_topic(hit["resource"]["name"], tag)):
                continue
            hosts[tag].add(hit["metadata"]["domain"])
            occurrences[tag] += 1
    return sorted(hosts, key=lambda t: (not mentions_domain(t, seed), " " not in t, -len(hosts[t]), -sum(contains_topic(title, t) for title in titles),
                                         -occurrences[t], t))


def add_site(sites, url, title):
    parts = urlsplit(url or "")
    host = (parts.hostname or "").removeprefix("www.")
    title = " ".join((title or "").split())
    if (parts.scheme not in {"https", "http"} or not host or parts.username or parts.password or
            not any(c.isalpha() for c in title) or title.casefold() in {"search results", "页面历史记录"} or
            re.search(r"diffpagesbyversion|[?&](?:diff|oldid)=", url, re.I) or
            re.search(r"(?:^|\.)(?:duckduckgo|bing|google|yahoo)\.[a-z.]+$", host)):
        return
    sites.setdefault(host, {"url": urlunsplit(parts._replace(fragment="")),
                            "title": title[:120]})


def source_record(hit):
    item, host = hit["resource"], hit["metadata"]["domain"]
    code = item["id"]
    names, labels, types = (item.get(k) or [] for k in ("columns_field_name", "columns_name", "columns_datatype"))
    if not len(names) == len(labels) == len(types):
        raise ValueError(f"Misaligned catalog columns for {host}/{code}")
    columns, dimensions, temporal = {}, {}, {}
    for n, l, t in zip(names, labels, types):
        if not n or n.startswith(":"):
            continue
        if t == "Number":
            columns[n] = {"type": t, "label": l}
        elif t in {"Calendar date", "Timestamp", "Date & Time", "Date"}:
            temporal[n] = l
        elif t == "Text" and not set(re.findall(r"[a-z0-9]+", n.casefold())) & DIMENSION_JUNK:
            dimensions[n] = {"type": t, "label": l}
    return {"id": f"{host}/{code}", "portal": host, "title": item["name"], "data_url": f"https://{host}/resource/{code}.json",
            "columns": columns, "dimensions": dimensions, "temporal_fields": temporal, "domains": []}


def probe(source):
    # One row proves that the data endpoint responds. Do not retain its values.
    url = source["data_url"] + "?" + urlencode({"$limit": 1})
    try:
        rows = request_json(url)
        if not isinstance(rows, list) or (rows and not isinstance(rows[0], dict)):
            raise ValueError("Expected an array of data records")
        return {"url": url, "status": "readable" if rows and rows[0] else "empty"}
    except (OSError, ValueError) as error:
        return {"url": url, "status": "unavailable", "reason": str(error)}


def discover(domains, settings):
    entries = []
    for item in domains if isinstance(domains, list) else []:
        if isinstance(item, str) and item.strip():
            entries.append({"name": item.strip(), "measures": None})
        elif isinstance(item, dict) and item.get("name"):
            entries.append({"name": item["name"].strip(), "measures": item.get("measures")})
    if not entries:
        raise ValueError("domains.json must contain a non-empty list of names or {name, measures} objects.")
    catalog, search = settings["catalog"], settings["web_search"]
    websites, sources, pages = {}, {}, {}
    catalog_errors, web_errors = [], []

    plan = {}
    if search["enabled"] and search.get("languages") is not None:
        names = [entry["name"] for entry in entries]
        logging.getLogger(__name__).info("Planning multilingual queries for %d domains", len(names))
        try:
            plan = generate_topics(names, search["languages"], settings["llm"], settings["mining"]["last_year"])
        except (OSError, ValueError) as exc:
            if not catalog.get("enabled", True):
                raise
            logging.getLogger(__name__).warning("Topic generation failed: %s", exc)
            web_errors.append({"stage": "topic_generation", "error": str(exc)})

    def hits(term):
        if term not in pages:
            try:
                pages[term] = catalog_hits(term, catalog)
            except (OSError, ValueError) as exc:
                catalog_errors.append({"term": term, "error": str(exc)})
                pages[term] = []
        return pages[term]

    for entry in entries:
        domain = entry["name"]
        logging.getLogger(__name__).info("Discovering sources for %s", domain)
        # Independent queries can be in any language. Keep hits as leads, never as probed datasets.
        websites[domain] = {}
        if search["enabled"]:
            for query in plan.get(domain, {}).values():
                sites = {}
                try:
                    for url, title in search_web(domain, query, search, direct=True):
                        add_site(sites, url, title)
                        if len(sites) >= catalog.get("sites_per_subtopic", 5):
                            break
                except (OSError, ValueError) as exc:
                    web_errors.append({"domain": domain, "topic": query, "error": str(exc)})
                websites[domain][query] = list(sites.values())
        if not catalog.get("enabled", True):
            continue
        seeds = [s.strip() for s in re.split(r"\s*&\s*|\s+and\s+|[/、]", domain, flags=re.I) if s.strip()] or [domain]
        rankings = [[(t, seed) for t in related_topics(seed, hits(seed))] for seed in seeds]
        topics = {}
        for group in zip_longest(*rankings):
            for pair in group:
                if pair and not any(set(pair[0].split()) <= set(t.split()) or set(t.split()) <= set(pair[0].split())
                                    for t in topics):
                    topics[pair[0]] = pair[1]
            if len(topics) >= catalog["subtopics_per_domain"]:
                break
        for topic, seed in list(topics.items())[:catalog["subtopics_per_domain"]] or [(domain, domain)]:
            term = topic if contains_topic(topic, seed) else f"{seed} {topic}"
            found = []
            for h in hits(term) + hits(f"{topic} {settings['mining']['last_year']}") + hits(seed):
                tags = h.get("classification", {}).get("domain_tags", [])
                labels = [h["resource"]["name"], *tags, *(h["resource"].get("columns_name") or [])]
                context = " ".join(str(v or "") for v in [*labels, h["resource"].get("description"),
                                   h.get("classification", {}).get("domain_category")])
                if mentions_domain(context, seed) and (topic == domain or
                       any(contains_topic(label, topic) for label in labels if label)):
                    found.append(h)
            # Expand independent annual families across portals within the existing discovery budget.
            families = defaultdict(dict)
            for hit in found:
                parsed = edition(hit["resource"]["name"])
                if not parsed:
                    continue
                record = source_record(hit)
                if (numeric_measures(record, entry["measures"]) or
                        (dimensions(record) and entity_field([(parsed[1], record)])[0])):
                    host = hit["metadata"]["domain"]
                    families[host][parsed[0]] = None
            selections = zip_longest(*(list(group) for group in families.values()))
            budget = catalog.get("portals_per_subtopic", 2)
            for batch in selections:
                for host, family in zip(families, batch):
                    if family and budget:
                        found.extend(h for h in hits(family) if h["metadata"]["domain"] == host
                                     and (parsed := edition(h["resource"]["name"])) and parsed[0] == family)
                        budget -= 1
                if not budget:
                    break
            portals = defaultdict(list)
            for hit in found:
                portals[hit["metadata"]["domain"]].append(hit)
            # Keep a short list, preferring portals with discoverable annual series.
            def dated_count(host):
                return len({h["resource"]["id"] for h in portals[host] if edition(h["resource"]["name"])})
            sites = {}
            for lead in websites[domain].get(topic, []):
                add_site(sites, lead["url"], lead["title"])
            for host in sorted(portals, key=dated_count, reverse=True)[:catalog.get("portals_per_subtopic", 2)]:
                first = portals[host][0]
                add_site(sites, first["permalink"], first["resource"]["name"])
                for hit in portals[host]:
                    sid = f"{host}/{hit['resource']['id']}"
                    if sid not in sources:
                        sources[sid] = source_record(hit)
                    if domain not in sources[sid]["domains"]:
                        sources[sid]["domains"].append(domain)
            if search["enabled"]:
                try:
                    leads = search_web(domain, topic, search)
                except (OSError, ValueError) as exc:
                    web_errors.append({"domain": domain, "topic": topic, "error": str(exc)})
                    leads = []
                for url, title in leads:
                    add_site(sites, url, title)
                    if len(sites) >= catalog.get("sites_per_subtopic", 5):
                        break
            websites[domain][topic] = list(sites.values())

    ordered = [sources[k] for k in sorted(sources)]
    logging.getLogger(__name__).info("Checking readability of %d annual resources", len(ordered))
    with ThreadPoolExecutor(max_workers=5) as pool:
        for source, result in zip(ordered, pool.map(probe, ordered)):
            source["probe"] = result
    measures = {e["name"]: e["measures"] for e in entries}
    domains = {name: ({"preferred_measures": measures[name]} if measures[name] else {}) for name in websites}
    index, metadata = {"websites": websites}, {"domains": domains, "sources": ordered}
    if plan:
        index["web_queries"] = plan
        index["topic_model"] = settings["llm"]["model"]
    if catalog_errors:
        index["catalog_errors"] = metadata["catalog_errors"] = catalog_errors
    if web_errors:
        index["web_errors"] = metadata["web_errors"] = web_errors
    return index, metadata
