"""
config.py — Chargement unique de config.json pour CyberForge.
Les chemins sont relatifs au dossier du projet, pas au dossier depuis
lequel l'application est lancée.
"""

import json
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

with open(BASE_DIR / "config.json", "r", encoding="utf-8") as f:
    CONFIG = json.load(f)
