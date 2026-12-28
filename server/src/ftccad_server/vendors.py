"""The two vendors of the part library, goBILDA and REV: their lists of products, their product pages, the usual
address of a STEP file, and what someone may type to name a part. Pure: no network, no files.

What a shop sends can be anything, and up to 10 MB of it. So what is kept of it has limits, and nothing here takes more
than linear time: no text grows piece by piece without an end, and no row, link or address is gone through again for
each other one (test_vendors.py: "large and awkward input").

Both shops run on the same software. Their robots.txt (read 2026-12-13) allows product pages and the sitemap and forbids
/search.php, /viewfile.php and the account and cart pages; `allowed` is the one rule every request goes through."""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import unquote, urljoin, urlsplit

from .pages import read_html
from .people import clean_label

MAX_PART_NAME = 200
MAX_ASKED = 500      # characters someone may send as a part number or link
MAX_ADDRESS = 2000   # characters of an address; a longer one is never asked for
MAX_SLUG = 250       # of its end, which names the part: the app may send a key of 300 back (app.PartAsked)
MAX_TEXT = 1000      # characters of a name, a number or a cell that are looked at, before they are tidied
MAX_LINKS = 200      # STEP files of a page, and cells of a table row; the rest is passed over


@dataclass(frozen=True)
class Vendor:
    id: str
    label: str
    home: str                # https, with www: the one form every address is kept in
    hosts: frozenset[str]
    step_folder: str
    step_ending: str
    numbers: re.Pattern      # a part number as typed: with, without or with other dashes


GOBILDA = Vendor("gobilda", "goBILDA", "https://www.gobilda.com", frozenset({"www.gobilda.com", "gobilda.com"}),
                 "/content/step_files/", ".zip", re.compile(r"(\d{4})[- ]?(\d{4})[- ]?(\d{4})"))
REV = Vendor("rev", "REV", "https://www.revrobotics.com", frozenset({"www.revrobotics.com", "revrobotics.com"}),
             "/content/cad/", ".STEP", re.compile(r"(?:REV[- ]?)?(\d{2})[- ]?(\d{4})(?:[- ]?(PK\d{1,3}|RFB))?", re.I))
VENDORS = {vendor.id: vendor for vendor in (GOBILDA, REV)}


@dataclass(frozen=True)
class Listed:
    """A product page named in a vendor's sitemap."""
    key: str
    url: str
    name: str        # as good as its address tells
    sku: str | None


@dataclass(frozen=True)
class Step:
    """A STEP file a page offers."""
    url: str
    sku: str | None
    name: str


@dataclass(frozen=True)
class Page:
    name: str | None = None   # None: not a product's page
    sku: str | None = None
    steps: list[Step] = field(default_factory=list)


@dataclass(frozen=True)
class Asked:
    """What someone typed: a part number, or the end of a product page's address."""
    vendor: Vendor
    sku: str | None = None
    slug: str | None = None


# ---- addresses ----

_FORBIDDEN = {"account", "admin", "api", "cart", "checkout", "graphql", "login", "wishlist"}
_SLUG = re.compile(r"[A-Za-z0-9._~+-]+(?:/[A-Za-z0-9._~+-]+){0,2}")


def allowed(vendor: Vendor, url: str) -> bool:
    """Whether the server may ask for this address: https, the vendor's own host, and nothing its robots.txt forbids."""
    if len(url) > MAX_ADDRESS:
        return False
    try:
        at = urlsplit(url)
        port = at.port
    except ValueError:
        return False
    if at.scheme != "https" or at.hostname not in vendor.hosts or port not in (None, 443) or "@" in at.netloc:
        return False
    path = unquote(at.path).casefold()
    if "//" in path or ".." in path or "\\" in path or not path.isprintable():
        return False
    if ".php" in path:
        return path == "/xmlsitemap.php"
    return path.split("/")[1:2] != [] and path.split("/")[1] not in _FORBIDDEN


def _slug(vendor: Vendor, url: str) -> str | None:
    """The end of a product page's address, which names the part; None for any other address."""
    if not allowed(vendor, url):
        return None
    slug = urlsplit(url).path.strip("/")
    if len(slug) > MAX_SLUG or _SLUG.fullmatch(slug) is None or ".php" in slug or slug.startswith("content/"):
        return None
    return slug


def key_of(vendor: Vendor, slug: str) -> str:
    return f"{vendor.id}:{slug}"


def page_address(vendor: Vendor, slug: str) -> str:
    return f"{vendor.home}/{slug}/"


# ---- the sitemaps ----

_LOC = re.compile(r"<loc>\s{0,100}([^<\s]{1,%d})\s{0,100}</loc>" % MAX_ADDRESS)


def read_sitemap(xml: bytes) -> list[str]:
    """Every address in a sitemap, or in the index of sitemaps."""
    return [html.unescape(url) for url in _LOC.findall(xml.decode("utf-8", "replace"))]


def listed(vendor: Vendor, url: str) -> Listed | None:
    """The part at an address of the product list; None if it is no part's page."""
    slug = _slug(vendor, url)
    if slug is None or (vendor is GOBILDA and slug.startswith("rd-")):   # "This page has moved", to a category
        return None
    number = _number(vendor, slug.removesuffix("-on-servocity"))   # goBILDA's few parts that ServoCity sells
    return Listed(key_of(vendor, slug), url, number or _name_from(slug), number)


# ---- names ----

_WORDS = {word.lower(): word for word in (
    "goBILDA goTUBE goRAIL goPAD ServoBlock ID OD RPM REX HTD GT2 JST XH PH VH XT30 XT60 XT90 TJC8 MH FH MC FC MOD LED "
    "USB USB-C RC BEC HD FTC FRC PWM PCB TPU x to for with of and in").split()}
_RATIO = re.compile(r"\b(\d+)-(?:(\d)-)?1-ratio\b")
_MM = re.compile(r"(\d)mm\b")


def tidy(name: str) -> str:
    """A name as it is shown: one line, "288 mm" and not "288mm"."""
    return _MM.sub(r"\1 mm", clean_label(name))[:MAX_PART_NAME].strip()


def _name_from(slug: str) -> str:
    """The best name an address gives: addresses lose brackets, points and capitals."""
    text = _RATIO.sub(lambda m: f"{m[1]}{'.' + m[2] if m[2] else ''}:1-ratio", slug)
    text = re.sub(r"\b3-3-5v\b", "3.3-5V", text).replace("3.3-5V", "3.3\N{NON-BREAKING HYPHEN}5V")
    text = re.sub(r"\b0-(\d+)", r"0.\1", text)
    text = re.sub(r"(?<![\d.])(\d{1,2})-(\d)mm\b", r"\1.\2mm", text)
    text = re.sub(r"\b([ul])-(channel|beam)", r"\1" + "\N{NON-BREAKING HYPHEN}" + r"\2", text)
    return tidy(" ".join(map(_word, text.split("-"))).replace("\N{NON-BREAKING HYPHEN}", "-"))


def _word(word: str) -> str:
    known = _WORDS.get(word.lower())
    if known is not None:
        return known if word.islower() else word
    if "\N{NON-BREAKING HYPHEN}" in word:   # u-channel
        return "-".join(part[:1].upper() + part[1:] for part in word.split("\N{NON-BREAKING HYPHEN}"))
    return word if word[:1].isdigit() else word[:1].upper() + word[1:]


# ---- part numbers ----

def _number(vendor: Vendor, text: str) -> str | None:
    """The part number `text` is, written the vendor's way."""
    match = vendor.numbers.fullmatch(text)
    if match is None:
        return None
    parts = [part.upper() for part in match.groups() if part]
    return "-".join(parts if vendor is GOBILDA else ["REV", *parts])


def step_addresses(vendor: Vendor, sku: str) -> list[str]:
    """Where the vendor usually keeps this part's STEP file, best first. A pack of 4 is the part itself."""
    if _number(vendor, sku) is None:
        return []
    names = dict.fromkeys([sku, re.sub(r"-(PK\d+|RFB)$", "", sku)])
    return [f"{vendor.home}{vendor.step_folder}{name}{vendor.step_ending}" for name in names]


def read_asked(text: str) -> Asked | None:
    """The part someone means with a part number or a link; None if it is neither vendor's."""
    if len(text) > MAX_ASKED:
        return None
    text = re.sub("[\u2010-\u2015\u2212]", "-", clean_label(text))   # dashes as a web page or a phone writes them
    for vendor in VENDORS.values():
        if (sku := _number(vendor, text)) is not None:
            return Asked(vendor, sku=sku)
    link = re.sub(r"^http://", "https://", text, flags=re.I)
    if "://" not in link:
        link = f"https://{link}"
    for vendor in VENDORS.values():
        if not allowed(vendor, link):
            continue
        name = unquote(urlsplit(link).path.rpartition("/")[2])
        if urlsplit(link).path.startswith(vendor.step_folder) and "." in name:   # a link to the file itself
            sku = _number(vendor, name.rpartition(".")[0])
            return Asked(vendor, sku=sku) if sku else None
        slug = _slug(vendor, link)
        return Asked(vendor, slug=slug) if slug else None
    return None


# ---- product pages ----

def read_page(vendor: Vendor, body: bytes) -> Page:
    """What a product page says of its own part or parts. Related products' files are only in the page's scripts, and
    their numbers on cards, so neither is taken for this part's."""
    reader = _Reader(vendor)
    try:
        read_html(reader, body.decode("utf-8", "replace"))
    except AssertionError:   # html.parser's word for a broken declaration: what came before it counts
        pass
    name = tidy(reader.title) or None
    sku = _number(vendor, clean_label(reader.sku)) or clean_label(reader.sku)[:40] or None
    found = dict(reader.steps)   # each address once
    steps = []
    for url, (title, number) in found.items():
        number = number or (sku if len(found) == 1 else None)
        fallback = name if len(found) == 1 else f"{name} ({number or url.rpartition('/')[2]})"
        steps.append(Step(url, number, tidy(title) or fallback or ""))
    return Page(name, sku, steps) if name else Page()


def _more(text: str, data: str) -> str:
    """`text` with the next piece of it, up to about MAX_TEXT characters. Space before it doesn't count."""
    return text + (data if text else data.lstrip())[:MAX_TEXT] if len(text) < MAX_TEXT else text


class _Reader(HTMLParser):
    def __init__(self, vendor: Vendor):
        super().__init__(convert_charrefs=True)
        self.vendor = vendor
        self.title = self.sku = ""
        self.steps: dict[str, tuple[str, str | None]] = {}   # address: (name in its table row, part number)
        self._in: str | None = None            # the field whose text is being read
        self._until = ""
        self._cells: list[str] | None = None   # of the table row being read
        self._links: list[tuple[str, int]] = []   # its STEP files, and the cell each is in

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "h1" and not self.title and "productView-title" in (values.get("class") or ""):
            self._in, self._until = "title", tag
        elif "data-product-sku" in values and not self.sku:
            self.sku = _more("", values["data-product-sku"] or "")
            if not self.sku:   # REV writes it inside
                self._in, self._until = "sku", tag
        elif tag == "tr":
            self._end_row()
            self._cells = []
        elif tag in ("td", "th") and self._cells is not None:
            if len(self._cells) < MAX_LINKS:
                self._cells.append("")
        elif (tag == "a" and len(self.steps) + len(self._links) < MAX_LINKS
              and (url := self._step(values.get("href") or "")) is not None):
            if self._cells:
                self._links.append((url, len(self._cells) - 1))
            else:
                self.steps.setdefault(url, ("", self._number_in(url)))

    def handle_endtag(self, tag: str) -> None:
        if self._in is not None and tag == self._until:
            self._in = None
        if tag in ("tr", "table"):
            self._end_row()

    def handle_data(self, data: str) -> None:
        if self._in == "title":
            self.title = _more(self.title, data)
        elif self._in == "sku":
            self.sku = _more(self.sku, data)
        elif self._cells:
            self._cells[-1] = _more(self._cells[-1], data)

    def close(self) -> None:
        super().close()
        self._end_row()

    def _end_row(self) -> None:
        if self._links:
            with_links = {cell for _, cell in self._links}
            cells = (clean_label(cell) for at, cell in enumerate(self._cells or ()) if at not in with_links)
            name = next((cell for cell in cells if cell and _number(self.vendor, cell) is None), "")
            for url, _ in self._links:
                self.steps.setdefault(url, (name, self._number_in(url)))
        self._cells, self._links = None, []

    def _number_in(self, url: str) -> str | None:
        return _number(self.vendor, url.rpartition("/")[2].rpartition(".")[0])

    def _step(self, href: str) -> str | None:
        """The address of a STEP file of this vendor, always written the same way; None for any other link."""
        if len(href) > MAX_ADDRESS:
            return None
        try:
            url = urljoin(self.vendor.home + "/", href.strip())
        except ValueError:
            return None
        if not allowed(self.vendor, url):
            return None
        path = urlsplit(url).path
        ending = path.casefold().rpartition(".")[2]
        if (ending in ("step", "stp") and path.startswith("/content/")) or (
                ending == "zip" and path.startswith(self.vendor.step_folder)):
            return self.vendor.home + path
        return None
