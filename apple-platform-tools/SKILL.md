---
name: apple-platform-tools
description: "Use when managing Apple apps or macOS host settings."
version: 1.0.0
---

# Apple Platform Tools

Use this class-level skill for Apple-local automation and personal productivity surfaces: Notes, Reminders, iMessage, Find My, and macOS GUI/computer-use. Prefer this umbrella over narrow one-off Apple skills; load the relevant section below.

## When to Use

- **Notes**: create, search, read, append, or organize Apple Notes.
- **Reminders**: create reminders, lists, due dates, completion state, and recurring tasks.
- **iMessage**: inspect or send Messages/iMessage content where a local macOS Messages database or automation bridge is available.
- **Find My**: locate Apple devices/items or people through locally available Find My tooling.
- **macOS computer use**: drive GUI apps through AppleScript, accessibility automation, screenshots, or native macOS control.
- **Mac host storage and hardware**: distinguish physical hardware from reported model identifiers and volume capacity from physical storage before recommending upgrades.
- **macOS app installation**: choose the requested desktop or CLI surface and verify the installed build and runtime. See `references/macos-app-installation.md`.
- **macOS app teardown**: identify the actual installation, remove only verified app-owned artifacts, and check the active system afterward. Use `references/macos-app-teardown.md` for discovery and verification commands. Prefer recoverable Trash over permanent deletion; preserve project repositories, shared dependencies, and other apps' data. Confirm ambiguous ownership or irreversible cleanup separately.

## Operating principles

1. Verify the host is macOS before promising AppleScript, Messages DB access, Notes, Reminders, or Find My automation. On Linux/remote hosts, report the blocker and ask for a macOS runner or exported data.
2. Prefer read-only discovery first: list available accounts/lists/devices/chats before mutating.
3. For side effects (sending messages, modifying reminders/notes, GUI clicks), make the target and content explicit and confirm if there is any ambiguity.
4. Preserve privacy: avoid dumping full message histories or personal locations unless the user explicitly asks.
5. When a desktop client is requested, use the official desktop bundle, not a standalone Web UI substitute. For developer tools that need Node, reuse the global Node and upgrade it when necessary; do not add a per-tool Node runtime or alter runtimes bundled inside signed apps.

## Notes workflow

- Discover folders/accounts first.
- When creating or appending, include title/folder/body and verify by reading back the note metadata or content excerpt.
- For bulk organization, stage a mapping and apply in small batches.

## Reminders workflow

- Resolve list name and due date/timezone.
- Create reminders with title, notes, due date, priority, and recurrence where supported.
- Verify by listing the target list after mutation.

## iMessage workflow

- Resolve contact/chat identity before sending.
- Treat group chats and similarly named contacts as ambiguous.
- Verify delivery only with real tool output; do not infer from command exit status alone if the bridge has asynchronous send state.

## Find My workflow

- Prefer current known location with timestamp and accuracy.
- State staleness clearly; a stale location is not the current location.
- Avoid exposing third-party location details unless the user owns/controls the relevant account data.

## macOS GUI automation workflow

- Use AppleScript/Shortcuts/accessibility automation when app APIs are unavailable.
- When the user asks for Computer Use on macOS, use the native desktop tool. Capture the target first; if the app name fails, resolve the bundle ID and check whether it has a window. When even an existing window yields an empty capture, check whether the console is locked before retrying (`ioreg -n Root -d1`, filter for `CGSSessionScreenIsLocked` without returning the console record). If confirmed locked, ask the user to unlock before GUI input; do not guess coordinates or substitute a config edit for a requested GUI action.
- After actions, verify via screenshot, app state, or resulting file/message/note. For custom-drawn panes with no accessibility controls, capture the app window, use the visible control, and re-capture after each input. If background scrolling leaves the pane unchanged, escalate that scroll to foreground rather than repeating background input blindly.

## macOS storage and upgrade checks

1. For available space, use `diskutil info /System/Volumes/Data` and read APFS container capacity/free space; use `diskutil list internal physical` to show the physical disk and partition layout. System and Data volumes share container free space; do not add their values or confuse the macOS container with the full drive in a dual-boot setup.
2. For a purchase recommendation, compare `sysctl -n hw.model`, `sysctl -n machdep.cpu.brand_string`, and `system_profiler SPNVMeDataType`. If the Apple model conflicts with the actual CPU/GPU or platform manufacturer, treat it as an injected SMBIOS identity, not a shopping model. Confirm the physical SKU from the chassis label or Windows `msinfo32`; corroborate it with the OEM specs rather than inferring it from a disk label or CPU alone.
3. Cross-reference the existing drive’s model for form factor and protocol, then separately verify the exact chassis’s spare slot, generation, clearance and capacity support from the service manual or a reliable teardown. An installed NVMe drive does not prove a second slot is free.
4. For APFS expansion, read `diskutil apfs resizeContainer <container> limits` and check partition order with `diskutil list internal physical` or read-only `gpt -r show <physical-disk>`; an APFS partition can grow only into contiguous free space after it. Shrinking a preceding partition creates space on the wrong side, and a second SSD does not expand the current container. For dual boot, prefer a separate volume for data or migrate macOS to a larger target while preserving the original disk and EFI until both systems boot successfully. Do not repartition or migrate without explicit authorization and a verified backup.

## macOS wired networking workflow

Identify the actual adapter before editing settings; an Ethernet service label can belong to a third-party Wi-Fi driver. Verify carrier and negotiation first, then IP configuration, route and throughput. Static IPv4 cannot bring up carrier, and a working web page reached through a tunnel does not prove direct connectivity. Preserve the active management/default route. See [wired networking](references/wired-networking.md) for checks and rollback.

## macOS remote access workflow

Inspect settings and runtime state read-only first. Separate stored configuration, running services, actual network path, and successful login/control; report only what was verified. Keep a known-good remote access path until its replacement works end to end, and do not expose a desktop listener to the public Internet just to test it. See `references/remote-desktop-networking.md` for RustDesk, Clash split routing, and Tailscale diagnostics.