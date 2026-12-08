"""Where Booth's code, tools, models and data live.

In a source checkout everything is in the repo: the Nix runtime in result/, models in
models/, projects and profiles in projects/ and profiles/. The standalone Booth.app points
these elsewhere through the environment: BOOTH_HOME for your data (~/Documents/Booth),
BOOTH_BIN for its bundled tools, BOOTH_MODELS for the whisper models
(~/Library/Application Support/Booth/models).
"""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HOME = os.environ.get("BOOTH_HOME") or ROOT
BIN = os.environ.get("BOOTH_BIN") or os.path.join(ROOT, "result", "bin")
MODELS = os.environ.get("BOOTH_MODELS") or os.path.join(HOME, "models")
PROJECTS = os.path.join(HOME, "projects")
PROFILES = os.path.join(HOME, "profiles")
