# Tray / core file contract (v1, Phase A)

Source of truth for what `dictate.py` (core) and `dictate_tray.pyw` (tray)
exchange. Phase A: the tray observes and launches; the core publishes its
state. No command channel yet (Phase B). Written 2026-12-09 from
`handoffs/2026-12-09_system-architect_dictation-tray-rev3.md` (Rev 3 section 2
+ Rev 3.1 R2) and the code as built.

## Three processes, not two

```text
dictate_tray.pyw    base pythonw.exe (miniforge3), started by the user / Startup shortcut
        |  Popen(DICTATE_LAUNCHER=tray)
        v
venv\Scripts\pythonw.exe  dictate.py     the "redirector": the venv launcher, image = <app>\venv\Scripts\pythonw.exe
        |  CreateProcess                 (heartbeat `ppid`)
        v
miniforge3\pythonw.exe    dictate.py     the "core": owns the mutex, runs the threads, writes the status
                                         (heartbeat `pid`; `home =` in venv\pyvenv.cfg)
```

Both command lines show the venv path (`sys.executable` in the core is the
venv path). Image paths differ, and the tray tells them apart by
`QueryFullProcessImageNameW`. The Popen pid the tray holds is the redirector's;
the core's pid comes only from the status file. Killing only the redirector
leaves the core running; the verified kill therefore targets the core first.

## Files (under the app directory)

| Path | Writer | Reader | Notes |
|---|---|---|---|
| `state/heartbeat.json` | core thread `ctl` (`.tmp` + `os.replace`) | tray | every `STATUS_PERIOD` s (default 2) and on change; judged by pid + creation time |
| `state/heartbeat.json.tmp` | core | nobody | transient |
| `state/mark.trigger` | tray / any script | core `diag-tick` (DIAG=1) | pre-existing mechanism; the core deletes it after reading |
| `state/launch.json` | tray | tray | `{"v":1,"tray_pid","redirector_pid","ts"}`; blocks a second spawn while that redirector lives and `ts` < 90 s |
| `logs/tray.log`, `.1` | tray | user | rotated at tray start when > 1 MB |
| `logs/tray-faulthandler.log` | tray | user | `faulthandler` + uncaught exceptions |
| `logs/marks/tray/<ts>.json` | tray | user | fallback mark artifact (newest 20); the sub-folder name does not match the core's mark pattern, so the core never prunes it |
| `settings.txt` | user | core (`cfg`), tray (own parser, same rules) | tray reads `TRAY_START_DELAY` |
| Mutex `Local\UkrainianVoiceTyping` | core | tray: `OpenMutexW(SYNCHRONIZE)` + immediate `CloseHandle` | pre-existing; created only **after** the heavy imports |
| Mutex `Local\UkrainianVoiceTyping.Tray` | tray | tray | one tray per user session |
| Env `DICTATE_LAUNCHER=tray` | tray (child env) | core -> status `launcher` | empty for `restart_dictate.cmd` / by hand |

Test isolation (tray only; production passes none): `--app-dir DIR`,
`--suffix S` (both mutex names get `.S`), `--core-cmd ARG...` (last option),
`--poll-ms N`, `--grace-s N`, `--no-shell`, `--icon-dpis 96,144,192`.

## Settings (appended to `settings.txt`)

| Key | Default | Read by | Meaning |
|---|---|---|---|
| `STATUS_PERIOD` | `2` | core | seconds between status writes; 0.5..30, invalid -> 2 plus one WARNING |
| `TRAY_START_DELAY` | `20` | tray | seconds after `--autostart` before the core-start decision (without `--autostart` the decision is immediate) |

## `state/heartbeat.json` v1

One JSON object, UTF-8, written with `ensure_ascii=True` (a lone surrogate in a
path or error text cannot break the write). Unknown keys must be ignored; a
missing key means "unknown". Each sub-block is computed in its own `try`
(failure -> that key `null`).

| Key | Type | Meaning |
|---|---|---|
| `v` | int = 1 | changes only on an incompatible change |
| `caps` | list | `[]` in Phase A |
| `seq` | int | +1 per write; freshness = time since `(pid, seq)` last changed on the **tray's** monotonic clock |
| `ts` | float | epoch at write (information only) |
| `period_s` | float | effective `STATUS_PERIOD`; staleness threshold = `max(10, 5 x period_s)` (30 s while `phase=starting` or the model is loading; +15 s after a resume) |
| `pid`, `ppid`, `ctime` | int | core pid, redirector pid, core creation FILETIME (100 ns since 1601) from `GetProcessTimes` |
| `exe`, `app_sha`, `launcher` | str | information; `launcher=="tray"` decides what Exit does |
| `phase` | `starting` / `ready` / `exiting` | `ready` right after `log("ready")` |
| `active`, `stream`, `state_lock_held` | bool | dictation ON, stream open, state lock held (read-only probe) |
| `engine` | object | `kind` (`local`/`stt`/`chat`), `id`, `quant`, `rev`, `state` (`loading`/`ready`/`missing`/`failed`/`cloud`), `error` (<= 200 chars), `source`, `fallback` |
| `diag` | object | `on`, `envelope` |
| `audio` | object | `cb_age_s` = `now - _cb_last` only if ON and DIAG and a callback was seen, else `null`; `cb_stalled_s` = `cb_age_s` when > 2.0; `no_cb_after_open` = ON, DIAG, no callback and `> 3 s` since open |
| `stages` | object | ages (s) or `null`: `segmenter`, `dispatch`, `decode_start`, `decode_end`, `paste_start`, `paste_end`, `watchdog`, `diag_tick`, `callback`; meaningful while ON |
| `threads` | object | bool per worker (`segmenter`, `dispatcher`, `paster`, `watchdog`, `ctl`; `diag_tick`, `mark_writer` are `null` when DIAG=0) |
| `pipeline` | object | `pending`, `decoding_s`, `pasting`, `idle_left_s`, `session`, `phrases` |
| `hook_age_s` | float / null | age of the last double-tap hook event |
| `hotkeys` | object | `toggle` (list), `double_tap`, `lang`, `mark`; filled only after a successful registration |
| `forced_lang` | str | `""` = auto |
| `error` | object | `kind` (`mic`/`paste`/`asr`/null), `age_s`; the core clears it on a successful start and on a successful paste |
| `marks` | object | `written`, `last`, `last_kind`, `last_age_s` |
| `log_fail`, `hb_fail` | int | failed log / status writes |

Writer: sleep 0.5 s; write when `STATUS_PERIOD` elapsed or a watched value
(`active`, `phase`, `engine.state`, `marks.written`, `error.kind`) changed.
`OSError` -> two retries after 50 ms, then skip and `hb_fail += 1`; the log gets
the first failure and every 100th. The thread is separate from
`idle_watchdog` on purpose (negative control A15d: a blocked write there
delayed auto-off by 2 s on the copy).

Reader (tray): open, read all, close at once; parse; on error keep the previous
snapshot; more than 10 s of failures -> "status unreadable"; a read longer than
500 ms is logged. A file whose `pid`/`ctime` is not a live process is ignored
until a different owner writes it.

## Tray states (first match wins)

| State | Rule | Icon |
|---|---|---|
| restarting / stopping | a tray sequence is running | unchanged |
| no core | no live status, no mutex, no young venv process, no spawn < 60 s ago | `ring_grey` |
| starting | no live status and (spawn waiting, or a venv interpreter < 60 s old, or a mutex without status for < 15 s) | `ring_amber` |
| no status | mutex but no live status for >= 15 s | `stripes` |
| unreadable | status unreadable > 10 s | `stripes` |
| unknown | no change for `max(10, 5 x period_s)` s | `stripes` |
| starting / exiting | `phase` | `ring_amber` |
| model missing / failed | `engine.state` | `x_red` / `bang_red` |
| no audio | ON and (`cb_stalled_s` or `no_cb_after_open`) | `bar_orange` |
| error | `error.kind` set, `age_s` < 30 and newer than the last `active` flip the tray saw | `bang_red` |
| loading | `engine.state=loading` | `disc_amber` |
| on / off | `active` | `disc_green` / `disc_grey` |

## Startup race (never spawn a duplicate core)

The core creates its mutex only after its imports, so a starting core is
invisible to `OpenMutexW` for seconds. The tray spawns only when all hold:
mutex absent; no live verified status; no live launch marker; no process whose
image is `<app>\venv\Scripts\python[w].exe` (or its child on
`<home>\python[w].exe` with that parent) was created < 60 s ago; 15 s grace
after a core vanished. Command lines are not read, so a venv script delays a
spawn for up to 60 s. A spawn that still loses the race exits 0 (existing path).

## Verified kill

1. Core pid P, `ctime` C, redirector R = `ppid` from the status.
2. Refuse when P is the tray, C is null, P is gone, P's creation time != C, P's
   image is not `<home>\pythonw.exe|python.exe` (compared with `normcase(realpath())`
   of the long path), or the parent of P (Toolhelp32) != `ppid`.
3. R is killed too only if alive, its image is `<app>\venv\Scripts\python[w].exe`
   and it is not newer than P; otherwise only P.
4. `TerminateProcess(P)`, wait <= 2 s; R still alive 2 s later -> `TerminateProcess(R)`.
5. Wait for `OpenMutexW` to fail, <= 5 s, else a message box.
Exit stops the core only when `launcher=="tray"`; Restart and Exit wait <= 5 s
for `pending==0 and not pasting`.

## Mark

Menu item "Recognition problem" writes `state/mark.trigger` (needs `DIAG=1`).
Confirmed when `marks.written` grows within 5 s. Otherwise the tray writes
`logs/marks/tray/<YYYY-MM-DD_HH-MM-SS>.json` (reason, last status snapshot and
age, `GetLastInputInfo` age, foreground process image, core / redirector
creation time, working set, handle count, power status, last 20 state lines;
no dictated text, no audio) and deletes its unconsumed trigger.

## Core-side fixes shipped in the same change (separate hunks)

- U1: hotkeys are registered by scan code; a name sharing a scan code with an
  already registered one is refused with a WARNING; the `hotkeys:` log line lists
  the codes; `toggle(source)` has a 0.3 s debounce and logs `toggle: <source> -> on|off`
  or `toggle ignored: ...`.
- U2: the DIAG `stages` line ends with `voice_to_paste=<s>` (last voiced block ->
  paste end); existing fields keep their order.

## Limits

Phase A has no command channel: Dictation on/off and Debug level are greyed
menu entries. The tray was exercised against stub cores in a test app
directory; the real notification icon and menu are checked by the user
(checklist A21).
