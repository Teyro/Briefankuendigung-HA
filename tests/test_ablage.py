"""1.11: Archivstand und Absender-Regeln der Apps – Abgleich, nicht mehr abfragen, nicht mehr melden."""

from __future__ import annotations

import time
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from homeassistant.core import HomeAssistant

from custom_components.briefankuendigung import abruf
from custom_components.briefankuendigung.ablage import Ablage
from custom_components.briefankuendigung.const import DOMAIN

DATEN = {"name": "Kim", "benutzer": "kim@gmx.de", "passwort": "geheim", "server": "imap.gmx.net", "port": 993,
         "abrufzeiten": "02:00", "tage": 14, "absender": "ankuendigung@brief.deutschepost.de", "ordner": "INBOX"}


@pytest.fixture(autouse=True)
def eigene_integrationen(enable_custom_integrations):
    yield


def test_neuere_zeit_gewinnt(tmp_path) -> None:
    a = Ablage(str(tmp_path))
    jetzt = int(time.time() * 1000)
    a.uebernehmen({"x1": {"archiv": True, "zeit": jetzt - 10, "nummer": "h 100 2"}, "../böse": {"archiv": True, "zeit": jetzt}}, None, jetzt)
    assert a.daten["archiv"] == {"x1": {"archiv": True, "zeit": jetzt - 10, "nummer": "H1002"}}
    a.uebernehmen({"x1": {"archiv": False, "zeit": jetzt - 20}}, None, jetzt)      # älter → bleibt archiviert
    assert a.archiviert({"id": "x1"}) and a.archiviert({"id": "anders", "sendung": "h1002"})
    a.uebernehmen({"x1": {"archiv": False, "zeit": jetzt}}, None, jetzt)            # zurückgeholt
    assert not a.archiviert({"id": "x1"}) and not a.archiviert({"id": "anders", "sendung": "H1002"})
    a.uebernehmen(None, {"r1": {"name": " Techniker  Krankenkasse ", "kategorie": "gesundheit", "woerter": ["techniker"], "plz": ["20907"],
                                "postfach": [], "zeit": jetzt}, "r2": {"name": "", "zeit": jetzt}}, jetzt)
    assert list(a.daten["regeln"]) == ["r1"] and a.daten["regeln"]["r1"]["name"] == "Techniker Krankenkasse"
    a.uebernehmen(None, {"r1": {"geloescht": True, "zeit": jetzt + 1}}, jetzt)
    assert a.daten["regeln"]["r1"] == {"geloescht": True, "zeit": jetzt + 1}
    a.uebernehmen({"alt": {"archiv": True, "zeit": jetzt - 500 * 86400_000}}, None, jetzt)
    assert "alt" not in a.daten["archiv"]
    a.speichern()
    b = Ablage(str(tmp_path))
    b.laden()
    assert b.daten == a.daten


async def test_archiviert_nicht_abfragen_nicht_melden(hass: HomeAssistant, hass_client, aioclient_mock, tmp_path) -> None:
    hass.config.config_dir = str(tmp_path)
    meldungen = async_mock_service(hass, "notify", "handy")
    entry = MockConfigEntry(domain=DOMAIN, data=DATEN, unique_id="kim@gmx.de",
                            options={"paketdienste": ["dhl", "hermes"], "siebzehn_schluessel": "s17", "mitteilen": ["notify.handy"]})
    entry.add_to_hass(hass)
    api = "https://api.17track.net/track/v2.2"
    aioclient_mock.post(f"{api}/register", json={"code": 0, "data": {"accepted": [{"number": "H1002345678901234567"}]}})
    aioclient_mock.post(f"{api}/gettrackinfo", json={"code": 0, "data": {"accepted": []}})
    aioclient_mock.post(f"{api}/getquota", json={"code": 0, "data": {"quota_remain": 198}})
    with patch.object(abruf, "abrufen", return_value=([], set())):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    client = await hass_client()
    assert await (await client.get("/api/briefankuendigung/ablage")).json() == {"archiv": {}, "regeln": {}}
    hermes = await (await client.post("/api/briefankuendigung/sendung", json={"nummer": "H1002345678901234567"})).json()
    jetzt = int(time.time() * 1000)
    r = await client.post("/api/briefankuendigung/ablage", json={"archiv": {hermes["id"]: {"archiv": True, "zeit": jetzt}}})
    assert r.status == 200 and (await r.json())["archiv"][hermes["id"]]["archiv"] is True
    assert (await client.post("/api/briefankuendigung/ablage", json=["x"])).status == 400

    a = hass.data[DOMAIN][entry.entry_id]
    vorher = len(aioclient_mock.mock_calls)
    await a.async_siebzehn_aktualisieren()
    await a.async_ersatz_aktualisieren()
    await hass.async_block_till_done()
    assert not [c for c in aioclient_mock.mock_calls[vorher:] if "17track" in str(c[1])]   # kein Kontingent verbraucht
    b = next(x for x in a.index["briefe"] if x["id"] == hermes["id"])
    b["stand"] = "heute"
    a._mitteilen(b, "heute")
    await hass.async_block_till_done()
    assert meldungen == []
    daten = await (await client.get("/api/briefankuendigung/briefe")).json()
    assert next(x for x in daten["briefe"] if x["id"] == hermes["id"])["erledigt"] is True

    # zurückgeholt (neuere Zeit) → wieder abfragen
    await client.post("/api/briefankuendigung/ablage", json={"archiv": {hermes["id"]: {"archiv": False, "zeit": jetzt + 1}}})
    b["stand"] = "unterwegs"
    vorher = len(aioclient_mock.mock_calls)
    await a.async_siebzehn_aktualisieren()
    await hass.async_block_till_done()
    assert [c for c in aioclient_mock.mock_calls[vorher:] if "17track" in str(c[1])]
    assert await hass.config_entries.async_unload(entry.entry_id)
