# fish-ssfprompt

Slim, simple, fast prompt for [fish](https://fishshell.com/) - port of [zsh-ssfprompt](https://github.com/hugoh/zsh-ssfprompt).

- Left: directory (and user and host over SSH), with a red `!` when the last command failed.
- Right: Git or Jujutsu status, looked up in the background so the prompt never waits for it.

| Shown            | Meaning                                                  |
| ---------------- | -------------------------------------------------------- |
| `[!1\|+2\|?3]`   | Git: unstaged, staged and untracked files                |
| `[M1\|A2\|D3]`   | Jujutsu: files modified, added and deleted in the change |
| `↑1`             | Jujutsu: changes since the closest bookmark              |
| `⇡1 ⇣2`          | commits ahead of and behind the remote                   |

## Installation

Requires fish 4 or newer, and a [Nerd Font](https://www.nerdfonts.com/) for the icons. With [Fisher](https://github.com/jorgebucaran/fisher):

```fish
fisher install hugoh/fish-ssfprompt
```

Add a [release](https://github.com/hugoh/fish-ssfprompt/releases) tag to stay on that version: `hugoh/fish-ssfprompt@v0.1.0`.

## Customization

To show something else on the right, define your own `ssfprompt_vcs_status` in a new file in `~/.config/fish/conf.d`. That file is run by a separate `fish --no-config` for each prompt, so keep any helpers in it, and nothing else. Don't use `~/.config/fish/functions/ssfprompt_vcs_status.fish`, which Fisher overwrites.

To clear the right prompt once a command is run, `set -g fish_transient_prompt 1`.

The background lookup uses the `SIGUSR1` signal.

## Versioning

Releases follow [semantic versioning](https://semver.org/). Overriding `ssfprompt_vcs_status`, the use of `SIGUSR1` and the minimum fish version are covered; functions and variables starting with `__ssfprompt` are internal.

## Development

```sh
mise run test
```

The tests need `fish`, `git` and, for the Jujutsu ones, `jj`. Set `FISH` to test another fish binary.
