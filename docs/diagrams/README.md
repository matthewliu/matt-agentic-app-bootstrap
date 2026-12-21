# Diagrams

Each diagram has two files:

- `<name>.html`: the source. Open it in a browser to see the diagram. Edit it to change the diagram.
- `<name>.svg`: the image that the Markdown guides show. Make it again from the `.html` file after each change.

The diagrams are made with the `diagram-design` agent skill. Do not use Mermaid in these docs.

## Style

Use the Bootstrap profile for the documentation diagrams. It uses the same dark palette as the public playbook. [Style tokens](diagram-style.md)

1. Copy `diagram-style.md` to `~/.diagram-design/profiles/bootstrap-origin-dark.md`.
2. Keep `.diagram-design` at the repo root. It selects that profile.

## Make the SVGs again

Run these commands from the repo root. Pass the path to your installed Diagram Design skill.

```bash
python3 /path/to/diagram-design/scripts/self_check.py docs/diagrams/<name>.html
python3 /path/to/diagram-design/scripts/verify_geometry.py docs/diagrams/<name>.html
uv run --no-project docs/diagrams/export-diagrams.py /path/to/diagram-design/scripts/export_svg.py
```

## Copies in the app template

Some diagrams also ship in each generated app, in `templates/mini-app/template/{{ app_name }}/docs/diagrams/`. When you change one of these diagrams here, copy both files there too. `tests/unit/test_template_diagrams.py` fails when the two copies differ.

| Diagram | Used in |
| --- | --- |
| `one-api-three-doors` | README, architecture, beginner guide, generated apps with a web app |
| `create-app-flow` | README, architecture |
| `google-sign-in-sequence` | Google sign-in walkthrough, Google auth design guide |
| `cli-login-sequence` | CLI login walkthrough |
| `google-console-setup` | Google sign-in walkthrough |
| `auth-decision` | architecture, generated Google apps |
| `data-model` | architecture, beginner guide, generated apps with a database |
| `choosing-options` | choosing-options |
| `local-dev-setup` | README, beginner guide, generated apps with a web app and a database |
| `one-api-three-doors-expo` | generated Expo apps with a CLI |
| `auth-decision-expo` | generated Expo apps |
| `local-dev-setup-expo` | generated Expo apps |
