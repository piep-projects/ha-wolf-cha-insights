"""Tests laufen ohne Add-on-Umgebung: Module aus wolf_cha_insights/app importieren,
Optionen aus einer nicht vorhandenen Datei (= Standardwerte)."""
import os
import sys

os.environ.setdefault("WOLF_OPTIONS", os.path.join(os.path.dirname(__file__), "keine_optionen.json"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "wolf_cha_insights", "app"))
