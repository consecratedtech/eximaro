# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
"""A controller opens on its content, with the screens it controls on the next tab.

Adding and changing content is what people come to a controller for, and it has to
look like the place to do it - not a display, where what is added never plays while
the controller's content is on.
"""

import pytest
from fastapi.testclient import TestClient

from app import config, pairing, promote

pytestmark = pytest.mark.usefixtures("clean_data_dir")

LOBBY = {"device_id": "aaaa1111", "name": "eximaro-lobby", "address": "192.0.2.10", "port": 8080}


def _client(role):
    from app.server import create_app
    cfg = config.load_config()
    cfg["role"] = role
    config.save_config(cfg)
    return TestClient(create_app())


def _tab_on(page, label):
    return f'class="on">{label}</a>' in page


def test_a_controller_opens_on_its_content():
    page = _client("controller").get("/").text
    assert "<h1>Content</h1>" in page and 'action="/api/content/url"' in page
    assert _tab_on(page, "Content") and not _tab_on(page, "Screens")
    assert page.index(">Content</a>") < page.index(">Screens</a>")


def test_the_screens_it_controls_are_on_the_screens_tab():
    pairing.add_display_record(dict(LOBBY))
    page = _client("controller").get("/screens").text
    assert "Paired displays" in page and "eximaro-lobby" in page and "findDisplays" in page
    assert _tab_on(page, "Screens") and not _tab_on(page, "Content")


def test_a_display_has_no_screens_page():
    r = _client("display").get("/screens", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"


def test_the_powerpoint_note_is_next_to_the_upload_box(monkeypatch):
    monkeypatch.setattr(promote, "conversion_state",
                        lambda: {"state": "installing", "detail": "Installing LibreOffice."})
    c = _client("controller")
    assert "Setting up PowerPoint support" in c.get("/").text
    assert "Setting up PowerPoint support" not in c.get("/screens").text


def test_unpairing_a_display_goes_back_to_the_screens_tab():
    pairing.add_display_record(dict(LOBBY))
    c = _client("controller")
    page = c.get(f"/displays/remove?device_id={LOBBY['device_id']}").text
    assert 'href="/screens"' in page                      # "Keep it paired" goes back there
    assert _tab_on(page, "Screens")
