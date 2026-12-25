# -*- coding: utf-8 -*-
"""
DOI details Plugin for Pelican
==============================

This plugin adds details for articles referenced by a DOI
"""
import json
import logging
import os
from time import sleep
from xml.etree import ElementTree

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from pelican import signals


logger = logging.getLogger(__name__)

http = requests.Session()
retries = Retry(total=5, backoff_factor=2, status_forcelist=[429, 500, 502, 503, 504])
http.mount("https://", HTTPAdapter(max_retries=retries))

# the fields of the crossref response we are interested in
DOI_FIELDS = (
    "DOI", "title", "container-title", "author", "volume", "article-number", "page",
    "published", "published-print", "published-online", "is-referenced-by-count",
)


class Cache:
    """Save the responses in the json file DOI_CACHE, which should be committed,
    such that a build does not depend on (rate limited) external services.

    Entries do not expire, set the environment variable DOI_REFRESH=1 to update
    all of them. If this fails, the old entry is used.
    """

    def __init__(self):
        self.path = None
        self.data = {}
        self.refreshed = set()

    def load(self, peli):
        self.path = peli.settings.get("DOI_CACHE")
        if self.path and os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as f:
                self.data = json.load(f)

    def get(self, key, fetch):
        refresh = os.environ.get("DOI_REFRESH") == "1" and key not in self.refreshed
        if key in self.data and not refresh:
            return self.data[key]

        try:
            self.data[key] = fetch()
        except Exception as e:
            if key not in self.data:
                raise RuntimeError("could not get the details of {}: {}".format(key, e)) from e
            logger.warning("could not refresh %s, use the cached entry: %s", key, e)
            return self.data[key]

        self.refreshed.add(key)
        self.save()
        return self.data[key]

    def save(self):
        if not self.path:
            return
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=1, sort_keys=True, ensure_ascii=False)
            f.write("\n")


cache = Cache()


def doi2json(doi):
    return cache.get("doi:" + doi, lambda: fetch_doi(doi))


def arxiv2json(arxiv):
    return cache.get("arxiv:" + arxiv, lambda: fetch_arxiv(arxiv))


def fetch_doi(doi):
    # -LH "Accept: application/vnd.citationstyles.csl+json" https://doi.org/10.1103/PhysRevE.96.062101
    url = 'https://doi.org/{}'.format(doi)

    r = http.get(url, headers={'Accept': 'application/vnd.citationstyles.csl+json'})
    r.raise_for_status()
    response = r.json()

    data = {key: response[key] for key in DOI_FIELDS if key in response}
    data["author"] = [{"given": a["given"], "family": a["family"]} for a in response["author"]]
    return data


def publication_year(data):
    # not every publication has every kind of date
    for key in ("published", "published-print", "published-online"):
        if key in data:
            return data[key]["date-parts"][0][0]
    raise KeyError("no publication date for doi {}".format(data.get("DOI")))


def fetch_arxiv(arxiv):
    # we should obey arxives rate limits: 4 requests per second
    # https://arxiv.org/help/api/tou
    sleep(0.25)

    # https://export.arxiv.org/api/query?id_list=1512.08554
    url = 'https://export.arxiv.org/api/query?id_list={}'.format(arxiv)

    r = http.get(url)
    r.raise_for_status()
    root = ElementTree.fromstring(r.content)

    for child in root:
        if "entry" in child.tag:
            entry = root.find(child.tag)

    for child in entry:
        if "title" in child.tag:
            title = entry.find(child.tag).text
        if "published" in child.tag:
            year = entry.find(child.tag).text.split("-")[0]
        if "author" in child.tag:
            authors_tag = child.tag
        if "primary_category" in child.tag:
            prime_cat = entry.find(child.tag).attrib["term"]

    authors = []
    for author in entry.findall(authors_tag):
        for child in author:
            authors.append(author.find(child.tag).text)

    authors = ", ".join(authors)

    long = "arxiv:{} [{}]".format(arxiv, prime_cat)

    data = {
        "title": title,
        "year": year,
        "authors": authors,
        "long": long,
    }

    return data


def details(generator):
    for article in generator.articles:
        try:
            doi = article.doi
        except AttributeError:
            continue

        data = doi2json(doi)

        article.doi_title = data["title"]
        article.doi_journal = data["container-title"]
        article.doi_year = publication_year(data)
        article.doi_authors = ", ".join(" ".join([author["given"], author["family"]]) for author in data["author"])
        article.doi_volume = data["volume"]
        try:
            article.doi_number = data["article-number"]
        except KeyError:
            article.doi_number = data["page"]
        article.doi_cites = data["is-referenced-by-count"]


def publication_list(peli):
    try:
        pubs = peli.settings["PUBLICATIONS"]
    except KeyError:
        return

    peli.settings["publication_details"] = []

    for pub in pubs:
        try:
            doi = pub["doi"]
        except KeyError:
            continue

        data = doi2json(doi)

        try:
            doi_number = data["article-number"]
        except KeyError:
            doi_number = data["page"]

        arxiv = pub.get("arxiv", None)
        if arxiv:
            arxiv_data = arxiv2json(arxiv)
            arxiv_long = arxiv_data["long"]
        else:
            arxiv_long = None

        pdf = pub.get("pdf", None)

        pub_info = {
            "doi": doi,
            "arxiv": arxiv,
            "comment": pub.get("comment", None),
            "related": pub.get("related", None),
            "supplementary": pub.get("supplementary", None),
            "bonus": pub.get("bonus", None),
            "alphabetical": pub.get("alphabetical", None),
            "arxiv_long": arxiv_long,
            "pdf": pdf,
            "title": data["title"],
            "journal": data["container-title"],
            "year": publication_year(data),
            "authors": ", ".join(" ".join([author["given"], author["family"]]) for author in data["author"]),
            "volume": data["volume"],
            "number": doi_number,
            "num_citations": data["is-referenced-by-count"],
        }

        peli.settings["publication_details"].append(pub_info)


def preprint_list(peli):
    try:
        pubs = peli.settings["PREPRINTS"]
    except KeyError:
        return

    peli.settings["preprint_details"] = []

    for pub in pubs:
        try:
            arxiv = pub["arxiv"]
        except KeyError:
            continue

        arxiv_data = arxiv2json(arxiv)
        arxiv_long = arxiv_data["long"]

        pdf = pub.get("pdf", None)

        pre_info = {
            "arxiv": arxiv,
            "arxiv_long": arxiv_long,
            "pdf": pdf,
            "title": arxiv_data["title"],
            "year": arxiv_data["year"],
            "authors": arxiv_data["authors"],
            "related": pub.get("related", None),
            "supplementary": pub.get("supplementary", None),
        }

        peli.settings["preprint_details"].append(pre_info)


def register():
    signals.initialized.connect(cache.load)
    signals.initialized.connect(publication_list)
    signals.initialized.connect(preprint_list)
    signals.article_generator_finalized.connect(details)
