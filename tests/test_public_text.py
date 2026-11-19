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
