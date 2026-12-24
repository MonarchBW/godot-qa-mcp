# Godot QA harness (godot-qa-mcp)

Local-first AI QA & playtest toolkit for **Godot 4.7+**. Any MCP client —
OpenCode, Claude Code, Cline, or a local llama.cpp model — can boot your game,
inject input, capture frames, replay bugs, and self-correct, **entirely on your
hardware, for $0/month**.

> **Status: core published — `godot-qa-mcp` 0.1.0 is live on PyPI; all 11 Pro
> engines shipped, all gates green.** The MIT core ships the MCP stdio server
> (`qa_run`, `qa_capture`, `qa_apply_patch`,
> `scene_tree`, `node_props`, `game_state_probe`, `script_diagnostics`,
> `log_tail`, `input_sim`, `project_info`, `checkpoint_list`, `restore`), the
> live WebSocket bridge, and the in-game harness with frame-indexed input
> replay — including deterministic touch event kinds (`touch_start` /
> `touch_end` / `touch_drag`) through the same tick queue. The **Pro drop-in**
> (separate package, `godot_qa_mcp.plugins` entry point) ships all 11 engines:
> `screenshot_diff_engine` (pure-Python PNG diff), `bug_replay_verdict`
> (signature-vs-observation verdict), `stress_input` (seeded bounded input
> storm with crash detection), `gut_runner` (token-budgeted GUT verdicts with
> false-green trap detection), the mobile QA suite (`mobile_touch` gestures,
> `safe_area`, `portrait_check`), `timeline_probes` (bounded property/signal
> sampling over a tick window), `history_diff` (offline checkpoint diff),
> `render_tick_capture` (render-tick-synced visual capture), and
> `frame_tick_inject` (targeted single-shot input at a precise physics tick),
> plus a runtime overlay (`capture_burst`, `pro_overlay_status`,
> `mobile_display`, `timeline_probes`, `render_tick_capture`,
> `frame_tick_inject`) registered through the harness's generic extension
> point. `scripts/package_pro.sh` proves both install paths end-to-end in
> clean environments.

![Demo](docs/demo.gif)

## Why local-first?

- **Zero cost.** No subscriptions, no cloud, no per-seat pricing. Runs on your
  machine with your own model.
- **Token-budgeted tool presets.** 32B–35B local models degrade fast when
  flooded with 50+ JSON tool schemas. Pick a surface size:
  - `core-3` — 3 tools (`qa_run`, `qa_capture`, `qa_apply_patch`) for tiny contexts
  - `compact-10` — 10 tools (default)
  - `qa-full` — 23 tools (12 core + 11 Pro)
- **Deterministic QA.** Games run under `--fixed-fps 60`; inputs are recorded as
  frame-indexed events, so replays reproduce exactly.
- **No screenshot trap.** Two runner modes: `logic` (true headless, fast, CI)
  and `visual` (xvfb + software renderer, real frames). Capture only ever runs
  in visual mode, and frames are verified non-black by pixel variance.

## Architecture

```
AI client (MCP stdio)
   │
godot-qa-mcp server (Python 3.11+)
   │  WebSocket ws://127.0.0.1:7420 (localhost-only, per-session token)
   ├── role "editor"  → Godot EditorPlugin (optional)
   └── role "runtime" → qa_harness autoload inside the game under test
                         (server spawns the game directly; no editor needed)
```

Tokens are handed off via environment variables only (`GODOT_QA_PORT`,
`GODOT_QA_TOKEN`) — never written to disk, never in `project.godot`.

## Install

The core is on PyPI — one command:

```bash
uv tool install godot-qa-mcp          # or: pipx install godot-qa-mcp / pip install godot-qa-mcp
```

Or run it without installing at all:

```bash
uvx godot-qa-mcp --emit-config opencode
```

Offline/manual fallback: install from the release wheel
(`uv tool install ./godot_qa_mcp-0.1.0-py3-none-any.whl`).

Then wire your MCP client — one-click configs live in `local_profiles.py`
and the CLI prints them:

```bash
godot-qa-mcp --emit-config opencode   # or: cline
GODOT_QA_PRESET=core-3 godot-qa-mcp --emit-config opencode  # tiny-model surface
```

Bare `godot-qa-mcp` serves the active preset over stdio (what MCP clients spawn).

### Pro drop-in (optional)

```bash
# core from PyPI + Pro wheel from the itch.io EA bundle (Pro stays itch-only)
uv tool install godot-qa-mcp --with ./godot_qa_mcp_pro-0.1.0-py3-none-any.whl
# or pip into one venv: pip install godot-qa-mcp <pro.whl>
# fully offline: both wheels from the EA bundle
uv tool install ./godot_qa_mcp-0.1.0-py3-none-any.whl --with ./godot_qa_mcp_pro-0.1.0-py3-none-any.whl
```

The wheel auto-registers Pro tools via the `godot_qa_mcp.plugins` entry point —
no core edits, no DRM. The Godot-side runtime overlay ships as a zip: extract
`addon/` into your project and add the autoload
`QAProOverlay="*res://qa_harness/pro/overlay.gd"` (after `QAHarness`).
Maintainers assemble + smoke-test both paths with `scripts/package_pro.sh`.

## Verification

```bash
scripts/run_logic_verify.sh    # headless boot + SceneTree tests (must exit 0)
scripts/run_visual_verify.sh    # xvfb capture + pixel-variance > 0 (must exit 0)
scripts/package_pro.sh          # Pro wheel + overlay dual smoke (must exit 0)
pytest                          # protocol/runner/plugin/tool-boundary tests
```

## Releasing

The core ships to PyPI via OIDC trusted publishing — no API token secret.
A `v*` tag triggers `.github/workflows/publish.yml`, which builds fresh
artifacts with `uv` and publishes behind the required-reviewer `pypi`
GitHub environment (a human approves each release before the OIDC token
is minted). Dry runs go to TestPyPI only via manual dispatch of
`.github/workflows/publish-testpypi.yml` (`skip-existing`, never
tag-triggered). Trusted publishing is configured on pypi.org; `0.1.0`
went live via OIDC on 2026-12-24 (tag `v0.1.0` @ `0c5cd43`).

## Free vs Pro

- **Free (MIT):** inspect, run/capture, input sim, diagnostics, `log_tail`,
  checkpoint/restore, compact presets, LSP bridge.
- **Pro (drop-in, separate package):** screenshot-diff engine, bug-replay
  verdict, stress input, GUT runner, mobile QA suite (`mobile_touch` /
  `safe_area` / `portrait_check`), timeline probes, history diff,
  render-tick capture, frame-tick inject (11 engines total).
  Installs via `godot_qa_mcp.plugins` entry points — the MIT core stays stub-free.
  The boundary is machine-verified: an isolated test builds a fake installed
  distribution and proves the real `importlib.metadata` discovery path works
  with zero Pro files in this repo (and that qa-full fails loudly without Pro).

## License

MIT (core). See [LICENSE](LICENSE).