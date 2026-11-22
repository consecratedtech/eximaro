# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
"""A paired screen's own page says what it is playing, and why a deck is held back.

It used to give only a count ("playing 1 item(s)"), so nobody looking at the page
could see what was on the screen, or why a deck wasn't.
"""

import time

import pytest
from fastapi.testclient import TestClient

from app import commands, config, identity, net, pairing, sync

pytestmark = pytest.mark.usefixtures("clean_data_dir")

KEY = "ab" * 32
CONTROLLER = {"device_id": "c0ffee00", "name": "eximaro-c0ffee",
              "address": "192.0.2.5", "site_key": KEY}
DECK = "https://docs.google.com/presentation/d/e/2PACX-shown/embed?start=true"


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(sync, "_last_seq", 0)
    net.reset_cache()
    yield
    net.reset_cache()


def _display():
    from app.server import create_app
    cfg = config.load_config()
    cfg["role"] = "display"
    config.save_config(cfg)
    pairing.set_controller(dict(CONTROLLER))
    return TestClient(create_app())


def _push(client, items, seq=1):
    m = {"items": items, "from": "eximaro-c0ffee", "shuffle": False,
         "to": identity.get_or_create_device_id(), "seq": seq}
    r = client.post("/api/playlist",
                    json={"manifest": m, "signature": commands.sign(KEY, sync.canon(m))})
    assert r.status_code == 200


def test_a_paired_screen_lists_what_it_is_playing(monkeypatch):
    c = _display()
    _push(c, [{"type": "url", "seconds": 15, "url": DECK},
              {"type": "url", "seconds": 0, "url": "https://www.youtube.com/embed/abc",
               "youtube": True},
              {"type": "url", "seconds": 15, "url": "https://example.com/news"}])
    monkeypatch.setattr(net, "_fetch", lambda u: pytest.fail("opening the page asked Google"))
    page = c.get("/").text
    assert "Playing now" in page and "Sent from eximaro-c0ffee" in page
    assert page.index("Google Slides") < page.index("YouTube video") < page.index("Web page")
    assert DECK in page and "https://example.com/news" in page
    assert "Not showing yet" not in page


def test_a_deck_held_back_says_why_and_when_it_asks_again(monkeypatch):
    c = _display()
    _push(c, [{"type": "url", "seconds": 15, "url": DECK}])
    monkeypatch.setattr(net, "_fetch", lambda u: (u, 401))
    monkeypatch.setattr(net, "_resolves", lambda h: True)
    assert DECK in c.get("/api/screen-data").json()["blocked"]    # the screen asked; Google said no
    page = c.get("/").text
    assert "Not showing yet: Google answered 401" in page
    assert "asks Google again within a minute" in page
    net._quiet[DECK] = time.time() + 600                          # Google kept saying no
    assert "asks Google again in about 10 minutes" in c.get("/").text


def test_an_empty_push_says_so():
    c = _display()
    _push(c, [])
    assert "sent an empty playlist" in c.get("/").text


def test_nothing_pushed_means_no_playing_now_card():
    assert "Playing now" not in _display().get("/").text


def test_a_pushed_link_is_shown_as_text_not_markup():
    c = _display()
    _push(c, [{"type": "url", "seconds": 15, "url": 'https://example.com/?q=<b>"x"</b>'}])
    page = c.get("/").text
    assert "<b>\"x\"</b>" not in page and "&lt;b&gt;" in page
