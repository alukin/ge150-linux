<p align="center"><img src="docs/logo.svg" alt="GE150Plus" width="560"></p>

# GE150Plus

[Original Spanish README](README.es.md) · [Upstream GE150 Editor README](https://github.com/wh01s17/ge150-linux/blob/main/README.md)

GE150Plus brings two multi-effects pedals into one open-source Linux editor. Run `ge150plus` and select your pedal’s tab.

| Supported pedal | Connection | What you can do |
| --- | --- | --- |
| **[Sonicake Pocket Master](#pocket-master)** | USB MIDI or Bluetooth MIDI | Browse all 100 presets, turn knobs live, swap effect models, drag movable blocks into signal-chain order, and ask the AI assistant for tone changes. Use USB to save or restore presets. |
| **[Mooer GE150](#ge150)** | USB | Edit all 200 presets, assign the expression pedal, load cabinet IRs, and use the AI assistant. The GE150 also has a command-line interface, `ge150ctl`. |

Both pedals support offline preset editing. The GE150 USB implementation was developed by reverse-engineering *Mooer Studio for GE150* for Windows. The [project plan](plan.md) describes the protocol, architecture, and roadmap.

The GE150 implementation has been [verified on hardware running firmware V1.3.8](docs/verificacion-hardware.md). Back up your presets before making extensive changes. See the [changelog](CHANGELOG.md) for release notes and the [publishing guide](PUBLISH.md) for release instructions.

<p align="center"><img src="docs/img/efectos.png" alt="Effects tab with the AI tone assistant open" width="900"></p>

## Contents

- [Features](#features)
- [Installation](#installation)
  - [Install with pipx](#install-with-pipx)
  - [Install in a virtual environment](#install-in-a-virtual-environment)
  - [Arch Linux package](#arch-linux-package)
  - [GE150 access without root](#ge150-access-without-root)
  - [Desktop shortcuts](#desktop-shortcuts)
  - [Development installation](#development-installation)
- [Updating](#updating)
- [Uninstalling](#uninstalling)
- [Graphical editor](#graphical-editor)
  - [Pocket Master](#pocket-master)
  - [GE150](#ge150)
- [Command line](#command-line)
- [AI tone assistant](#ai-tone-assistant)
  - [Your guitars](#your-guitars)
  - [Using the GE150 as an MCP server](#using-the-ge150-as-an-mcp-server)
- [TONE3000 cabinets](#tone3000-cabinets)
- [Development](#development)
- [License](#license)

## Features

Each pedal has its own tab. You can browse presets and edit sounds offline, and create Linux desktop shortcuts on first launch.

### Sonicake Pocket Master features

- Connect over USB MIDI or Bluetooth MIDI. Browse all 100 presets and click one to load it.
- Turn a knob to hear the change as you play. Enable or bypass effects, or swap the model in a block, such as replacing a compressor in FX2 with a Flanger.
- Drag NR, FX1, FX2, DLY, or RVB to a new position in the illustrated signal chain. DRV, AMP, IR, and EQ stay together in that order.
- Ask Claude Code or Codex for a tone change, such as “put a Flanger in FX2 before the amp.” Review the proposed model and chain order before applying them.
- Back up all 50 user presets as a ZIP of `.prst` files over USB or Bluetooth. Use USB to save the active sound to its user slot or restore a preset from a file or backup.

### Mooer GE150 features

- Browse the GE150's 200 presets, inspect the active preset's models and parameters, and read user impulse responses (IRs) and expression pedal settings.
- Edit effects live. Enable or bypass modules, change models, and adjust their parameters. The editor follows footswitch and knob changes made on the GE150 itself.
- Save, rename, copy, or drag GE150 presets into a new order, with automatic backups.
- Edit INPUT LEVEL, SCREEN, CAB SIM THRU, OTG LEVEL, and drum machine settings.
- Assign the expression pedal to an effect parameter or to volume from the signal chain.
- Import and export presets in Mooer's `.mo` format. Back up or restore the entire GE150 in its native `.mbf` format.
- Load WAV impulse responses into user slots CAB 27–36, delete them, or export them as WAV files.
- Ask Claude Code or Codex to shape a tone. Use the GE150 **Assistant** tab to audition proposed bulk preset edits before applying them. The editor creates a backup first.
- Keep guitar profiles and AI conversation history, and load cabinet IRs from TONE3000.
- Run automatic checks against a connected GE150 with `ge150ctl hw-check`.

## Installation

You need Linux and Python 3.11 or later. The commands below install **this fork** from the compact branch. Installing from Git requires Git on the machine.

### Install with pipx

[pipx](https://pipx.pypa.io/) gives the editor its own environment, including on distributions that restrict system-wide pip installs.

```bash
sudo pacman -S python-pipx     # Arch Linux
# On Debian or Ubuntu: sudo apt install pipx
pipx install 'ge150plus[gui,usb,pocket,bluetooth,ai] @ git+https://github.com/alukin/ge150-linux.git@dual-pedal-editor-compact'
pipx ensurepath               # Open a new terminal afterward
```

Run `ge150plus` to open the editor. On first launch it offers to create [desktop shortcuts](#desktop-shortcuts). The package also installs the GE150 command-line tool (`ge150ctl`) and MCP server (`ge150-mcp`).

Choose the extras you need. `gui` installs PySide6, `usb` adds PyUSB, `pocket` adds ALSA MIDI support, `bluetooth` adds wireless MIDI support, and `ai` installs the MCP SDK. For a CLI-only installation, omit the GUI extras. The embedded TONE3000 catalog uses Qt WebEngine (`qt6-webengine` on Arch). If WebEngine is unavailable, the catalog opens in your browser.

### Install in a virtual environment

```bash
python3 -m venv ~/.local/share/ge150plus-venv
~/.local/share/ge150plus-venv/bin/pip install 'ge150plus[gui,usb,pocket,bluetooth,ai] @ git+https://github.com/alukin/ge150-linux.git@dual-pedal-editor-compact'
~/.local/share/ge150plus-venv/bin/ge150plus
```

You can also add the environment's `bin` directory to your PATH.

### Arch Linux package

The Arch package installs the udev rule, application menu entry, and icon.

```bash
git clone --branch dual-pedal-editor-compact https://github.com/alukin/ge150-linux.git
cd ge150-linux/packaging
makepkg -si
```

### GE150 access without root

If you installed with pip or pipx, install the udev rule once, then unplug and reconnect the GE150. The Arch package installs this rule for you.

```bash
curl -fsSL https://raw.githubusercontent.com/alukin/ge150-linux/dual-pedal-editor-compact/udev/70-mooer-ge150.rules \
  | sudo tee /etc/udev/rules.d/70-mooer-ge150.rules
sudo udevadm control --reload && sudo udevadm trigger
```

Run `ge150ctl probe`. It should display `MOOER_GE150` and the firmware version.

### Desktop shortcuts

For pip and pipx installs, the first launch offers shortcuts appropriate to your desktop:

- An application menu entry at `~/.local/share/applications/ge150plus.desktop` and its icon. GNOME, KDE Plasma, Xfce, Cinnamon, MATE, LXQt, Budgie, and launchers such as rofi, wofi, and fuzzel can use it.
- A trusted desktop icon on desktops that display icons, including KDE Plasma, Xfce, Cinnamon, MATE, LXQt, LXDE, Budgie, and Deepin. The editor skips this icon if your desktop directory is your home directory.

Use the **File** menu to create or remove shortcuts later. GE150Plus detects the menu entry provided by the Arch package.

### Development installation

```bash
git clone --branch dual-pedal-editor-compact https://github.com/alukin/ge150-linux.git
cd ge150-linux
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -e '.[gui,usb,pocket,bluetooth,ai,dev]'
```

The virtual environment can reuse system packages such as PySide6 and PyUSB.

## Updating

| Installation | How to update |
|---|---|
| pipx | Run `pipx upgrade ge150plus`. |
| Virtual environment | Rerun the virtual environment's pip install command above with `--upgrade`. |
| Arch package | Run `git pull` in your clone, then `makepkg -si` in `packaging/`. |
| Development checkout | Run `git pull`. An editable install picks up source changes directly. |

See the [changelog](CHANGELOG.md) for release notes. Updating preserves presets on the pedal and local data in your home directory.

## Uninstalling

1. Remove any shortcuts from the **File** menu before uninstalling, or remove them manually in step 4. Choose the command for your installation:

   ```bash
   pipx uninstall ge150plus                  # pipx
   rm -rf ~/.local/share/ge150plus-venv      # Virtual environment created above
   sudo pacman -Rns ge150plus-git            # Arch package, including udev rule and menu entry
   ```

2. If you registered the MCP server using `ge150ctl mcp-install`, remove it from the clients you use:

   ```bash
   claude mcp remove --scope user ge150
   codex mcp remove ge150
   ```

3. If you installed the udev rule manually, remove it with:

   ```bash
   sudo rm /etc/udev/rules.d/70-mooer-ge150.rules && sudo udevadm control --reload
   ```

4. Remove any remaining menu entry, icon, or desktop shortcut:

   ```bash
   rm -f ~/.local/share/applications/ge150plus.desktop ~/.local/share/icons/hicolor/scalable/apps/ge150plus.svg
   rm -f "$(xdg-user-dir DESKTOP)/ge150plus.desktop"
   ```

5. Uninstalling preserves user data for a future installation. To delete that data as well, run the command below. **This deletes automatic pedal backups, AI conversations, and guitar profiles.** These directories are shared with GE150 Editor.

   ```bash
   rm -rf ~/.config/ge150 ~/.local/share/ge150 ~/.cache/ge150
   ```

## Graphical editor

```bash
ge150plus                # Open with a pedal connected
ge150plus --sim          # Use the GE150 simulator without hardware
ge150plus --language en  # Use English for menus and the preset editor
```

### Pocket Master

The **Pocket Master** tab shows all 100 presets and the active signal chain. Search for a preset and click it, or select **Load preset**. The editor asks before switching away from unsaved changes. Click a supported module to adjust its knobs live, select a different effect model, or toggle its LED to enable or bypass it. Drag a movable tile earlier or later in the chain.

**Save active preset** writes the live sound to its user slot. **Back up user presets** exports all 50 user slots as a ZIP of `.prst` files. To restore a preset, select the destination slot and open a `.prst` file or backup ZIP. From a ZIP, the editor takes the preset for the selected slot. Before overwriting, it backs up the previous preset under `~/.local/share/ge150/pocket-master/backups/`, or the equivalent location under `XDG_DATA_HOME`. These backups contain presets. IR slots and amp captures are managed separately.

Preset browsing and editing work offline and can be used with the GE150 disconnected. USB MIDI requires `libasound`, access to the ALSA sequencer (`/dev/snd/seq`), and the `pocket` extra. In a source checkout, install it with `pip install '.[gui,pocket]'` in the editor's environment.

For wireless MIDI, install `pip install '.[gui,pocket,bluetooth]'` from the checkout, enable Bluetooth on the pedal, then select **Bluetooth** in the tab. The editor looks for **Pocket Master BLE** and uses the connection to browse presets, edit live sounds, and create backups. Use **Read pedal again** to reconnect and reread the active preset. Select **USB** to save to a slot or restore one.

### GE150

- The **Effects** tab shows the signal chain from IN to OUT. Each tile shows the gear, model, and on/off LED. Click a tile to open the module.
- Click a preset in the left-hand list to load it. To move a preset, drag it to its new position. The intervening presets shift by one slot. The editor asks for confirmation, makes a full backup, and displays progress while rewriting the slots.
- Each module page has a large gear photo or illustration, a model gallery, and parameter knobs. Drag a knob, use the mouse wheel or arrow keys, or double-click to enter a value.
- In the cabinet module, drag the microphone in front of the speaker to change CENTER and DISTANCE.
- The **EXP** tile sits at the end of the chain. An EXP badge marks the effect it controls. Assign the expression pedal to volume with minimum and maximum levels, to a parameter of an enabled effect or a newly selected model, or to nothing. There is also a wah shortcut. The side view shows the pedal tilt when the GE150 reports its position.
  - Save the preset to activate a new assignment. The EXP page has a Save button.
  - A parameter follows the expression pedal while assigned. Removing the assignment on this page restores its previous value.
  - The GE150 reports pedal position through the controlled effect parameter. Volume mode provides no position feedback.
  - The toe switch toggles parameter control, and the editor follows it.
  - Calibrate on the pedal under **EXP → CALIBRATE**. USB does not expose calibration control or readback.

<p align="center"><img src="docs/img/exp.png" alt="Expression pedal page controlling the POSITION of a CRY WAH" width="900"></p>

- Gear illustrations reflect the original equipment's colors, grille, and knobs. To use your own photo, place `<id>.jpg`, `<id>.png`, or `<id>.webp` in `~/.local/share/ge150/photos/`. Gear IDs are in [gear.json](src/ge150/data/gear.json).
- Open the **TONE3000** tab to browse cabinet IRs. Select one to see its image, author, license, description, files, destination slot, and the **Add to pedal** action. The web catalog and descriptions come from [TONE3000](https://www.tone3000.com).
- Open **✦ AI** with **Ctrl+K** to ask Claude or Codex for a sound.
- **Help → About** shows the version, author, license, credits, data locations, and system information for bug reports.
- On large displays, including 4K and 1440p, the editor scales up when the system does not. Choose **View → Interface size** to override the size after restarting. An explicit `QT_SCALE_FACTOR` takes precedence.

The English interface covers the main editor, effect chain, expression pedal, settings, user IRs, information dialogs, AI assistant, and TONE3000 controls.

## Command line

The following examples use the GE150:

```bash
ge150ctl probe                         # Device name and firmware version
ge150ctl presets                       # All 200 preset names
ge150ctl current                       # Decoded active preset
ge150ctl snapshot --out ge150.json     # Capture all readable state before writing
ge150ctl models delay                  # List models without a connected pedal

ge150ctl set reverb level 40           # Live edit
ge150ctl off mod                       # Bypass modulation
ge150ctl on mod                        # Enable modulation
ge150ctl type amp "65 US TW"           # Or select by number: ge150ctl type amp 2
ge150ctl select 12

ge150ctl system                        # INPUT LEVEL, SCREEN, CAB SIM THRU, OTG LEVEL
ge150ctl system-set input 0.5          # input/otg in dB (- for mute), screen 0–20, cab-left/cab-right on/thru
ge150ctl rhythm                        # State, mode, style, BPM, volume
ge150ctl rhythm-set bpm 120            # Other fields: state on/off, mode rhythm/metronome, style, vol

ge150ctl save [--slot N] [--name X]    # Persistent writes ask for confirmation unless -y is supplied
ge150ctl rename 12 "My Preset"
ge150ctl copy 12 150
ge150ctl export 12 my.mo
ge150ctl export all presets/
ge150ctl import my.mo 150
ge150ctl ir-export cabs/               # Export user IRs to WAV
ge150ctl ir-upload 8 cab.wav           # Upload to IR slot 8 (CAB 34)
ge150ctl ir-delete 8
ge150ctl nr-upload 1 capture.amp       # Experimental: GE150 processes NR in AMP 56–65, but has no dedicated .amp files
ge150ctl backup GE150.mbf              # Full, read-only backup
ge150ctl restore GE150.mbf             # OVERWRITES the entire pedal
ge150ctl factory-reset --backup before.mbf  # ERASES all presets and settings. The CLI asks for “BORRAR TODO”.

ge150ctl ai "Slash's lead tone on Sweet Child O' Mine"
ge150ctl ai --dry-run --provider codex "an '80s clean chorus sound"

ge150ctl hw-check --slots 198,199,200  # Run with the editor closed. The check restores its starting state.
ge150ctl --sim <command>               # Run a command against the simulator
ge150ctl --raw <command>               # Show each 64-byte USB report
```

## AI tone assistant

`ge150ctl ai` sends your request to **Claude Code** (`claude`) or **Codex** (`codex`). It uses your signed-in CLI and plan quota without a separate API key. The request includes the GE150 model catalog, the equipment behind each model, supported parameter ranges, and your active preset. The assistant proposes a patch and the editor applies it live. Use `ge150ctl save` to keep it. The tone-proposal path runs without file or tool access.

In the GE150 **✦ AI** panel (**Ctrl+K**), the assistant can change the sound through MCP. Follow the steps in chat and on the pedal, then ask for refinements such as “a little less gain.” **Undo** restores the previous sound, and **Stop** interrupts the request. Saving a preset or loading a TONE3000 IR requires your request and confirmation in the editor.

To edit several GE150 presets at once, open **Assistant**, select the presets, and ask for a change such as “set reverb to 20 on all the Av83 presets.” You can also edit manually by module, enabled state, model, or parameter, using an absolute value or an offset. Review the before-and-after values in **Pending changes** and click **Apply**. **Undo last edit** writes the previous presets back. The editor skips an active preset with unsaved changes.

Before writing a batch, the editor makes a full `.mbf` backup under `~/.local/share/ge150/backups/` and keeps the latest 20. Use **File → Open automatic backups folder** to find them. A failed backup cancels the write.

<p align="center"><img src="docs/img/asistente.png" alt="Assistant tab showing pending preset changes" width="900"></p>

Both GE150 chats save conversation history. Click the clock to reopen a chat, resume the conversation, and return to its associated preset. The **Pocket Master** tab has its own tone assistant and chat history. In either pedal’s live chat, you can ask for several model, bypass, and control changes together. Review the ordered before-and-after preview and confirm once. The editor checks each write against the pedal and reports where it stopped if a change fails. The Pocket Master also supports moving effects around its fixed DRV/AMP/IR/EQ group. The GE150 has a fixed signal chain.

### Your guitars

Open **Tools → My guitars** and enter a guitar's make, model, and serial number. **Identify with AI** fills in factory specifications and searches for a photo. The profile covers year, country, woods, neck, scale length, pickups, controls, bridge, and strings. Each fact has a confidence label: official, verified, probable, or inferred. Review the details before saving.

Select **Use this guitar**, or choose a guitar in chat, to tailor suggestions to the instrument. A blues crunch for a semi-hollow guitar with humbuckers may call for different gain and EQ from a Strat with single-coil pickups.

<p align="center"><img src="docs/img/guitarras.png" alt="My guitars window with an AI-identified guitar profile" width="900"></p>

### Using the GE150 as an MCP server

`ge150-mcp` gives MCP clients access to the catalog, active and stored presets, user IRs, and settings. Clients can edit the live sound with `set_module`, `apply_patch`, `undo`, and `select_preset`. TONE3000 tools include `tone3000_search`, `tone3000_get`, and `load_tone3000_ir`.

```bash
.venv/bin/pip install -e '.[ai]'       # Install the MCP SDK from the checkout
ge150ctl mcp-install                   # Register with Claude Code or Codex
claude "Give me Gilmour's lead tone on Comfortably Numb"
codex "A clean funk sound like Nile Rodgers"
```

With the graphical editor open, the MCP server connects to it so only one process owns the pedal. You see live edits immediately. Writing a preset or loading a TONE3000 IR requires confirmation in the editor. With the editor closed, the server opens the pedal directly and rejects those two operations. The assistant has no restore, factory-reset, or firmware-update tools.

## TONE3000 cabinets

Browse [TONE3000](https://www.tone3000.com) for cabinet IRs and load them into GE150 user slots CAB 27–36 from the GUI, CLI, or assistant. For first-time setup, copy the **Publishable Key** (`t3k_pub_…`) from your TONE3000 account's API settings. The login uses `http://127.0.0.1` for its redirect. Keep your **Secret Key** private; the editor uses the publishable key.

<p align="center"><img src="docs/img/tone3000.png" alt="TONE3000 catalog and details for a cabinet IR" width="900"></p>

```bash
ge150ctl t3k-key t3k_pub_…            # Store your publishable key
ge150ctl t3k-login                    # Sign in through the browser
ge150ctl t3k-load 4                   # Choose an IR and load it into slot 4
ge150ctl t3k-load 4 --tone 12345      # Load a tone by ID
ge150ctl t3k-status                   # Show the session and downloaded IRs, with author and license
```

Select a user CAB in **Effects** to see the source IR, author, and license. Follow the license terms (for example, `cc-by-nc` permits noncommercial use only). Downloaded IRs are cached under `~/.cache/ge150/tone3000/` and are excluded from version control.

## Development

```bash
.venv/bin/python -m pytest             # Includes offscreen GUI tests
.venv/bin/ruff check src tests tools
.venv/bin/mypy
python3 -I tools/build_catalog.py      # Rebuild src/ge150/data/effects.json from reference/
```

The GUI defaults to English. To add a language, create a JSON catalog in `src/ge150/data/translations/`, named for the language code (for example, `fr.json`). Keys are the original Spanish strings marked with `tr()`. Preserve named placeholders such as `{slot}`. Missing translations fall back to Spanish. Test with `ge150plus --sim --language fr`. Use `ge150plus --language uk` for the Ukrainian editor, assistant, and TONE3000 controls.

Project convention limits each source file to 1,000 lines. See section 0 of the [project plan](plan.md). Manufacturer reference material in `reference/` is excluded from version control.

## License

[MIT](LICENSE). Mooer's official software and reference materials are distributed separately.
