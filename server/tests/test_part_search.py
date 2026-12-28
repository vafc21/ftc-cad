"""Finding a part as a student types it (pure)."""
import time

import pytest

from ftccad_server.part_search import Entry, search
from ftccad_server.vendors import GOBILDA, REV, listed, read_sitemap
from test_vendors import page


def entry(name, sku=None, vendor="gobilda", fetched=None):
    return Entry(f"{vendor}:{name}", vendor, name, sku, fetched)


CHANNELS = [entry(f"1120 Series U-Channel ({n} Hole, {mm} mm Length)") for n, mm in (
    (1, 48), (3, 96), (5, 144), (8, 216), (11, 288), (15, 384), (33, 816), (45, 1104))]
LOW = entry("1121 Series Low-Side U-Channel (11 Hole, 288 mm Length)")
SCREW = entry("2800 Series Socket Head Screw M4 x 0.7 mm 10 mm Length 25 Pack")
LONG_SCREW = entry("2800 Series Socket Head Screw M4 x 0.7 mm 100 mm Length 25 Pack")
MOTOR = entry("5203 Series Yellow Jacket Planetary Gear Motor (19.2:1 Ratio, 24 mm Length, 8 mm REX\u2122 Shaft)",
              "5203-2402-0019")
SHAFT = entry("2102 Series Stainless Steel REX Shaft (8 mm Diameter, 80 mm Length)")
RAIL = entry("1109 Series goRAIL\u00ae (96 mm Length)")
HUB = entry("Control Hub", "REV-31-1595", "rev")
GEAR = entry("2302 Series Aluminum MOD 0.8 Hub Mount Gear (14 mm Bore, 24 Tooth)")
ALL = [*CHANNELS, LOW, SCREW, LONG_SCREW, MOTOR, SHAFT, RAIL, HUB, GEAR]


def names(q, entries=ALL, **options):
    return [found.name for found in search(entries, q, **options)]


@pytest.mark.parametrize("q", ["1120 288", "288 1120", "1120 288mm", "1120 288 mm", "u-channel 1120 288MM",
                               "U Channel, 1120 (288 mm)", "chan 1120 288", "uchannel 1120 288", "channels 1120 288",
                               "gobilda 1120 288", "1120, 288", "11hole 1120 288"])
def test_every_word_counts_in_any_order_and_writing(q):
    assert names(q) == [CHANNELS[4].name]


def test_every_word_must_match():
    assert names("1120 288 wheel") == []
    assert names("1120 289") == []


def test_a_number_with_its_unit_is_one_thing():
    """8mm is not "an 8 and a mm somewhere": not 80 mm, and not the 8 of 0.8."""
    assert names("8mm") == [SHAFT.name, MOTOR.name]
    assert names("8mm") == names("8 mm")
    assert set(names("m4x0.7 10mm")) == {SCREW.name}
    assert names("10mm", [entry("Spacer 110 mm Length"), entry("Spacer 210 mm Length")]) == []


def test_starts_of_words_count_but_whole_numbers_come_first():
    assert names("screw m4 10")[:2] == [SCREW.name, LONG_SCREW.name]
    assert names("1120 11")[0] == CHANNELS[4].name   # 11 holes before 1104 mm
    assert names("whe") == []
    assert names("chann") == [entry.name for entry in CHANNELS] + [LOW.name]   # and by size, not by letters


@pytest.mark.parametrize("q", ["REV-31-1595", "rev 31 1595", "rev311595", "31-1595", "311595", "rev-31", "control hub",
                               "hub control", "rev hub"])
def test_a_part_number_finds_its_part_with_or_without_dashes(q):
    assert HUB.name in names(q)


def test_the_exact_part_number_comes_before_everything():
    kit = entry("Kit with REV-31-1595", "REV-45-0001", "rev", fetched="2026-12-27T10:00:00+00:00")
    assert names("REV-31-1595", [kit, HUB]) == [HUB.name, kit.name]
    assert names("5203 2402 0019") == [MOTOR.name] == names("520324020019") == names("5203-2402-0019")


def test_fetched_parts_come_first_when_they_match_as_well():
    got = entry(CHANNELS[6].name, "1120-0033-0816", fetched="2026-12-27T10:00:00+00:00")
    shelf = [*CHANNELS[:6], got, CHANNELS[7]]
    assert names("1120", shelf)[0] == got.name
    assert names("1120 3 hole", shelf)[0] == CHANNELS[1].name   # but the number typed goes before it: 3, not 33


def test_signs_and_capitals_do_not_matter():
    assert names("GORAIL") == names("goRail\u00ae") == names("go rail") == [RAIL.name]
    assert names("rex shaft 80") == [SHAFT.name]
    assert names("24t gear") == [GEAR.name]
    assert names("---") == names("()") == names("") == []   # nothing asked


def test_only_one_vendor():
    assert names("hub", vendor="rev") == [HUB.name]
    assert names("hub", vendor="gobilda") == [GEAR.name]


def test_searching_3000_parts_is_quick():
    parts = [part for vendor, name in ((GOBILDA, "gobilda_products.xml"), (REV, "rev_products.xml"))
             for url in read_sitemap(page(name)) if (part := listed(vendor, url))]
    many = [Entry(f"{n}:{part.key}", part.key.partition(":")[0], f"{part.name} {n}", part.sku)
            for n in range(40) for part in parts][:3000]
    assert len(many) == 3000
    started = time.perf_counter()
    for q in ("1120 288", "u channel", "m4 screw 10 mm", "nothing like this"):
        search(many, q)
    assert (time.perf_counter() - started) / 4 < 0.05
