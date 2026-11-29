# CLI help

English | [中文](cli-help.zh.md)

Every command, argument, and option of the `progress` CLI, exactly as `--help` prints it. The page is generated from the Typer app by [`scripts/export_cli_help.py`](../scripts/export_cli_help.py), so do not edit it by hand: after a CLI change, regenerate it with `uv run python scripts/export_cli_help.py`.

## `progress`

```text
 Usage: progress [OPTIONS] COMMAND [ARGS]...

 Progress: GitHub multi-repo project tracking tool.

╭─ Options ────────────────────────────────────────────────────────────────────╮
│ --dump-config                      Print the effective composition tree      │
│                                    (expressions unevaluated) and exit.       │
│ --profile                   <str>  Profile to compose for --dump-config.     │
│                                    [default: run]                            │
│ --config                    <str>  Path to the Ansible-class config file.    │
│                                    [default: config.toml]                    │
│ --install-completion               Install completion for the current shell. │
│ --show-completion                  Show completion for the current shell, to │
│                                    copy it or customize the installation.    │
│ --help                             Show this message and exit.               │
╰──────────────────────────────────────────────────────────────────────────────╯
╭─ Commands ───────────────────────────────────────────────────────────────────╮
│ run      Run the full tracking pipeline (all integrations).                  │
│ inspect  Boot the composition tree, print fiber states, fail loud on stuck   │
│          rows.                                                               │
│ serve    Start the API server (uvicorn).                                     │
│ users    User management commands (create, reset-password, list,             │
│          deactivate).                                                        │
│ plugin   Third-party plugin management (install, list, remove).              │
╰──────────────────────────────────────────────────────────────────────────────╯
```

## `progress run`

```text
 Usage: progress run [OPTIONS]

 Run the full tracking pipeline (all integrations).

╭─ Options ────────────────────────────────────────────────────────────────────╮
│ --config         -c      <str>  Path to the Ansible-class config file.       │
│                                 [default: config.toml]                       │
│ --trackers-only                 Run only tracker integrations (skip          │
│                                 reports/notifications).                      │
│ --help                          Show this message and exit.                  │
╰──────────────────────────────────────────────────────────────────────────────╯
```

## `progress inspect`

```text
 Usage: progress inspect [OPTIONS]

 Boot the composition tree, print fiber states, fail loud on stuck rows.

╭─ Options ────────────────────────────────────────────────────────────────────╮
│ --config   -c      <str>  Path to the config file. [default: config.toml]    │
│ --profile          <str>  Profile to compose and activate. [default: run]    │
│ --help                    Show this message and exit.                        │
╰──────────────────────────────────────────────────────────────────────────────╯
```

## `progress serve`

```text
 Usage: progress serve [OPTIONS]

 Start the API server (uvicorn).

╭─ Options ────────────────────────────────────────────────────────────────────╮
│ --config            -c      <str>  Path to the Ansible-class config file.    │
│                                    [default: config.toml]                    │
│ --host                      <str>  [default: 0.0.0.0]                        │
│ --port                      <int>  [default: 8000]                           │
│ --reload                                                                     │
│ --dev-plugin-watch                 L2 dev mode: hot-replace third-party      │
│                                    plugin modules (default off).             │
│ --help                             Show this message and exit.               │
╰──────────────────────────────────────────────────────────────────────────────╯
```

## `progress users`

```text
 Usage: progress users [OPTIONS] COMMAND [ARGS]...

 User management commands (create, reset-password, list, deactivate).

╭─ Options ────────────────────────────────────────────────────────────────────╮
│ --help          Show this message and exit.                                  │
╰──────────────────────────────────────────────────────────────────────────────╯
╭─ Commands ───────────────────────────────────────────────────────────────────╮
│ create          Create a new user.                                           │
│ reset-password  Reset a user's password.                                     │
│ list            List all users.                                              │
│ deactivate      Deactivate a user (set is_active=False; login will be        │
│                 rejected).                                                   │
╰──────────────────────────────────────────────────────────────────────────────╯
```

## `progress users create`

```text
 Usage: progress users create [OPTIONS] {username}

 Create a new user.

╭─ Arguments ──────────────────────────────────────────────────────────────────╮
│ *    username      <str>  Username (unique). [required]                      │
╰──────────────────────────────────────────────────────────────────────────────╯
╭─ Options ────────────────────────────────────────────────────────────────────╮
│ --password   -p      <str>  Password (random if omitted).                    │
│ --email      -e      <str>  Optional email.                                  │
│ --superuser  -s             Grant superuser privileges.                      │
│ --config     -c      <str>  Path to the config file. [default: config.toml]  │
│ --help                      Show this message and exit.                      │
╰──────────────────────────────────────────────────────────────────────────────╯
```

## `progress users reset-password`

```text
 Usage: progress users reset-password [OPTIONS] {username}

 Reset a user's password.

╭─ Arguments ──────────────────────────────────────────────────────────────────╮
│ *    username      <str>  Username to reset. [required]                      │
╰──────────────────────────────────────────────────────────────────────────────╯
╭─ Options ────────────────────────────────────────────────────────────────────╮
│ --password  -p      <str>  New password (random if omitted).                 │
│ --config    -c      <str>  Path to the config file. [default: config.toml]   │
│ --help                     Show this message and exit.                       │
╰──────────────────────────────────────────────────────────────────────────────╯
```

## `progress users list`

```text
 Usage: progress users list [OPTIONS]

 List all users.

╭─ Options ────────────────────────────────────────────────────────────────────╮
│ --config  -c      <str>  Path to the config file. [default: config.toml]     │
│ --help                   Show this message and exit.                         │
╰──────────────────────────────────────────────────────────────────────────────╯
```

## `progress users deactivate`

```text
 Usage: progress users deactivate [OPTIONS] {username}

 Deactivate a user (set is_active=False; login will be rejected).

╭─ Arguments ──────────────────────────────────────────────────────────────────╮
│ *    username      <str>  Username to deactivate. [required]                 │
╰──────────────────────────────────────────────────────────────────────────────╯
╭─ Options ────────────────────────────────────────────────────────────────────╮
│ --config  -c      <str>  Path to the config file. [default: config.toml]     │
│ --help                   Show this message and exit.                         │
╰──────────────────────────────────────────────────────────────────────────────╯
```

## `progress plugin`

```text
 Usage: progress plugin [OPTIONS] COMMAND [ARGS]...

 Third-party plugin management (install, list, remove).

╭─ Options ────────────────────────────────────────────────────────────────────╮
│ --help          Show this message and exit.                                  │
╰──────────────────────────────────────────────────────────────────────────────╯
╭─ Commands ───────────────────────────────────────────────────────────────────╮
│ add     Install a plugin into <state_home>/plugins via uv (--no-deps).       │
│ list    List installed plugin distributions.                                 │
│ remove  Remove an installed plugin distribution.                             │
╰──────────────────────────────────────────────────────────────────────────────╯
```

## `progress plugin add`

```text
 Usage: progress plugin add [OPTIONS] {requirement}

 Install a plugin into <state_home>/plugins via uv (--no-deps).

╭─ Arguments ──────────────────────────────────────────────────────────────────╮
│ *    requirement      <str>  Package path or requirement to install.         │
│                              [required]                                      │
╰──────────────────────────────────────────────────────────────────────────────╯
╭─ Options ────────────────────────────────────────────────────────────────────╮
│ --config  -c      <str>  Path to the config file. [default: config.toml]     │
│ --help                   Show this message and exit.                         │
╰──────────────────────────────────────────────────────────────────────────────╯
```

## `progress plugin list`

```text
 Usage: progress plugin list [OPTIONS]

 List installed plugin distributions.

╭─ Options ────────────────────────────────────────────────────────────────────╮
│ --config  -c      <str>  Path to the config file. [default: config.toml]     │
│ --help                   Show this message and exit.                         │
╰──────────────────────────────────────────────────────────────────────────────╯
```

## `progress plugin remove`

```text
 Usage: progress plugin remove [OPTIONS] {name}

 Remove an installed plugin distribution.

╭─ Arguments ──────────────────────────────────────────────────────────────────╮
│ *    name      <str>  Distribution name to remove. [required]                │
╰──────────────────────────────────────────────────────────────────────────────╯
╭─ Options ────────────────────────────────────────────────────────────────────╮
│ --config  -c      <str>  Path to the config file. [default: config.toml]     │
│ --help                   Show this message and exit.                         │
╰──────────────────────────────────────────────────────────────────────────────╯
```
