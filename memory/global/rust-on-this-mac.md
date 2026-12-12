---
name: rust-on-this-mac
description: "rustup is Homebrew's, at /opt/homebrew/opt/rustup/bin and off PATH; C++ crates need brew's cmake; there is no ~/.cargo/bin; Unix socket paths stop at 104 bytes, too short for the session scratchpad; a second checkout that shares `target` overwrites the first checkout's workspace build units"
metadata:
  node_type: memory
  type: reference
  originSessionId: 0d2ce915-f79b-428c-a233-1ad492e211df
  modified: 2026-12-12T07:04:30.000Z
---

Rust on Derek's Mac comes from Homebrew's rustup, at `/opt/homebrew/opt/rustup/bin`, which no shell has on `PATH`. Building needs `export PATH=/opt/homebrew/opt/rustup/bin:/opt/homebrew/bin:$PATH` first. There is no `~/.cargo/bin`.

Cargo hashes the profile into each artifact's name, so a crate built at two opt-levels keeps both in the shared `target` directory and switching back rebuilds nothing. `cargo --config 'profile.release.package.<pkg>.opt-level=0' build ...` builds the same binary byte for byte as the `[profile.release.package.<pkg>]` override in `Cargo.toml` (2026-11-05).

A second checkout of one workspace (a `git worktree`) built with `CARGO_TARGET_DIR` set to the first checkout's `target` reuses every compiled third-party crate: bomcad's `cargo build --release -p bomcad-ffi` took 52 s that way on 2026-12-12, while the shared checkout's own in-flight edits did not compile. Cargo names a workspace member's build unit from its path inside the workspace, not its absolute path, so that build overwrote the first checkout's units for all 21 member units in place (`target/release/build/<member>/<hash>/`) and replaced the uplifted `target/release/libbomcad_ffi.a`. The units' dep-info lists sources by workspace-relative path. Agent reasoning, not tested: the first checkout's next build compares its own files' mtimes with those units, so it would skip a member whose in-flight edits are older than the borrowed build and link the other checkout's code. After such a build, delete each unit it wrote (`find target/<profile>/build -type f -newermt <build start>`, then remove those `<member>/<hash>` folders); the uplifted library it replaced cannot be put back.

Crates that compile C++ with CMake need Homebrew's CMake (`/opt/homebrew/bin/cmake`, installed on 2026-10-31), so include `/opt/homebrew/bin` on `PATH` alongside rustup.

A Unix socket path on macOS stops at 104 bytes ("path must be shorter than SUN_LEN"). A session scratchpad path under `/private/tmp/claude-501/` runs past 120 characters, so a daemon's socket can't live there; a short path under `/tmp` can.

The scratchpad also empties on a reboot ([[disk-on-this-mac]]), so a watcher script or worktree kept there is gone after one.
