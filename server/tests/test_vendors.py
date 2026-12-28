"""What the server knows of goBILDA's and REV's websites: their lists of products, their product pages, and what a
student may type. The pages in fixtures/parts are trimmed from the real ones."""
from pathlib import Path

import pytest

from ftccad_server.vendors import (
    GOBILDA, REV, Asked, Step, allowed, listed, read_asked, read_page, read_sitemap, step_addresses,
)

PAGES = Path(__file__).with_name("fixtures") / "parts"
CHANNEL = "https://www.gobilda.com/1120-series-u-channel-11-hole-288mm-length/"


def page(name: str) -> bytes:
    return (PAGES / name).read_bytes()


def name_of(vendor, slug):
    return listed(vendor, f"{vendor.home}/{slug}/").name


# ---- the sitemaps ----

def test_the_index_names_the_product_lists():
    assert [url for url in read_sitemap(page("gobilda_index.xml")) if "type=products" in url] == [
        "https://www.gobilda.com/xmlsitemap.php?type=products&page=1"]   # &amp; is read as &


def test_a_product_list_gives_each_part_its_key_and_address():
    parts = [part for url in read_sitemap(page("gobilda_products.xml")) if (part := listed(GOBILDA, url))]
    channel = next(part for part in parts if part.url == CHANNEL)
    assert (channel.key, channel.sku) == ("gobilda:1120-series-u-channel-11-hole-288mm-length", None)
    assert len({part.key for part in parts}) == len(parts) > 50


def test_goBILDA_pages_that_only_lead_to_a_category_are_no_parts():
    """rd-...: 328 of the 2432 on 2026-12-27. Such a page is one line, "This page has moved"."""
    assert listed(GOBILDA, "https://www.gobilda.com/rd-1120-series-u-channel-1/") is None
    assert listed(REV, "https://www.revrobotics.com/rd-something/") is not None   # only goBILDA's


def test_an_address_that_is_a_gobilda_number_gives_it():
    gear = listed(GOBILDA, "https://www.gobilda.com/2305-0024-0024-on-servocity/")
    assert (gear.key, gear.sku, gear.name) == (
        "gobilda:2305-0024-0024-on-servocity", "2305-0024-0024", "2305-0024-0024")


def test_rev_addresses_are_part_numbers_or_names():
    hub = listed(REV, "https://www.revrobotics.com/rev-31-1595/")
    assert (hub.key, hub.sku, hub.name) == ("rev:rev-31-1595", "REV-31-1595", "REV-31-1595")
    belts = listed(REV, "https://www.revrobotics.com/RT25-Belts-1/2in-Width/")   # with a slash of its own
    assert (belts.key, belts.sku, belts.name) == ("rev:RT25-Belts-1/2in-Width", None, "RT25 Belts 1/2in Width")
    assert listed(REV, "https://www.revrobotics.com/shaft-collars").url == "https://www.revrobotics.com/shaft-collars"


@pytest.mark.parametrize("url", ["https://evil.example/rev-31-1595/", "http://www.revrobotics.com/rev-31-1595/",
                                 "https://www.revrobotics.com/", "https://www.revrobotics.com/cart.php?action=add",
                                 "https://www.revrobotics.com/content/cad/REV-31-1595.STEP", "not an address"])
def test_a_list_can_only_name_pages_of_its_own_vendor(url):
    assert listed(REV, url) is None


# ---- names from addresses, until the page is read ----

@pytest.mark.parametrize("slug, name", [
    ("1120-series-u-channel-11-hole-288mm-length", "1120 Series U-Channel 11 Hole 288 mm Length"),
    ("2302-series-aluminum-mod-0-8-hub-mount-gear-32mm-bore-108-tooth",
     "2302 Series Aluminum MOD 0.8 Hub Mount Gear 32 mm Bore 108 Tooth"),
    ("5203-series-yellow-jacket-planetary-gear-motor-19-2-1-ratio-24mm-length-8mm-rex-shaft-312-rpm-3-3-5v-encoder",
     "5203 Series Yellow Jacket Planetary Gear Motor 19.2:1 Ratio 24 mm Length 8 mm REX Shaft 312 RPM 3.3-5V Encoder"),
    ("5303-series-saturn-planetary-gear-motor-139-1-ratio", "5303 Series Saturn Planetary Gear Motor 139:1 Ratio"),
    ("1516-series-8mm-rex-standoff-m4-x-0-7mm-threads-32mm-length-4-pack",
     "1516 Series 8 mm REX Standoff M4 x 0.7 mm Threads 32 mm Length 4 Pack"),
    ("4103-series-gotube-96mm-length", "4103 Series goTUBE 96 mm Length"),
    ("1103-series-l-beam-11-hole-88mm-length-2-pack", "1103 Series L-Beam 11 Hole 88 mm Length 2 Pack"),
    ("1609-series-v-groove-bearing-4mm-id-x-10-5mm-od", "1609 Series V Groove Bearing 4 mm ID x 10.5 mm OD"),
    ("46-tooth-hub-mount-gear-mod-0-8-4mm-thick", "46 Tooth Hub Mount Gear MOD 0.8 4 mm Thick"),   # not 0.8.4
])
def test_a_gobilda_name_is_read_from_the_address(slug, name):
    assert name_of(GOBILDA, slug) == name


@pytest.mark.parametrize("slug, name", [
    ("DUO-25-metal-sprockets", "DUO 25 Metal Sprockets"), ("15mm-corner-brackets", "15 mm Corner Brackets"),
    ("rev-31-1595-rfb", "REV-31-1595-RFB"), ("REV-41-1291", "REV-41-1291"),
])
def test_a_rev_name_is_read_from_the_address(slug, name):
    assert name_of(REV, slug) == name


# ---- product pages ----

def test_a_gobilda_page_gives_its_own_step_file_not_a_related_products():
    read = read_page(GOBILDA, page("gobilda_channel.html"))
    assert (read.name, read.sku) == ("1120 Series U-Channel (11 Hole, 288 mm Length)", "1120-0011-0288")
    assert read.steps == [Step("https://www.gobilda.com/content/step_files/1120-0011-0288.zip", "1120-0011-0288",
                               "1120 Series U-Channel (11 Hole, 288 mm Length)")]


def test_a_rev_page_can_have_no_link_only_its_number():
    read = read_page(REV, page("rev_control_hub.html"))
    assert (read.name, read.sku, read.steps) == ("Control Hub", "REV-31-1595", [])


def test_a_rev_page_of_several_parts_gives_each_ones_number_name_and_file():
    read = read_page(REV, page("rev_sprockets.html"))
    assert (read.name, read.sku) == ("DUO Metal #25 Sprockets", None)
    assert [(step.sku, step.name) for step in read.steps] == [
        ("REV-41-1717", "15 Tooth Metal #25 Sprocket"), ("REV-41-1720", "20 Tooth Metal #25 Sprocket"),
        ("REV-41-1721", "26 Tooth Metal #25 Sprocket"), ("REV-41-1722", "32 Tooth Metal #25 Sprocket"),
        ("REV-41-1723", "40 Tooth Metal #25 Sprocket")]
    # REV links to revrobotics.com; the same file at www: one address for one file.
    assert read.steps[0].url == "https://www.revrobotics.com/content/cad/REV-41-1717.STEP"


def test_a_page_that_is_no_product_has_no_name():
    read = read_page(GOBILDA, page("gobilda_moved.html"))
    assert (read.name, read.sku, read.steps) == (None, None, [])


def test_a_page_cannot_send_the_server_elsewhere():
    read = read_page(GOBILDA, b"""<h1 class="productView-title">Trap</h1>
        <a href="https://evil.example/content/step_files/1120-0011-0288.zip">STEP</a>
        <a href="http://www.gobilda.com/content/step_files/1120-0011-0288.zip">STEP</a>
        <a href="//evil.example/a.step">STEP</a> <a href="https://www.gobilda.com@evil.example/a.step">STEP</a>
        <a href="https://[bad/a.step">STEP</a> <a href="/viewfile.php?file=1.step">STEP</a>""")
    assert (read.name, read.steps) == ("Trap", [])


@pytest.mark.parametrize("junk", [b"", b"\xff\xfe\x00", b"<h1 class='productView-title'>", b"<table><tr><td><a href="])
def test_a_broken_page_is_just_no_product(junk):
    assert read_page(REV, junk).steps == []


# ---- the usual address of a STEP file ----

def test_step_addresses_from_a_part_number():
    assert step_addresses(GOBILDA, "1120-0011-0288") == [
        "https://www.gobilda.com/content/step_files/1120-0011-0288.zip"]
    assert step_addresses(REV, "REV-31-1595") == ["https://www.revrobotics.com/content/cad/REV-31-1595.STEP"]
    # A pack of 4, or a refurbished one, is the same part.
    assert step_addresses(REV, "REV-21-1916-PK4") == [
        "https://www.revrobotics.com/content/cad/REV-21-1916-PK4.STEP",
        "https://www.revrobotics.com/content/cad/REV-21-1916.STEP"]
    assert step_addresses(REV, "../../secret") == []


# ---- what someone types ----

@pytest.mark.parametrize("text, vendor, sku", [
    ("1120-0011-0288", GOBILDA, "1120-0011-0288"), (" 112000110288 ", GOBILDA, "1120-0011-0288"),
    ("1120 0011 0288", GOBILDA, "1120-0011-0288"), ("REV-31-1595", REV, "REV-31-1595"),
    ("rev 31 1595", REV, "REV-31-1595"), ("rev311595", REV, "REV-31-1595"), ("31-1595", REV, "REV-31-1595"),
    ("rev-21-1916-pk4", REV, "REV-21-1916-PK4"), ("REV\u201131\u20111595", REV, "REV-31-1595"),
    ("https://www.gobilda.com/content/step_files/1120-0011-0288.zip", GOBILDA, "1120-0011-0288"),
    ("https://revrobotics.com/content/cad/REV-41-1717.STEP", REV, "REV-41-1717"),
])
def test_part_numbers_are_read_with_or_without_dashes(text, vendor, sku):
    assert read_asked(text) == Asked(vendor, sku=sku)


@pytest.mark.parametrize("text, vendor, slug", [
    (CHANNEL, GOBILDA, "1120-series-u-channel-11-hole-288mm-length"),
    ("gobilda.com/1120-series-u-channel-11-hole-288mm-length?utm_source=x#specs", GOBILDA,
     "1120-series-u-channel-11-hole-288mm-length"),
    ("http://www.revrobotics.com/DUO-25-metal-sprockets/", REV, "DUO-25-metal-sprockets"),
    ("https://www.revrobotics.com/RT25-Belts-1/2in-Width/", REV, "RT25-Belts-1/2in-Width"),
])
def test_product_links_are_read(text, vendor, slug):
    assert read_asked(text) == Asked(vendor, slug=slug)


@pytest.mark.parametrize("text", [
    "", "a wheel", "1120", "https://www.andymark.com/products/hub", "https://www.gobilda.com/",
    "https://www.gobilda.com/search.php?search_query=channel", "https://www.gobilda.com/viewfile.php?file=3",
    "https://www.gobilda.com/cart.php", "https://www.gobilda.com/content/../search.php", "ftp://gobilda.com/a",
    "https://www.gobilda.com.evil.example/part/", "https://user@gobilda.com:99/part", "https://[bad", "x" * 5000,
    "https://www.gobilda.com/admin/", "https://www.gobilda.com/a b/",
])
def test_anything_else_is_not_a_part(text):
    assert read_asked(text) is None


# ---- where a request may go at all ----

@pytest.mark.parametrize("url, ok", [
    (CHANNEL, True), ("https://gobilda.com/x/", True), ("https://www.gobilda.com/xmlsitemap.php", True),
    ("https://www.gobilda.com/search.php?q=a", False), ("https://www.gobilda.com/viewfile.php", False),
    ("https://www.gobilda.com/SEARCH.php", False), ("https://www.gobilda.com/%73earch.php", False),
    ("https://www.gobilda.com//search.php", False), ("https://www.gobilda.com/account.php", False),
    ("http://www.gobilda.com/x/", False), ("https://www.gobilda.com:8443/x/", False),
    ("https://a@www.gobilda.com/x/", False), ("https://www.revrobotics.com/x/", False),
    ("https://cdn.gobilda.com/x/", False),
])
def test_requests_only_go_to_the_vendors_own_pages(url, ok):
    assert allowed(GOBILDA, url) is ok
