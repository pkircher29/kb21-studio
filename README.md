# KB21 Studio

Reprogram the Inland KB21 USB numpad (VID 320F / PID 5084) and run macros.

- Remap keys stored on the device itself (plain keys).
- Macro keys: the pad sends hidden F13-F24 triggers; the app swallows them and plays a script
  (keys, text, mouse, delays, loops, run program, open URL). 12 macro keys max.
- Run modes: once / repeat while held / toggle. Profiles, tray, start with Windows,
  key tester that tags keystrokes from the pad, press-a-key-to-select.

Protocol was recovered by static analysis of the vendor NT19/NX-19 configurator
(64-byte reports on HID usage page 0xFF1C: cmd 1 begin, 7 read, 9 write, 2 end).

## Run
    pip install hidapi pystray pillow
    python kb21studio.py

`kb21remap.py` is the command-line tool (`dump`, `set INDEX USAGE_HEX`, `restore FILE`).
`backup-original-*.bin` is this pad's factory key table, used by "Factory reset device".
Every write saves a timestamped backup first. Unofficial; use at your own risk.
