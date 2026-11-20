"""Cleaning a reporter's words before the public sees them (Part A, Omar 19 Nov 2026): phone
numbers, emails, links, UPI ids, ID numbers and number plates are removed; Hindi stays."""

import pytest

from cheqworld.core.public_text import clean_public_text

GONE = "[…]"


@pytest.mark.parametrize("secret", [
    "+91 98765 43210", "9876543210", "098765-43210", "0135-2712345", "+919876543210",
    "९८७६५४३२१०", "a.b@gmail.com", "https://x.y/z", "www.x.in", "name@okaxis",
    "1234 5678 9012", "ABCDE1234F", "UK07AB1234", "UK 07 AB 1234", "uk-07-ab-1234",
])
def test_private_details_are_removed(secret):
    out = clean_public_text(f"Landslide near Joshimath, call {secret} now")
    assert secret not in out
    assert out == f"Landslide near Joshimath, call {GONE} now"


@pytest.mark.parametrize("text", [
    "भारी बारिश, सड़क बंद 2026",
    "NH-7 km 42 blocked since 10:30",
    "Badrinath highway near Lambagad, 3 trucks stuck",
    "मलबा गिरा, 2 घंटे से जाम",
])
def test_ordinary_text_is_kept(text):
    assert clean_public_text(text) == text


def test_whitespace_collapsed():
    assert clean_public_text("  road   blocked \n\n near  Gauchar ") == "road blocked near Gauchar"


def test_long_text_cut_on_a_word():
    out = clean_public_text("landslide " * 60)
    assert len(out) <= 501 and out.endswith("…")
    assert not out[:-1].endswith(" ")


@pytest.mark.parametrize("empty", [None, "", "   ", "\n"])
def test_empty_is_none(empty):
    assert clean_public_text(empty) is None


def test_only_private_details_left():
    assert clean_public_text("9876543210") == GONE


# ---- Filter fixes Task 8 (20 Nov 2026): phones by shape, plates only with real state codes ----

def test_two_phone_numbers_side_by_side_both_removed():
    """Review Focus 5."""
    out = clean_public_text("call 9876543210 9876543211 for help")
    assert "98765" not in out and out.count(GONE) >= 1


def test_phone_next_to_a_year_keeps_the_year():
    out = clean_public_text("call 98765 43210 2026")
    assert "98765" not in out and out.endswith("2026")


@pytest.mark.parametrize("secret", ["(0135) 2712345", "98765.43210"])
def test_more_phone_shapes(secret):
    assert secret not in clean_public_text(f"Landslide, call {secret} now")


@pytest.mark.parametrize("text", ["Landslide on 19 Nov 2026 near Joshimath",
                                  "jam at 10 am 2026", "NH 58 km 1234 blocked",
                                  "Road closed on 3 Dec 2025 at km 12"])
def test_dates_and_road_numbers_are_kept(text):
    assert clean_public_text(text) == text


def test_plate_with_state_code_removed():
    out = clean_public_text("UK07 AB 1234 overturned near Chamba")
    assert out == f"{GONE} overturned near Chamba"


@pytest.mark.parametrize("secret", ["987 654 3210", "98-7654-3210", "9876 543 210",
                                    "+91 987 654 3210", "0 98765 43210"])
def test_mobile_split_anywhere_removed(secret):
    """Final review Important 2: a mobile number grouped any way is still removed."""
    out = clean_public_text(f"Landslide, call {secret} now")
    assert out == f"Landslide, call {GONE} now", out
