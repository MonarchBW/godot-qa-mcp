# Godot QA harness (godot-qa-mcp)

Local-first AI QA & playtest toolkit for **Godot 4.7+**. Any MCP client —
OpenCode, Claude Code, Cline, or a local llama.cpp model — can boot your game,
inject input, capture frames, replay bugs, and self-correct, **entirely on your
hardware, for $0/month**.

> **Status: M1 complete — all gates green.** MCP stdio server (`qa_run`,
> `qa_capture`, `qa_apply_patch`, `scene_tree`, `node_props`, `game_state_probe`,
> `script_diagnostics`, `log_tail`), live WebSocket bridge with token-gated
> hello handshake, in-game harness autoload, and a real-Godot E2E test
> (boot demo headless → inspect scene tree, no editor open). M2 tools
> (`input_sim`, `restore`, checkpoints) remain declared-only.

## Why local-first?

- **Zero cost.** No subscriptions, no cloud, no per-seat pricing. Runs on your
  machine with your own model.
- **Token-budgeted tool presets.** 32B–35B local models degrade fast when
  flooded with 50+ JSON tool schemas. Pick a surface size:
  - `core-3` — 3 tools (`qa_run`, `qa_capture`, `qa_apply_patch`) for tiny contexts
  - `compact-10` — 10 tools (default)
  - `qa-full` — ~22 tools (Pro)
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

```bash
uv tool install godot-qa-mcp        # or: pipx install godot-qa-mcp
```

Then wire your MCP client (one-click configs in `src/godot_qa_mcp/local_profiles.py`):

```bash
godot-qa-mcp  # prints the client config for your preset
```

## Verification

```bash
scripts/run_logic_verify.sh    # headless boot + SceneTree tests (must exit 0)
scripts/run_visual_verify.sh    # xvfb capture + pixel-variance > 0 (must exit 0)
pytest                          # protocol/runner/plugin/tool-boundary tests
```

## Free vs Pro

- **Free (MIT):** inspect, run/capture, input sim, diagnostics, `log_tail`,
  checkpoint/restore, compact presets, LSP bridge.
- **Pro (drop-in, separate package):** bug-replay verdict, screenshot-diff
  engine, stress input, GUT runner, mobile QA suite, timeline probes.
  Installs via `godot_qa_mcp.plugins` entry points — the MIT core stays stub-free.

## License

MIT (core). See [LICENSE](LICENSE).