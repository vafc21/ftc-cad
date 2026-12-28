"""Lets an HTMLParser read a web page that someone else made (a shop's, BenchCAD's), however it is made."""
from __future__ import annotations

from html.parser import HTMLParser

SLICE = 2**17     # characters given to the parser at once
LONGEST = 2**19   # characters of one tag or comment; a real page has none near that


def read_html(reader: HTMLParser, page: str) -> None:
    """The parser takes one tag apart in one go. A tag can be as long as the page, and then that holds Python's lock for
    seconds, also when it runs in a thread, and takes 150 times the tag's size in memory. So the reading ends in front of
    a tag longer than LONGEST, and what came before it counts, as of a page that was cut off."""
    for at in range(0, len(page), SLICE):
        reader.feed(page[at:at + SLICE])
        if len(reader.rawdata) > LONGEST and reader.cdata_elem is None:   # what it keeps is not a script's text
            reader.rawdata = ""
            break
    reader.close()
