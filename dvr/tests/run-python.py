#!/usr/bin/env python3
"""Run device-independent Python tests without third-party payloads."""
from pathlib import Path
import subprocess
import sys
root=Path(__file__).resolve().parents[1]
for folder in ('source/frontend','source/tuner-manager','tests'):
    subprocess.run([sys.executable,'-B','-m','unittest','discover','-s',str(root/folder),'-p','test*.py','-q'],check=True)
subprocess.run([sys.executable,'-B',str(root/'source/tuner-manager/sweep.py'),'--self-test'],check=True)
