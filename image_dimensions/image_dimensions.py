import os
from subprocess import TimeoutExpired, check_output, CalledProcessError
import logging
from functools import lru_cache


from bs4 import BeautifulSoup
from pelican import signals


logger = logging.getLogger(__name__)


def start_postprocess(path, context):
    with open(path, 'r+') as f:
        res = add_dimensions(f, context)
        f.seek(0)
        f.truncate()
        f.write(res)


def add_dimensions(f, settings):
    soup = BeautifulSoup(f, "html.parser")

    for img in soup.find_all("img"):
        image_source = img["src"]
        url_path, filename = os.path.split(image_source)

        url_path = url_path.lstrip(settings['SITEURL']).lstrip("/")
        image_local = os.path.join(settings['PATH'], url_path, filename)

        # the information of the original image is saved under the thumbnail
        try:
            img_width, img_height = get_image_size(image_local)
            img["width"] = img_width
            img["height"] = img_height
        except (CalledProcessError, TimeoutExpired):
            # this seems to happen for svg sometimes?
            logger.warning(f"could not determine geometry of {filename}")
            pass

    return str(soup)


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


if __name__ == '__main__':
    start_postprocess("test.html", {"filenames": []})
