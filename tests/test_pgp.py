"""PGP-verschlüsselte Mails (Posteo-Eingangsverschlüsselung): PGP/MIME und inline – ohne Home Assistant."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from pysequoia import Tsk, encrypt

from .nachbau import MAIL_DHL, ImapNachbau

_spec = importlib.util.spec_from_file_location("abruf", Path(__file__).parent.parent / "custom_components" / "briefankuendigung" / "abruf.py")
abruf = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(abruf)
pgp = abruf.pgp

SCHLUESSEL = Tsk.generate("Test <test@posteo.example>")
ARMORED = str(SCHLUESSEL)
KOPF = MAIL_DHL.split(b"\r\nContent-Type:")[0]  # From, Subject, Date, Message-ID bleiben unverschlüsselt
INHALT = MAIL_DHL.split(b"\r\n\r\n", 1)[1]


@pytest.fixture(autouse=True)
def netz_erlauben(request):
    try:
        request.getfixturevalue("socket_enabled")
    except pytest.FixtureLookupError:
        pass


def _verschluesselt(daten: bytes) -> bytes:
    return encrypt(recipients=[SCHLUESSEL.extract_certificate()], bytes=daten)


def pgp_mime() -> bytes:
    innen = b"Content-Type: text/html; charset=utf-8\r\n\r\n" + INHALT
    block = _verschluesselt(innen)
    return KOPF + (b'\r\nMIME-Version: 1.0\r\nContent-Type: multipart/encrypted; protocol="application/pgp-encrypted"; boundary="xx"\r\n\r\n'
                   b"--xx\r\nContent-Type: application/pgp-encrypted\r\n\r\nVersion: 1\r\n\r\n"
                   b'--xx\r\nContent-Type: application/octet-stream; name="encrypted.asc"\r\n\r\n' + block + b"\r\n--xx--\r\n")


def pgp_inline() -> bytes:
    return KOPF + b"\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n" + _verschluesselt(INHALT) + b"\r\n"


@pytest.mark.parametrize("roh", [pgp_mime(), pgp_inline()], ids=["pgp-mime", "inline"])
def test_entschluesselt_auswerten(roh: bytes) -> None:
    e = pgp.schluessel_laden(ARMORED)
    p = abruf.werte_aus(roh, art="paket", dienst="dhl", entschluessler=e)
    assert p is not None
    assert p["sendung"] == "00340434161094015902" and p["stand"] == "heute" and p["absender"] == "Thalia Bücher GmbH"
    assert p["betreff"] == "Ihre DHL Sendung kommt heute"


def test_unverschluesselt_bleibt() -> None:
    e = pgp.schluessel_laden(ARMORED)
    assert abruf.werte_aus(MAIL_DHL, art="paket", dienst="dhl", entschluessler=e)["sendung"] == "00340434161094015902"


def test_falscher_schluessel() -> None:
    fremd = pgp.schluessel_laden(str(Tsk.generate("Fremd")))
    # nicht entschlüsselbar → wie ohne Schlüssel ausgewertet (nur der Betreff ist lesbar, keine Nummer), kein Absturz
    p = abruf.werte_aus(pgp_mime(), art="paket", dienst="dhl", entschluessler=fremd)
    assert p is None or p["sendung"] == ""
    with pytest.raises(pgp.SchluesselFehler):
        pgp.schluessel_laden("kein Schlüssel")


def test_ohne_schluessel_nicht_abhaken() -> None:
    n = ImapNachbau({201: pgp_mime()})
    cfg = {"server": "127.0.0.1", "port": n.port, "benutzer": "kim@posteo.example", "passwort": "richtig",
           "absender": "ankuendigung@brief.deutschepost.de", "ordner": "INBOX", "tage": 400, "paketdienste": ["dhl"]}
    try:
        neu, erledigt = abruf.abrufen(cfg, set(), set(), sicher=False)
        assert neu == [] and erledigt == set()  # später mit Schlüssel noch einmal lesen
        neu, erledigt = abruf.abrufen({**cfg, "pgp_schluessel": ARMORED}, set(), set(), sicher=False)
    finally:
        n.stop()
    assert [p["sendung"] for p in neu] == ["00340434161094015902"] and erledigt == {"INBOX:201"}
