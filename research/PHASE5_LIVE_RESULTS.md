# Phase 5 Live Results

Type: research
Status: complete-with-open-items (see "Not tested")
Last verified: 2026-12-28 at `9f2cf82`

How `td_instantiate_palette` and `td_apply_recipe` behaved on a live **2025.33230** (macOS, arm64). The code these results shaped is committed as `9f2cf82`; it was measured as an uncommitted working tree over `54c7260`. The bridge was a `--test-fixtures` build opened with `open -a TouchDesigner <path to .tox>`. Probes were throwaway scripts kept outside this repository.

## First run: what the unit tests had missed

The first version passed 475 unit tests. `tests/integration/test_recipes.py` then ran 11 tests against it: 7 passed and 4 failed. The failures seen in detail were mistakes in the tests (`td_capture_top` returns no structured content, and `td_get_parameters` reports a mode as `ParMode.EXPRESSION`). Both stopped a test before it checked behavior, so each recipe was then probed directly.

| Recipe | Observed |
|---|---|
| `feedback_loop` | Composite output pixel-identical to its source, and unchanged over 1 s: an opaque, still Noise TOP over the feedback hides it |
| `audio_reactive_chain` | A Noise TOP's `amp` read 0.0 in 4 of 5 samples and 0.0014 once: `op(spectrum)[0]` is a frequency-bin channel, not a loudness |
| `installation_trigger_response` | Opacity at most 0.04 in 8 samples: single-sample pulses smoothed by a Filter CHOP |
| `glsl_invert_pass` | Correct: mean difference from the inverted source 0.0 |
| `projector_output_window` | `winop`, `borders` and `display` set as asked; no errors. The window was not opened |

## Fixed designs

Measured by building the same operators, wires and parameters with `td_create_operator`, `td_connect` and `td_set_parameters` through the bridge built before the fix. This is not a run of the new recipe code.

| Design | Observed |
|---|---|
| Feedback: orbiting Circle TOP over a Level TOP-faded previous frame | 7128 lit pixels against 1358 in the source; a visible trail; no errors |
| Audio: Analyze CHOP (RMS power) to Math CHOP (gain 3) to `amp` | 14 samples from 0.261 to 1.087. The gain was then lowered to 2, which was not measured |
| Installation: square LFO CHOP to Trigger CHOP to Level TOP opacity | Image brightness repeats every 2 s: 140, about 70, fading, 0. The first flash came after about 2 s |

## Second run: the fixed code through a rebuilt bridge

Run 2026-12-28 on 2025.33230, still an uncommitted working tree over `54c7260`. The bridge was the `--test-fixtures` build made from the fixed source on 2026-11-26 (API 0.6.0). It was checked before loading: its callbacks text holds the redesigned recipes and the fixtures flag set to `"1"`. It was opened with `open -a TouchDesigner <path to .tox>`, which started a second TouchDesigner instance, and the bridge answered 8 s later.

All 12 tests in `tests/integration/test_recipes.py` passed, in 63 s.

| Test | What passing means |
|---|---|
| `feedback_loop_leaves_a_trail` | After 9 captures, the output has more than twice the source's lit pixels; no errors |
| `glsl_invert_pass_inverts_its_source` | Output within a mean of 1 of the inverted source; the shader is the GLSL TOP's own docked `_pixel` DAT |
| `audio_reactive_chain_follows_the_sample_audio` | `amp` is an expression; over 5 samples its maximum is above 0.05 and it varies by more than 0.02 |
| `projector_output_window_links_by_parameter_not_a_wire` | The Window COMP has no inputs; `winop` names the source and `display` is 1 |
| `installation_trigger_response_flashes_and_fades` | Over 14 captures, image brightness goes above 50 and below 10 |
| `recipe_is_one_undo_step` | One `td_undo` removes the whole recipe |
| `unknown_recipe_is_refused_with_the_available_list` | The refusal names the available recipes |
| `instantiate_palette_loads_a_known_builtin_component` | `search` from `Tools` loads, reported as built-in |
| `instantiate_palette_unknown_name_is_refused_with_a_suggestion` | `popmenu` is refused, suggesting `popMenu` |
| `instantiate_palette_ambiguous_name_lists_categories` | `operatorPath`, in two UI folders, is refused and asks for a category |
| `instantiate_palette_is_one_undo_step` | One `td_undo` removes the component and `td_redo` restores it |
| `instantiate_palette_rename_changes_the_path` | `rename="finder"` puts the component at `<parent>/finder` |

The tests check thresholds; they do not record the measured values.

The whole integration suite, `tests/integration -m integration`, then passed against the same bridge: 92 tests in 7 min 6 s.

## TouchDesigner behavior found

- A new Audio File In CHOP plays a sample file shipped with TouchDesigner: its `file` default is an expression on `app.samplesFolder`.
- A new GLSL TOP docks `_pixel`, `_compute` and `_info` operators.
- Reading a Level TOP's `opacity` expression with `td_get_parameters`, without cooking the TOP, gave values that ramped to 1.0 and stayed there while captures of the same design cycled. Measure the rendered image.

## Found in an earlier phase's tool, not fixed

- `td_get_parameters` reports `mode` as `ParMode.EXPRESSION`, while `td_set_parameters` reports `EXPRESSION`.

## Not tested

- A projector or second display, and opening the Window COMP.
- User palette components (the folder held none), and `audio_file` with a file of the operator's own.
