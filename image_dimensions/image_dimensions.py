import os
import re
from subprocess import TimeoutExpired, check_output, CalledProcessError
import logging
from functools import lru_cache
from urllib.parse import unquote, urlparse


from bs4 import BeautifulSoup
from pelican import signals


logger = logging.getLogger(__name__)


# attribute values may contain a ">"
IMG_TAG = re.compile(r"""<img\b(?:"[^"]*"|'[^']*'|[^'">])*>""", re.IGNORECASE)


def start_postprocess(path, context):
    with open(path, 'r+', encoding='utf-8') as f:
        res = add_dimensions(f.read(), context)
        f.seek(0)
        f.truncate()
        f.write(res)


def add_dimensions(html, settings):
    # only touch the img tags: parsing and serializing the whole document with
    # BeautifulSoup leads to invalid closing tags like </meta> or </link>
    seen = set()

    def replace(match):
        tag = add_dimensions_to_tag(match.group(0), settings)
        # the first image is probably visible immediately
        if seen and "loading=" not in tag:
            tag = tag.replace("<img", '<img loading="lazy"', 1)
        seen.add(tag)
        return tag

    return IMG_TAG.sub(replace, html)


def local_path(image_source, settings):
    """Path of the image in the content directory, None for external images"""
    url = urlparse(image_source)
    if url.scheme == "data" or not url.path:
        return None
    if url.netloc and url.netloc != urlparse(settings['SITEURL']).netloc:
        return None

    # resolve relative paths, but do not leave the content directory
    path = os.path.normpath("/" + unquote(url.path)).lstrip("/")
    return os.path.join(settings['PATH'], path)


def add_dimensions_to_tag(tag, settings):
    img = BeautifulSoup(tag, "html.parser").img
    # do not overwrite explicitly set dimensions
    if img is None or not img.get("src") or img.get("width") or img.get("height"):
        return tag

    image_local = local_path(img["src"], settings)
    if image_local is None:
        return tag

    # the information of the original image is saved under the thumbnail
    try:
        img["width"], img["height"] = get_image_size(image_local)
    except (CalledProcessError, TimeoutExpired):
        # this seems to happen for svg sometimes?
        logger.warning(f"could not determine geometry of {img['src']}")
        return tag

    return str(img)


@lru_cache(100000)
def get_image_size(image_file):
    # if we wait more than 5 seconds, there is something wrong
    out = check_output(["identify", "-format", "%[fx:w]x%[fx:h] ", image_file], timeout=5).decode("utf-8").strip()
    # gifs will generate one size per frame, the largest frame should be the total size
    w, h = 0, 0
    for o in out.split():
        w_new, h_new = o.split("x")
        w, h = max(w, int(w_new)), max(h, int(h_new))

    logger.debug(f"{image_file}: {w}x{h}")

    return w, h


def register():
    signals.content_written.connect(start_postprocess)
