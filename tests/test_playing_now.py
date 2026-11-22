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


def test_with_the_controllers_content_taken_off_it_plays_its_own_and_says_so():
    from app import library
    c = _display()
    library.add_url("https://example.com/menu")
    page = c.get("/").text
    assert "Playing now" in page and "content was taken off this screen here" in page
    assert "https://example.com/menu" in page


def test_a_controlled_screen_leads_with_its_controller_and_a_way_there():
    c = _display()
    _push(c, [{"type": "url", "seconds": 15, "url": DECK}])
    page = c.get("/").text
    assert page.index("Controlled by eximaro-c0ffee") < page.index("Playing now")
    assert 'action="http://192.0.2.5:8080/content"' in page      # opens the controller's Content page
    assert 'action="/api/content/url"' not in page               # nothing to add here


def test_a_screen_on_its_own_keeps_its_content_on_the_content_tab():
    from app.server import create_app
    cfg = config.load_config()
    cfg["role"] = "display"
    config.save_config(cfg)
    c = TestClient(create_app())
    home = c.get("/").text
    assert "Playing now" in home and "Content tab" in home
    assert 'action="/api/content/url"' not in home
    page = c.get("/content").text
    assert 'action="/api/content/url"' in page and "Add it on" not in page
    r = c.post("/api/content/url", data={"url": "https://example.com/news", "seconds": 15},
               follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/content"


def test_content_comes_first_on_a_controller_and_after_home_on_a_display():
    from app.server import _nav
    controller = _nav("home", "controller")
    assert controller.index(">Content<") < controller.index(">Screens<")
    display = _nav("home", "display")
    assert display.index(">Home<") < display.index(">Content<") < display.index(">Health<")


def test_a_pushed_link_is_shown_as_text_not_markup():
    c = _display()
    _push(c, [{"type": "url", "seconds": 15, "url": 'https://example.com/?q=<b>"x"</b>'}])
    page = c.get("/").text
    assert "<b>\"x\"</b>" not in page and "&lt;b&gt;" in page
