# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
"""One "no" from Google doesn't keep a deck off the screen for a quarter of an hour.

Google now and then turns away a deck that is public. The screen used to keep that
first answer for fifteen minutes, and pushing the deck again changed nothing, so a
screen sat on "Google answered 401" while the deck itself was fine.
"""

import time

import pytest
from fastapi.testclient import TestClient

from app import commands, config, identity, library, net, pairing, sync

DECK = "https://docs.google.com/presentation/d/e/2PACX-again/embed?start=true"
KEY = "ab" * 32
CONTROLLER = {"device_id": "c0ffee00", "name": "eximaro-c0ffee",
              "address": "192.0.2.5", "site_key": KEY}


class Google:
    """Stands in for Google: gives its answers in turn, then keeps giving the last."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), 0

    def __call__(self, url):
        self.calls += 1
        return url, (self.answers.pop(0) if len(self.answers) > 1 else self.answers[0])


@pytest.fixture(autouse=True)
def _fresh():
    net.reset_cache()
    yield
    net.reset_cache()


def test_a_deck_google_turned_away_is_asked_again_within_a_minute(monkeypatch):
    google = Google(401, 200)
    monkeypatch.setattr(net, "_fetch", google)
    assert net.probe(DECK, now=1000.0)[0] is False
    assert net.probe(DECK, now=1010.0)[0] is False          # not asked again at once
    assert google.calls == 1
    assert net.probe(DECK, now=1000.0 + net.REFUSED_RECHECK + 1) == (True, "")
    assert google.calls == 2


def test_a_deck_google_keeps_turning_away_is_left_alone_after_two_minutes(monkeypatch):
    google = Google(401)
    monkeypatch.setattr(net, "_fetch", google)
    t0 = 1000.0
    for s in range(0, net.ACTIVE_WINDOW + 30):              # a screen polls every few seconds
        net.probe(DECK, now=t0 + s)
    tried = google.calls
    assert 2 <= tried <= 5                                   # a few tries, not one per poll
    assert net.quiet_for(DECK, now=t0 + net.ACTIVE_WINDOW + 30) > 0
    for s in range(net.ACTIVE_WINDOW + 30, net.ACTIVE_WINDOW + net.QUIET_PERIOD - 60, 3):
        ok, why = net.probe(DECK, now=t0 + s)
        assert ok is False and "sign in" in why              # the reason stays on the card
    assert google.calls == tried                             # quiet means quiet
    net.probe(DECK, now=t0 + net.ACTIVE_WINDOW + net.QUIET_PERIOD + net.REFUSED_RECHECK + 60)
    assert google.calls == tried + 1                         # and then it tries again


def test_a_deck_that_works_is_still_asked_about_only_every_fifteen_minutes(monkeypatch):
    google = Google(200)
    monkeypatch.setattr(net, "_fetch", google)
    for s in range(0, net.PROBE_CACHE_SECONDS, 3):
        assert net.probe(DECK, now=1000.0 + s) == (True, "")
    assert google.calls == 1


def test_a_push_asks_google_again(monkeypatch):
    google = Google(401, 200)
    monkeypatch.setattr(net, "_fetch", google)
    net.probe(DECK, now=1000.0)
    later = 1000.0 + net.ASK_AGAIN_AFTER + 1
    net.ask_again([DECK], now=later)
    assert net.probe(DECK, now=later) == (True, "")
    assert google.calls == 2


def test_a_push_lifts_the_quiet_period(monkeypatch):
    google = Google(401, 401, 401, 401, 200)
    monkeypatch.setattr(net, "_fetch", google)
    t0 = 1000.0
    for s in range(0, net.ACTIVE_WINDOW + 10):
        net.probe(DECK, now=t0 + s)
    now = t0 + net.ACTIVE_WINDOW + 300
    assert net.quiet_for(DECK, now=now) > 0
    net.ask_again([DECK], now=now)
    assert net.quiet_for(DECK, now=now) == 0
    assert net.probe(DECK, now=now) == (True, "")


def test_pushes_in_quick_succession_ask_google_once(monkeypatch):
    google = Google(401)
    monkeypatch.setattr(net, "_fetch", google)
    net.probe(DECK, now=1000.0)
    for s in range(1, net.ASK_AGAIN_AFTER):                   # a push every second
        net.ask_again([DECK], now=1000.0 + s)
        net.probe(DECK, now=1000.0 + s)
    assert google.calls == 1


def test_a_push_leaves_a_deck_that_works_alone(monkeypatch):
    google = Google(200)
    monkeypatch.setattr(net, "_fetch", google)
    net.probe(DECK, now=1000.0)
    net.ask_again([DECK, None, 7, "/asset/x.png", "https://example.com/"], now=1300.0)
    net.probe(DECK, now=1300.0)
    assert google.calls == 1                                 # still on its fifteen-minute answer


def _left_alone(url):
    """Google has said no for two minutes, a while ago: the deck is being left alone."""
    t, ok, why, keep = net._probe_cache[url]
    net._probe_cache[url] = (t - 300, ok, why, keep)
    net._quiet[url] = time.time() + 600


@pytest.mark.usefixtures("clean_data_dir")
def test_pushing_the_deck_to_a_screen_again_asks_google_again(monkeypatch):
    from app.server import create_app
    monkeypatch.setattr(sync, "_last_seq", 0)
    cfg = config.load_config()
    cfg["role"] = "display"
    config.save_config(cfg)
    pairing.set_controller(dict(CONTROLLER))
    client = TestClient(create_app())
    google = Google(401, 200)
    monkeypatch.setattr(net, "_fetch", google)
    monkeypatch.setattr(net, "_resolves", lambda h: True)

    def push(seq):
        m = {"items": [{"type": "url", "seconds": 15, "url": DECK}], "from": "eximaro-c0ffee",
             "shuffle": False, "to": identity.get_or_create_device_id(), "seq": seq}
        r = client.post("/api/playlist",
                        json={"manifest": m, "signature": commands.sign(KEY, sync.canon(m))})
        assert r.status_code == 200

    push(1)
    assert DECK in client.get("/api/screen-data").json()["blocked"]
    _left_alone(DECK)
    assert DECK in client.get("/api/screen-data").json()["blocked"]
    assert google.calls == 1
    push(2)                                                  # the same deck, pushed again
    assert client.get("/api/screen-data").json()["blocked"] == {}
    assert google.calls == 2


@pytest.mark.usefixtures("clean_data_dir")
def test_pressing_push_asks_again_for_the_controllers_own_screen(monkeypatch):
    from app.server import create_app
    cfg = config.load_config()
    cfg["role"] = "controller"
    config.save_config(cfg)
    client = TestClient(create_app())
    library.add_url(DECK)
    deck = library.list_items()[0]["ref"]
    google = Google(401, 200)
    monkeypatch.setattr(net, "_fetch", google)
    monkeypatch.setattr(net, "_resolves", lambda h: True)

    assert deck in client.get("/api/screen-data").json()["blocked"]
    _left_alone(deck)
    assert deck in client.get("/api/screen-data").json()["blocked"]
    client.post("/api/push")
    assert client.get("/api/screen-data").json()["blocked"] == {}
    assert google.calls == 2
