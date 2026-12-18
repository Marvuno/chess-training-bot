"""Check your Gemini key and models. Run from the project folder:
    .venv\\Scripts\\python.exe scripts\\check_gemini.py

It lists the Flash models your key can use and sends one tiny request to the
models the coach uses, printing exactly what Google answers.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from chess_trainer import config  # noqa: E402,F401  (loads .env)
import requests  # noqa: E402

API = "https://generativelanguage.googleapis.com/v1beta"
key = os.getenv("GEMINI_API_KEY", "").strip()
if not key:
    sys.exit("No GEMINI_API_KEY in .env")
print(f"Key found ({key[:4]}...{key[-4:]}, {len(key)} characters)\n")

r = requests.get(f"{API}/models", params={"pageSize": 200}, headers={"x-goog-api-key": key}, timeout=20)
print(f"List models: HTTP {r.status_code}")
if r.status_code != 200:
    sys.exit(r.text[:500])
flash = [m["name"].split("/")[-1] for m in r.json().get("models", [])
         if "flash" in m["name"] and "generateContent" in (m.get("supportedGenerationMethods") or [])]
print("Flash models for your key:", ", ".join(flash) or "none", "\n")

tests = [os.getenv("GEMINI_MODEL", "gemini-flash-latest"),
         os.getenv("GEMINI_LITE_MODEL", "gemini-flash-lite-latest")]
tests += [m for m in flash if m.endswith("-flash") or m.endswith("-flash-lite")][:4]
for model in dict.fromkeys(tests):
    body = {"contents": [{"role": "user", "parts": [{"text": 'Reply with JSON {"ok": true}'}]}],
            "generationConfig": {"responseMimeType": "application/json"}}
    try:
        r = requests.post(f"{API}/models/{model}:generateContent", json=body,
                          headers={"x-goog-api-key": key}, timeout=60)
        note = "OK" if r.status_code == 200 else r.text.replace("\n", " ")[:220]
        print(f"{model:32s} HTTP {r.status_code}  {note}")
    except requests.RequestException as e:
        print(f"{model:32s} failed: {e}")
print("\nSend this output to Claude if the coach still fails.")
