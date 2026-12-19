"""PGP-verschlüsselte Mails entschlüsseln (z. B. Posteo-Eingangsverschlüsselung, PGP/MIME oder inline).

Absender, Betreff und Datum stehen bei Posteo unverschlüsselt im Kopf – darum sucht die Integration wie immer nur nach den
gewählten Absendern (DHL, Amazon …) und entschlüsselt ausschließlich deren Mails. Alles andere bleibt unberührt.
Ohne Home-Assistant-Abhängigkeiten (testbar). pysequoia wird erst bei Bedarf geladen.
"""

from __future__ import annotations

import email
import email.policy
import re
from email.message import EmailMessage

ANFANG = "-----BEGIN PGP MESSAGE-----"
ENDE = "-----END PGP MESSAGE-----"


class SchluesselFehler(Exception):
    """Privater Schlüssel oder Passwort passen nicht."""


def schluessel_laden(armored: str, passwort: str = ""):
    """Privaten Schlüssel (ASCII, „-----BEGIN PGP PRIVATE KEY BLOCK-----“) laden und zum Entschlüsseln bereitmachen."""
    from pysequoia import Tsk  # noqa: PLC0415 – nur, wer PGP nutzt, braucht die Bibliothek

    try:
        tsk = Tsk.from_bytes(armored.strip().encode())
        return tsk.decryptor(passwort) if passwort else tsk.decryptor()
    except Exception as e:  # noqa: BLE001 – pysequoia wirft allgemeine Fehler
        raise SchluesselFehler(str(e)) from e


def _pgp_block(msg: EmailMessage) -> bytes | None:
    """Der verschlüsselte Block: PGP/MIME (multipart/encrypted) oder inline in einem Textteil."""
    if msg.get_content_type() == "multipart/encrypted":
        for teil in msg.iter_parts():
            if teil.get_content_type() == "application/octet-stream":
                return teil.get_payload(decode=True)
    for teil in msg.walk():
        if teil.is_multipart() or teil.get_content_maintype() != "text":
            continue
        try:
            text = teil.get_content()
        except (LookupError, KeyError):
            continue
        a = text.find(ANFANG)
        e = text.find(ENDE, a)
        if a >= 0 and e > a:
            return text[a : e + len(ENDE)].encode()
    return None


def ist_verschluesselt(msg: EmailMessage) -> bool:
    return _pgp_block(msg) is not None


def entschluesseln(msg: EmailMessage, entschluessler) -> EmailMessage:
    """Entschlüsselte Mail mit dem Kopf der äußeren (Absender, Betreff, Datum, Empfänger) – unverschlüsselte bleibt, wie sie ist.
    Klappt es nicht (falscher Schlüssel), kommt die Mail unverändert zurück."""
    block = _pgp_block(msg)
    if block is None or entschluessler is None:
        return msg
    from pysequoia import decrypt  # noqa: PLC0415

    try:
        klar = decrypt(decryptor=entschluessler, bytes=block).bytes
    except Exception:  # noqa: BLE001 – nicht für diesen Schlüssel o. Ä.: so auswerten, wie sie ist
        return msg
    if msg.get_content_type() == "multipart/encrypted":
        # PGP/MIME: drinnen steckt ein ganzer MIME-Teil (mit eigenem Content-Type), der äußere Kopf kommt dazu
        innen = email.message_from_bytes(klar, policy=email.policy.default)
    else:
        innen = EmailMessage(policy=email.policy.default)
        text = klar.decode("utf-8", "replace")
        innen.set_content(text, subtype="html" if re.search(r"<(html|body|p|div|br|table|b|a)\b", text[:5000], re.I) else "plain")
    for k in ("Message-ID", "Date", "From", "To", "Delivered-To", "Subject"):
        if msg.get(k) is not None and innen.get(k) is None:
            innen[k] = str(msg.get(k))
    return innen
