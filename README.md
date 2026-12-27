<h1 align="center">Hypercolor for Home Assistant</h1>

<p align="center">
  <strong>Your whole desk, your whole room, on the bus</strong><br>
  <sub>✦ Hypercolor as a first-class HA hub ✦</sub>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Home_Assistant-2026.9.4+-e135ff?style=for-the-badge&logo=homeassistant&logoColor=white" alt="Home Assistant">
  <img src="https://img.shields.io/badge/HACS-Custom-80ffea?style=for-the-badge&logo=homeassistantcommunitystore&logoColor=black" alt="HACS">
  <img src="https://img.shields.io/badge/Python-3.14-ff6ac1?style=for-the-badge&logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/Local_Push-mDNS-50fa7b?style=for-the-badge&logo=zwave&logoColor=white" alt="Local push">
  <img src="https://img.shields.io/badge/Apache-2.0-f1fa8c?style=for-the-badge&logo=apache&logoColor=black" alt="Apache 2.0">
</p>

<p align="center">
  <a href="https://github.com/hyperb1iss/hypercolor-hass/actions/workflows/ci.yml">
    <img src="https://img.shields.io/github/actions/workflow/status/hyperb1iss/hypercolor-hass/ci.yml?style=flat-square&logo=github&logoColor=white&label=CI" alt="CI">
  </a>
  <a href="https://github.com/hyperb1iss/hypercolor-hass/blob/main/LICENSE">
    <img src="https://img.shields.io/github/license/hyperb1iss/hypercolor-hass?style=flat-square&logo=apache&logoColor=white" alt="License">
  </a>
  <a href="https://github.com/hyperb1iss/hypercolor-hass/releases">
    <img src="https://img.shields.io/github/v/release/hyperb1iss/hypercolor-hass?style=flat-square&logo=github&logoColor=white" alt="Release">
  </a>
  <a href="https://github.com/hyperb1iss/hypercolor-hass/stargazers">
    <img src="https://img.shields.io/github/stars/hyperb1iss/hypercolor-hass?style=flat-square&logo=github&logoColor=white" alt="Stars">
  </a>
</p>

<p align="center">
  <a href="#-overview">Overview</a> •
  <a href="#-features">Features</a> •
  <a href="#-requirements">Requirements</a> •
  <a href="#-install">Install</a> •
  <a href="#-entities">Entities</a> •
  <a href="#-services">Services</a> •
  <a href="#-recipes">Recipes</a> •
  <a href="#-development">Development</a> •
  <a href="#-contributing">Contributing</a>
</p>

---

## 🔮 Overview

[Hypercolor](https://github.com/hyperb1iss/hypercolor) is an open-source RGB lighting engine.
One daemon, every RGB device on your desk, all painted by the same effect at 60fps. Effects
are web pages, rendered headless and sampled onto your physical LED layout every frame.

This integration brings that engine into Home Assistant as a hub. Master light, scenes,
layouts, live controls, audio-reactive primitives, and full device topology become
first-class entities you can wire into automations, scripts, and dashboards.

The companion Lovelace card is [hyper-light-card](https://github.com/hyperb1iss/hyper-light-card),
built directly on this integration's catalog, live controls, and effect cover art.

## 🌈 Features

| | |
| - | - |
| 💎 **Master light** | brightness + effect picker, with the daemon's stable id available as an attribute for templates |
| 🦋 **Per-device lights** | opt in any device to its own light entity, registered as a child of the hub |
| 🌊 **Scenes** | every named scene and every catalog effect becomes a scene entity, which is what puts them in reach of Alexa and Google Home; services cover activation and snapshotting too |
| 🎯 **Layouts & presets** | select from spatial layouts and per-effect presets, exposed as native select entities |
| 🪄 **Live controls** | brightness, speed, hue shift, and intensity as Home Assistant number sliders that patch the running effect |
| 🌙 **Audio reactivity** | binary sensor for beat events with configurable hold, sensor for energy, switch to toggle audio capture |
| 🧪 **Diagnostics** | a single `run_diagnostics` service returns daemon health, coordinator state, connection history, and redaction-safe metadata |
| 💜 **Repair flows** | reauth on dropped API keys, unavailable issue when the daemon disappears, both auto-clear when fixed |
| 🌸 **mDNS discovery** | daemons advertise `_hypercolor._tcp.local.`; HA offers a one-click setup as soon as one shows up |
| 🪐 **Effect uploads** | push new HTML effects from a service call (path or inline HTML), great for blueprints |

## 📡 Requirements

- Home Assistant **2026.9.4** or newer
- Python **3.14.2 through 3.14.x** (HA's runtime range for this release)
- A reachable Hypercolor 0.12 or 0.13 daemon (default port `9420`). A zone light sends
  brightness and color or effect together in one request. Older daemons
  reject the combined request.
- Optional: an API key, if your daemon has auth turned on

The daemon is the actual lighting engine, [hyperb1iss/hypercolor](https://github.com/hyperb1iss/hypercolor).
Install it on the same network as Home Assistant, on Linux, macOS, or in a container. The
integration only ever talks to it over HTTP and a single WebSocket.

## 🛠️ Install

### HACS (recommended)

1. In HACS, open the three-dot menu → **Custom repositories**.
2. Add `hyperb1iss/hypercolor-hass` with category **Integration**.
3. Search for **Hypercolor**, install, and restart Home Assistant.
4. Go to **Settings → Devices & services**. Hypercolor will already be waiting if discovery
   found a daemon. Otherwise click **Add integration** and search for it.

### Manual

```bash
git clone https://github.com/hyperb1iss/hypercolor-hass.git
cp -r hypercolor-hass/custom_components/hypercolor \
      /path/to/your/homeassistant/config/custom_components/
```

Restart Home Assistant and add the integration as above.

### Configuration

Once added, point the config flow at your daemon. Manual setup accepts:

- **Host** (default `127.0.0.1`)
- **Port** (default `9420`)
- **API key** (optional, only required if your daemon enforces auth)

Discovered daemons skip the host and port questions, just confirm and (optionally) drop in
an API key.

## 💎 Entities

Every entity attaches to a **hub device** (the daemon itself). Per-device entities attach
to **child devices** (your physical LED hardware), wired to the hub via `via_device` so
the device tree reads naturally.

### Hub device

A daemon named `Hyperia` appears as the device **Hypercolor Hyperia**. Home Assistant
uses that product and instance name for its entity namespace:

| Entity | Type | Purpose |
| --- | --- | --- |
| `light.hypercolor_hyperia` | light | pause or resume output, set brightness, and pick effects |
| `light.hypercolor_hyperia_<zone>` | light | turn one zone on or off, and set its brightness, color, and effect (see [Zone lights](#zone-lights)) |
| `binary_sensor.hypercolor_hyperia_connected` | binary_sensor | live connectivity to the daemon |
| `sensor.hypercolor_hyperia_active_effect` | sensor | display name of the running effect |
| `select.hypercolor_hyperia_scene` | select | activate a scene |
| `select.hypercolor_hyperia_layout` | select | switch spatial layouts |
| `select.hypercolor_hyperia_preset` | select | apply a preset to the current effect |
| `button.hypercolor_hyperia_previous_effect` / `next_effect` / `random_effect` | button | walk the catalog |
| `button.hypercolor_hyperia_stop_effect` | button | clear every renderable zone in the live scene |
| `button.hypercolor_hyperia_discover_devices` | button | re-run device discovery |
| `number.hypercolor_hyperia_brightness` / `speed` / `hue_shift` / `intensity` | number | live patches into the running effect |
| `scene.hypercolor_hyperia_<scene>` | scene | activate one named daemon scene |
| `scene.hypercolor_hyperia_effect_<effect>` | scene | apply one catalog effect to the live scene |

Turning the master light off pauses output without discarding the live scene, its
preset, or its controls. Turning it back on resumes that exact state. The Stop button is
the separate, destructive action that empties the live scene's zones.

While output is paused, every zone stays dark. A zone light still accepts an effect, a color or a
level and may read as on, but nothing lights up until you turn the master light on again. With
Hypercolor 0.11, choosing an effect on a zone light also resumed the whole rig.

### Zone lights

Each lighting zone gets its own light. For example, the Theater zone gets
`light.hypercolor_hyperia_theater`. With Hypercolor 0.11, the light keeps its identity
when scenes change. You can set its brightness, power, effect or color
without touching the rest of the rig. A zone's effect is its topmost layer that covers
the whole zone; an overlay scoped to a few outputs (a keyboard's reactive layer, a
screen's face) never counts.

A color works the way it does on any other light, from the color wheel, a voice
assistant, or an action:

```yaml
action: light.turn_on
target:
  entity_id: light.hypercolor_hyperia_theater
data:
  color_name: purple
  brightness_pct: 60
```

The zone switches to Hypercolor's Solid Color effect in that color, and `effect` says
so. Picking another color while it is solid recolors it in place. Brightness stays the
zone's own setting and never changes the color.

| The zone is showing | `effect` | `color_mode` | `rgb_color` |
| --- | --- | --- | --- |
| one color | `Solid Color` | `rgb` | that color |
| any other effect, or a Solid Color split or checker pattern | the effect's name | `brightness` | `null` |
| nothing, because it has no effect | `null` | `unknown` | `null` |

When one call names both an effect and a color, the effect wins, unless the effect is
Solid Color, which takes the color. A daemon whose catalog has no Solid Color effect
gets zone lights without color.

Each zone light describes the effect that zone is running, so a room card needs
nothing but the one entity:

| Attribute | Meaning |
| --- | --- |
| `zone_id` / `role` / `scene_id` | which zone this is and which scene it currently shows |
| `effect` / `effect_id` / `preset_id` | the zone's effect and the preset it was applied from |
| `effect_description` / `effect_category` / `effect_tags` / `effect_audio_reactive` | catalog metadata for the zone's effect (`effect_publisher` and `effect_version` too) |
| `effect_controls` | the zone's own controls with their live values, in the same shape as the master light's |
| `effect_image` | cover art for the zone's effect as a Home Assistant path, or `null` when the effect ships none |
| `preview_entity` | the camera showing this zone live, or `null` when that camera is disabled |
| `layer_count` / `member_count` | how many layers the zone stacks and how many outputs it drives |

### Zone previews

Each zone also gets a camera, `camera.hypercolor_hyperia_theater_preview`: a small
moving picture of what the zone's lights are showing right now. It is a diagnostic
entity, enabled by default, and plays in any picture or camera card.

The integration asks the daemon for frames only while a camera is being watched. The
first look opens a preview stream for just the zones on screen (JPEG, 480 pixels wide,
5 frames a second) and the stream closes 15 seconds after the last one. A dashboard
nobody has open costs the daemon nothing. Previews need a daemon running its GPU
compositor; without one the cameras show as unavailable.

### Cover art

Effect art is served by Home Assistant at `/api/hypercolor/cover/<effect_id>`, so it
loads on an HTTPS dashboard and away from home, where the daemon's own address does
not. The path carries the art's version, which lets a browser keep the image until
the art changes. Only effects the daemon lists with art are served, and effects that
ship without art (Solid Color, the screen and sensor effects) report `null`.

### Effect catalog for cards

A card can list every effect with one WebSocket command, open to any signed-in user:

```json
{ "type": "hypercolor/catalog" }
```

The reply is `{ "effects": [{ "id", "name", "category", "tags", "description",
"audio_reactive", "cover" }] }`. `name` is the same name the lights list in
`effect_list`, so it can be passed straight to `light.turn_on`, and `cover` is the
Home Assistant path above or `null`. Pass `entry_id` when more than one daemon is
connected.

### Scenes and voice assistants

Every named scene on the daemon gets a scene entity, and every catalog effect gets one
named `Effect: <name>`. Both track the daemon live: a scene added upstream shows up
without a reload, and a deleted one takes its entity with it. Unique ids are built from
the daemon's scene and effect ids, so renaming a scene keeps the entity, its history, and
any automation pointing at it.

The reason this is a platform rather than another service call is voice. Home Assistant
exposes the `scene` domain to Alexa and Google Home by default and never exposes
`select`, so the scene picker was invisible to both assistants. Alexa has no mapping for
light effects at all, and Google reaches them only as a mode setting on the light rather
than as something you can name. A scene entity per scene and per effect gives both
assistants one addressable thing per look.

### Optional channels

Toggle these in the integration's options panel:

- 🌊 **Audio entities** (`channels.audio`) adds
  `binary_sensor.hypercolor_hyperia_audio_beat`,
  `binary_sensor.hypercolor_hyperia_audio_reactive_active`,
  `sensor.hypercolor_hyperia_audio_energy`, `select.hypercolor_hyperia_audio_device`,
  and `switch.hypercolor_hyperia_audio_reactive`.
- 🧪 **Metrics entities** (`channels.metrics`): adds
  `sensor.hypercolor_hyperia_fps` and `sensor.hypercolor_hyperia_render_time`.
- 🦋 **Per-device entities** (`per_device_entities`) lets you opt specific device ids in to get
  their own light, identify button, and enabled switch.

### Master light attributes

`light.hypercolor_hyperia` carries a card-facing snapshot of the running effect so a dashboard
card (e.g. [hyper-light-card](https://github.com/hyperb1iss/hyper-light-card)) can render
rich effect info and a full control surface without walking every companion entity:

| Attribute | Meaning |
| --- | --- |
| `effect_description` / `effect_publisher` | catalog description and author of the running effect |
| `effect_tags` / `effect_category` / `effect_version` | catalog metadata for the running effect |
| `effect_audio_reactive` | whether the running effect reacts to audio |
| `effect_controls` | normalized control descriptors (`id`, `label`, `kind`, `min`/`max`/`step`, `value`, `options`) for every control the running effect exposes, with `value` read from the live layer |
| `effect_image` / `active_effect_cover_image_url` | cover art as a Home Assistant path (see [Cover art](#cover-art)), or `null` when the effect ships none |
| `active_preset_id` | the preset the running layer was applied from, if any |
| `active_scene` / `active_scene_id` / `zone_count` / `scene_count` / `device_count` | scene and topology context |

### Live controls

The four number entities (`brightness`, `speed`, `hue_shift`, `intensity`) bind to the
matching control on the running effect. Min/max/step come from the effect's metadata, so
the slider always reflects what the active effect actually exposes. If the effect has no
matching control, the entity goes unavailable. Controls beyond these four are still
exposed to cards through the master light's `effect_controls` attribute and driven with
the `hypercolor.set_control` service.

## 🪄 Services

House looks use Home Assistant areas and can span several daemons. For services
that target a single daemon, set `config_entry_id` if you have more than one connected.

Choosing effects, presets, colors, and scenes is open to every signed-in user, so a
family dashboard works for everyone in the house. Services that reshape the rig stay
with admins: `upload_effect`, `delete_preset`, `apply_layout`, `create_scene`,
`snapshot_scene`, `set_unassigned_behavior`, and `run_diagnostics`.

| Service | What it does |
| --- | --- |
| `hypercolor.apply_look` / `restore_look` | preview or apply a look across areas and floors, then optionally undo it |
| `hypercolor.apply_effect` | apply an effect by id, optionally with controls, transition, or an effect-scoped preset id |
| `hypercolor.set_color` | shortcut for the `solid_color` effect, takes `hex` or `r/g/b`, fills the main zone or one zone with `zone_id` |
| `hypercolor.set_control` | patch a single control on the running effect's live layer, or on one zone's effect with `zone_id` |
| `hypercolor.activate_scene` / `deactivate_scene` / `create_scene` / `snapshot_scene` | activate, deactivate, or create a scene, or capture the live scene as a saved one |
| `hypercolor.set_zone` / `list_zones` / `set_unassigned_behavior` | inspect and configure the live scene's zones |
| `hypercolor.apply_layout` | switch spatial layouts |
| `hypercolor.apply_preset` | apply a bundled or saved preset by `effect_id` and `preset_id`, to one zone with `zone_id` |
| `hypercolor.save_preset` / `delete_preset` / `list_presets` | manage saved presets and list the active effect's unified preset stack |
| `hypercolor.identify_device` | flash a specific device for `duration_ms` |
| `hypercolor.set_display_face` | composite an effect onto a display face with blend mode and opacity |
| `hypercolor.upload_effect` | push a new HTML effect from a path or inline content |
| `hypercolor.run_diagnostics` | redaction-safe daemon + integration health snapshot |

The `services.yaml` ships full schemas, so the dev tools UI shows proper selectors for
every field.

## 🌊 Recipes

### Coordinate the lights in several rooms

Assign each Hypercolor **zone light** to its own Home Assistant area. The hub's
area never selects its zones. For ordinary lights, set the area on the light or
its device and add one role label. Use these label IDs.

| Label | Treatment |
| --- | --- |
| `role_key` | Main color, also the default for a zone |
| `role_fill` | Secondary color |
| `role_accent` | Accent color |
| `role_back` | White point and a separate level, or off |
| `role_spark` | On or off. Label the switch itself to opt a plug in. |
| `role_path` | Keep passage lights out of looks |
| `hypercolor_owned` | Skip the native copy of a light driven by Hypercolor |

Give each light one controller. Label any native copies `hypercolor_owned`
even if they already have a role. Keep passage lights out of zones that run
effects. The action skips groups, hub and per-device lights, unlabeled native
lights, and fixtures with conflicting roles.

Start in **Developer tools > Actions** with a preview. Replace the area ID with
one from your home.

```yaml
action: hypercolor.apply_look
data:
  area_id: [den]
  look: ember
  mode: mixed
  preview: true
  palette:
    key: [255, 140, 60, 55]
    kelvin: 2400
```

Change `preview` to `false` to send those commands. Each call reads the current
registry. Use `floor_id: [ground]` to include every area on a floor, or
`whole_house: true` alone for every area. An empty selection never means the house.

In mixed mode each zone runs the look's effect. Override it with
`zone_effects: {light.hypercolor_den: Borealis}` using that zone's effect list.
Use `live` for zones alone or `static` for colors throughout. Native lights take
RGB and brightness percent, a white point within their range, brightness alone,
or a simple power command. A light with only on and off turns on at 50% or
above. The spark role follows the palette's on or off setting. The optional
`transition` is in seconds.

For scripts or agents, request a response and inspect `targets`. Each entry
reports `planned`, `sent`, `skipped` or `failed`. A sent command means the
service returned successfully. Check the light's state for confirmation. A
paused daemon stays paused. No eligible lights or a failed command produces
an `error` in the response and raises an action error without a response.

To undo a temporary look, add `remember_as: dinner` when applying it. Set
`restore_after: 1800` for a 30-minute timer or call `hypercolor.restore_look`
with `name: dinner` from the same account. Check `remembered` for the saved
lights. If a command fails or a light is unavailable during restore, retry with
the same name. The response lists the lights left to retry in `remaining`.

Home Assistant saves the previous state of each native light, including lights
that report updates late. Restore checks the power, brightness and color the
look requested. It allows for rounding and skips lights showing a different
setting. Undo nested looks in reverse order.

Hypercolor saves one temporary scene per hub. Removing it reveals the previous
layers, controls, brightness and power, even for a zone that was off. If you
adjust a zone's power or brightness, that zone keeps the temporary scene and
your adjustment. Look for `scene_retained` in the response. Changing the effect
or color takes the zone off the temporary scene.

Home Assistant forgets names and timers on restart. Hypercolor keeps its
scenes. To remove one manually, open the hub's scene library and find the
name from `scene_name` in the action response.

### Give Assist the same actions

Add the [two example scripts](examples/assist.yaml) to `scripts.yaml`, reload
scripts and expose both to Assist. Try "preview Ember in the den" and "set
Ember downstairs for 30 minutes and remember it as dinner." A manual
"undo dinner" cancels the timer.

### Apply an effect on sunset

```yaml
alias: Sunset warm Hypercolor
trigger:
  - platform: sun
    event: sunset
action:
  - service: hypercolor.apply_effect
    data:
      config_entry_id: !input config_entry_id
      effect_id: warm_sunset
```

### Bass-reactive automation across the room

```yaml
alias: Bass dim main lights
trigger:
  - platform: state
    entity_id: binary_sensor.hypercolor_hyperia_audio_beat
    to: "on"
condition:
  - condition: numeric_state
    entity_id: sensor.hypercolor_hyperia_audio_energy
    above: 0.7
action:
  - service: light.turn_on
    target:
      entity_id: light.living_room_main
    data:
      brightness_step_pct: -20
      transition: 0.1
```

The audio beat sensor uses a configurable hold (`audio_beat_hold_ms`, default 100ms) so
brief beats actually trigger automations instead of bouncing too fast for HA to see.

### Live tweak from a dashboard

[hyper-light-card](https://github.com/hyperb1iss/hyper-light-card) is the dedicated Lovelace
card if you want a polished UI. For a stock entities card:

```yaml
type: entities
title: Hypercolor
entities:
  - light.hypercolor_hyperia
  - sensor.hypercolor_hyperia_active_effect
  - select.hypercolor_hyperia_scene
  - select.hypercolor_hyperia_preset
  - number.hypercolor_hyperia_brightness
  - number.hypercolor_hyperia_speed
  - number.hypercolor_hyperia_hue_shift
  - number.hypercolor_hyperia_intensity
```

More examples live in [`examples/`](examples/).

## 🦋 Discovery & connectivity

Hypercolor daemons advertise on mDNS as `_hypercolor._tcp.local.` with an `id` property
that becomes the integration's unique id. That means the same daemon keeps the same config
entry across IP changes, container restarts, and network re-shuffles.

The integration also runs a background WebSocket session against the daemon. Events
trigger immediate coordinator refreshes; aggregate metrics and audio spectrum are opt-in
channels that ride the same socket. The integration subscribes before its first HTTP
reconciliation, treats resync notifications as barriers, and negotiates optional channels
against the daemon's advertised capabilities. If the WebSocket drops, the integration
backs off exponentially and retries forever, so HA's connectivity sensor reflects reality
without needing per-tick polling. Periodic reconciliation is disabled by default and remains
available as an explicit fallback.

## 🧪 Development

This project uses [`uv`](https://github.com/astral-sh/uv) and [`just`](https://github.com/casey/just).
Python 3.14, ruff, ty, pytest. The dev tooling expects a sibling checkout of
[`hypercolor`](https://github.com/hyperb1iss/hypercolor) at `../hypercolor` so the Python
client can be installed editable.

```bash
git clone https://github.com/hyperb1iss/hypercolor.git
git clone https://github.com/hyperb1iss/hypercolor-hass.git
cd hypercolor-hass

uv sync --all-groups
just hass-dev
```

`just hass-dev` writes a throwaway HA config under `.dev/hass/config`, symlinks
`custom_components/hypercolor` into it, and boots a Home Assistant instance on
<http://127.0.0.1:8123>. No production HA config is touched.

### Release dependency

The integration requires the Hypercolor 0.12 or 0.13 Python client for combined
brightness and effect changes and revision checks on scene updates. Publish
the client before distributing the integration. The editable checkout
supplies it during development.

### Tight loop

| Recipe | What it runs |
| --- | --- |
| `just fmt` | `ruff check --fix` then `ruff format` |
| `just lint` | `ruff check` and `ruff format --check` |
| `just typecheck` | `ty check` against the integration |
| `just test` | full pytest suite with the coverage gate |
| `just e2e` | full integration lifecycle against the fake daemon |
| `just e2e-real` | smoke test against a running real daemon |
| `just metadata` | manifest, hacs.json, services.yaml, strings.json checks |
| `just hass-check` | Home Assistant config validation against the throwaway config |
| `just verify` | the whole pipeline: lint → typecheck → test → metadata → build |
| `just clean-hass` | reset transient HA state under `.dev/` |

Pre-commit is wired up too:

```bash
uv run pre-commit install
```

ruff and ty run on every commit.

### Tests

Unit tests live under `tests/` and use `pytest-homeassistant-custom-component` to bring up
a real HA instance per test. The end-to-end scenarios in
`tests/test_hass_control_surface.py` and `tests/test_hass_entity_lifecycle.py` exercise
the full integration lifecycle against a fake daemon. Pass
`HYPERCOLOR_HASS_REAL_E2E=1` and run `just e2e-real` to point the explicit smoke test at
a real daemon.

## 💜 Contributing

PRs welcome. The bar is:

1. `just verify` is green
2. Tests cover anything you added or changed
3. Conventional commits (`feat(hass):`, `fix(hass):`, etc.)
4. No `SyncHypercolorClient` import because the integration is async only

For larger ideas, open an issue first so we can sketch the shape before you write the
code. Driver work, spatial topology, and effect authoring all live upstream in
[`hypercolor`](https://github.com/hyperb1iss/hypercolor); this repo is just the bridge.

## 🌙 Related

- 💜 [Hypercolor](https://github.com/hyperb1iss/hypercolor), the engine and daemon
- 🌌 [SignalRGB Home Assistant](https://github.com/hyperb1iss/signalrgb-homeassistant), the sister integration for SignalRGB on Windows
- 🪄 [hyper-light-card](https://github.com/hyperb1iss/hyper-light-card), the companion Lovelace card for this integration

## 📄 License

Apache-2.0. See [LICENSE](LICENSE).

---

<p align="center">
  <a href="https://github.com/hyperb1iss/hypercolor-hass">
    <img src="https://img.shields.io/github/stars/hyperb1iss/hypercolor-hass?style=social" alt="Star on GitHub">
  </a>
  &nbsp;&nbsp;
  <a href="https://ko-fi.com/hyperb1iss">
    <img src="https://img.shields.io/badge/Ko--fi-Support%20Development-ff5e5b?logo=ko-fi&logoColor=white" alt="Ko-fi">
  </a>
</p>

<p align="center">
  <sub>
    If Hypercolor lights up your home, give us a ⭐ or
    <a href="https://ko-fi.com/hyperb1iss">support the project</a><br><br>
    ✦ Built by <a href="https://hyperbliss.tech"><strong>Hyperbliss</strong></a> ✦
  </sub>
</p>
