"""Gemeinsame Ablage der Apps (ab 1.11): Archivstand je Sendung/Brief und gelernte Absender-Regeln.

Beides wird zwischen den Geräten abgeglichen – je Eintrag gewinnt der neuere (Feld „zeit“, ms).
Keine Bilder, nur IDs, Sendungsnummern und Text-Regeln (Name, Kategorie, Stichwörter, PLZ, Postfach).
"""

from __future__ import annotations

import json
import os
import re
import time
import uuid

ARCHIV_HALTEN = 400 * 86400_000   # Archivstände so lange merken
WEG_HALTEN = 90 * 86400_000       # gelöschte Regeln so lange als „gelöscht“ merken (damit sie nicht zurückkommen)
HOECHSTENS = 5000


def _id(k) -> str:
    k = str(k or "")
    return k if re.fullmatch(r"[A-Za-z0-9:_.\-]{1,80}", k) else ""


def _liste(w, laenge: int = 40, anzahl: int = 12) -> list[str]:
    return [str(x)[:laenge] for x in w[:anzahl]] if isinstance(w, list) else []


def archiv_eintrag(w) -> dict | None:
    """{"archiv": bool, "zeit": ms, "nummer"?: str} prüfen"""
    if not isinstance(w, dict) or not isinstance(w.get("zeit"), (int, float)):
        return None
    e = {"archiv": bool(w.get("archiv")), "zeit": int(w["zeit"])}
    nummer = re.sub(r"\s", "", str(w.get("nummer") or "")).upper()[:40]
    if nummer:
        e["nummer"] = nummer
    return e


def regel(w) -> dict | None:
    """Absender-Regel prüfen; {"geloescht": true} ist eine gelöschte Regel"""
    if not isinstance(w, dict) or not isinstance(w.get("zeit"), (int, float)):
        return None
    if w.get("geloescht"):
        return {"geloescht": True, "zeit": int(w["zeit"])}
    name = " ".join(str(w.get("name") or "").split())[:100]
    if not name:
        return None
    return {"name": name, "kategorie": str(w.get("kategorie") or "")[:30], "woerter": _liste(w.get("woerter")),
            "plz": _liste(w.get("plz"), 5), "postfach": _liste(w.get("postfach"), 12), "zeit": int(w["zeit"])}


def zusammenfuehren(alt: dict, neu: dict, pruefen) -> dict:
    """Je ID gewinnt der neuere Eintrag"""
    erg = dict(alt)
    for k, w in (neu or {}).items() if isinstance(neu, dict) else []:
        k, e = _id(k), pruefen(w)
        if k and e and (k not in erg or e["zeit"] >= erg[k]["zeit"]):
            erg[k] = e
    return erg


class Ablage:
    """Liegt als ablage.json im Ordner der Integration (gilt für alle Postfächer)."""

    def __init__(self, ordner: str) -> None:
        self.ordner = ordner
        self.daten: dict = {"archiv": {}, "regeln": {}}

    def laden(self) -> None:
        try:
            with open(os.path.join(self.ordner, "ablage.json"), encoding="utf-8") as f:
                d = json.load(f)
            self.daten = {"archiv": d.get("archiv") or {}, "regeln": d.get("regeln") or {}}
        except (OSError, ValueError, AttributeError):
            pass

    def speichern(self) -> None:
        os.makedirs(self.ordner, exist_ok=True)
        tmp = os.path.join(self.ordner, f"ablage.json.{uuid.uuid4().hex}.neu")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.daten, f, ensure_ascii=False)
        os.replace(tmp, os.path.join(self.ordner, "ablage.json"))

    def uebernehmen(self, archiv=None, regeln=None, jetzt: int | None = None) -> None:
        jetzt = jetzt or int(time.time() * 1000)
        a = zusammenfuehren(self.daten["archiv"], archiv, archiv_eintrag)
        r = zusammenfuehren(self.daten["regeln"], regeln, regel)
        a = {k: v for k, v in a.items() if jetzt - v["zeit"] < ARCHIV_HALTEN}
        self.daten = {
            "archiv": dict(sorted(a.items(), key=lambda kv: -kv[1]["zeit"])[:HOECHSTENS]),
            "regeln": {k: v for k, v in r.items() if not v.get("geloescht") or jetzt - v["zeit"] < WEG_HALTEN},
        }

    def archiviert(self, b: dict) -> bool:
        """Liegt diese Sendung bzw. dieser Brief im Archiv (ID oder gleiche Sendungsnummer)?"""
        a = self.daten["archiv"]
        e = a.get(b.get("id", ""))
        if e is not None:
            return e["archiv"]
        nummer = str(b.get("sendung") or "").upper()
        return bool(nummer) and nummer in self.nummern()

    def nummern(self) -> set[str]:
        return {e["nummer"] for e in self.daten["archiv"].values() if e["archiv"] and e.get("nummer")}
