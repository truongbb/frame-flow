# Default preset

One saved preset can be the app-wide default for newly imported videos, whether
they come from local files or links. The Presets library provides Set as default
and Remove default, with a badge identifying the current default. Initially none
is selected; changing the default never rewrites existing videos or batches.

Default status is metadata, independent of preset content revision. Editing a
preset preserves its default status; deleting it leaves no default. SQLite
enforces at most one default, and switching is transactional.

At batch intake the normal preset freeze/materialization path applies the default
and its assets, voices, extraction and render settings. An explicit preset wins;
choosing No preset opts out for that import. The UI shows the selected default
and preserves deliberate choices when async requests finish. The engine also
resolves the default for callers that omit a preset.

API: `Preset.is_default`; `PUT /presets/{id}/default` with `{is_default: bool}`;
`BatchCreate.use_default_preset` defaults to true, and false with null preset_id
means no preset. These settings affect new imports only.

Verify changing/unsetting/deleting defaults, upgrade from schema 26, unique
default enforcement, revision preservation, local/link intake with frozen values,
explicit override/opt-out, async UI selection, and existing preset/intake tests.
